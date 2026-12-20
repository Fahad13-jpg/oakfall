import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from . import house


class Table(models.Model):
    label = models.CharField(max_length=8, unique=True)
    seats = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(20)])

    class Meta:
        ordering = ["seats", "id"]

    def __str__(self):
        return f"Table {self.label} ({self.seats} seats)"


class Closure(models.Model):
    """A date with no online bookings, such as a holiday or a private event."""
    date = models.DateField(unique=True)
    reason = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["date"]

    def __str__(self):
        return f"{self.date} {self.reason}".strip()


class Reservation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "confirmed", "Confirmed"
        SEATED = "seated", "Seated"
        COMPLETED = "completed", "Finished"
        CANCELLED = "cancelled", "Canceled"
        NO_SHOW = "no_show", "No-show"

    HOLDING = (Status.CONFIRMED, Status.SEATED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request_key = models.UUIDField(unique=True, help_text="Makes a repeated submission return the same booking.")
    table = models.ForeignKey(Table, on_delete=models.PROTECT, related_name="reservations")
    name = models.CharField(max_length=80)
    email = models.EmailField(blank=True, help_text="Can be empty for phone bookings and walk-ins.")
    phone = models.CharField(max_length=24, blank=True)
    notes = models.CharField(max_length=300, blank=True)
    party = models.PositiveSmallIntegerField()
    date = models.DateField()
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status, default=Status.CONFIRMED)
    emailed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["starts_at", "table_id"]
        indexes = [models.Index(fields=["date", "starts_at"]), models.Index(fields=["email", "starts_at"])]
        constraints = [
            models.CheckConstraint(condition=Q(party__gte=1, party__lte=house.MAX_PARTY), name="party_in_range"),
            models.CheckConstraint(condition=Q(ends_at__gt=models.F("starts_at")), name="ends_after_start"),
        ]

    @property
    def reference(self):
        return self.pk.hex[:8].upper()

    def __str__(self):
        return f"{self.reference}, {self.date}, party of {self.party}"


class TableHold(models.Model):
    """One table for one half hour. The unique constraint is what makes a double booking impossible."""
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="holds")
    table = models.ForeignKey(Table, on_delete=models.PROTECT)
    slot = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["table", "slot"], name="one_party_per_table_and_slot")]


class StatusChange(models.Model):
    """Audit trail. by is empty when the guest made the change."""
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name="changes")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    from_status = models.CharField(max_length=10)
    to_status = models.CharField(max_length=10)
    detail = models.CharField(max_length=120, blank=True)
    at = models.DateTimeField(auto_now_add=True)


class MenuItem(models.Model):
    class Station(models.TextChoices):
        FLAME = "flame", "Flame"
        COALS = "coals", "Coals"
        ASH = "ash", "Ash"
        COLD = "cold", "Cold"
        BAR = "bar", "Bar"

    class Diet(models.TextChoices):
        ANY = "", "None"
        VEGETARIAN = "vegetarian", "Vegetarian"
        VEGAN = "vegan", "Vegan"

    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=200)
    station = models.CharField(max_length=5, choices=Station)
    price = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(0)])
    diet = models.CharField(max_length=10, choices=Diet, blank=True)
    gluten_free = models.BooleanField(default=False)
    allergens = models.CharField(max_length=120, blank=True, help_text="For example: milk, nuts")
    available = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.name


class Enquiry(models.Model):
    class Kind(models.TextChoices):
        QUESTION = "question", "Question"
        EVENT = "event", "Private event"

    kind = models.CharField(max_length=10, choices=Kind)
    name = models.CharField(max_length=80)
    email = models.EmailField()
    phone = models.CharField(max_length=24, blank=True)
    message = models.TextField(max_length=2000)
    event_date = models.DateField(null=True, blank=True)
    guests = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    answered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "inquiry"
        verbose_name_plural = "inquiries"

    def __str__(self):
        return f"{self.get_kind_display()} from {self.name}"


class RateHit(models.Model):
    """Counter for one caller in one time window. Kept in the database so every worker shares it."""
    key = models.CharField(max_length=80)
    window = models.DateTimeField()
    hits = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["key", "window"], name="one_counter_per_window")]
