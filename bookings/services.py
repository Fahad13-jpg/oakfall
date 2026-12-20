"""Booking rules. Views call these functions and never write reservations themselves."""
from dataclasses import dataclass
from datetime import date, time

from django.core import signing
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from . import house
from .models import Closure, Reservation, StatusChange, Table, TableHold

Status = Reservation.Status


class BookingError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code  # "slot_taken", "closed" or "too_many"


@dataclass
class Slot:
    time: time
    available: bool


def slots_for(starts_at, party):
    return [starts_at + house.SLOT * i for i in range(house.turn(party) // house.SLOT)]


def is_open(day: date) -> bool:
    return house.in_window(day) and bool(house.seating_times(day)) and not Closure.objects.filter(date=day).exists()


def availability(day: date, party: int, *, notice=house.BOOKING_NOTICE, ignore=None) -> list[Slot]:
    """Every seating time for the day. Empty when closed or outside the booking window.

    ignore is a reservation being moved: the table it holds now counts as free.
    """
    if not is_open(day):
        return []
    starts = [(t, house.at(day, t)) for t in house.seating_times(day)]
    tables = list(Table.objects.filter(seats__gte=party).values_list("id", flat=True))
    holds = TableHold.objects.filter(
        table__in=tables, slot__gte=starts[0][1], slot__lt=starts[-1][1] + house.turn(party))
    if ignore:
        holds = holds.exclude(reservation=ignore)
    held = set(holds.values_list("table_id", "slot"))
    earliest = timezone.now() + notice
    return [
        Slot(t, start >= earliest and any(
            all((table, slot) not in held for slot in slots_for(start, party)) for table in tables))
        for t, start in starts
    ]


def _lock_email(email):
    """Serialise bookings from one address. SQLite already serialises writers (see settings)."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [email])


def _hold(reservation):
    TableHold.objects.bulk_create([
        TableHold(reservation=reservation, table_id=reservation.table_id, slot=slot)
        for slot in slots_for(reservation.starts_at, reservation.party)
    ])


def _moment(day, clock, notice):
    """Check the requested time against the house rules and return it as an instant."""
    if not is_open(day) or clock not in house.seating_times(day):
        raise BookingError("closed")
    starts_at = house.at(day, clock)
    if starts_at < timezone.now() + notice:
        raise BookingError("slot_taken")
    return starts_at


def _place(starts_at, party, save):
    """Give save() the smallest free table that fits, and hold it. Large tables stay free for large parties."""
    busy = TableHold.objects.filter(slot__in=slots_for(starts_at, party)).values("table_id")
    for table in Table.objects.filter(seats__gte=party).exclude(id__in=busy):
        try:
            with transaction.atomic():
                reservation = save(table)
                _hold(reservation)
            return reservation
        except IntegrityError:
            continue  # Someone took this table a moment ago. Try the next one.
    raise BookingError("slot_taken")


@transaction.atomic
def create_booking(*, request_key, day, clock, party, name, email="", phone="", notes="", by=None) -> tuple[Reservation, bool]:
    """Return (reservation, created). Rechecks every rule, whatever the browser claimed was bookable.

    by is the member of staff taking a phone booking or walk-in. They are not held to the guest limits.
    """
    _lock_email(email or str(request_key))
    previous = Reservation.objects.filter(request_key=request_key).first()
    if previous:
        if previous.email != email:
            raise BookingError("slot_taken")
        return previous, False

    starts_at = _moment(day, clock, -house.WALK_IN_GRACE if by else house.BOOKING_NOTICE)
    if not by and Reservation.objects.filter(
            email=email, status=Status.CONFIRMED, starts_at__gt=timezone.now()).count() >= house.MAX_ACTIVE_PER_EMAIL:
        raise BookingError("too_many")

    reservation = _place(starts_at, party, lambda table: Reservation.objects.create(
        request_key=request_key, table=table, name=name, email=email, phone=phone, notes=notes,
        party=party, date=day, starts_at=starts_at, ends_at=starts_at + house.turn(party)))
    if by:
        StatusChange.objects.create(reservation=reservation, by=by, to_status=Status.CONFIRMED, detail="Added by staff")
    return reservation, True


@transaction.atomic
def move_booking(reservation_id, *, day, clock, party) -> Reservation:
    """Change the day, time or party size. If the new time cannot be had, everything rolls back to the old booking."""
    r = Reservation.objects.select_for_update().get(pk=reservation_id)
    if not can_cancel(r):
        raise BookingError("invalid")
    starts_at = _moment(day, clock, house.BOOKING_NOTICE)
    before = f"{timezone.localtime(r.starts_at):%Y-%m-%d %H:%M} for {r.party}"
    r.holds.all().delete()

    def save(table):
        r.table, r.party, r.date, r.starts_at, r.ends_at = table, party, day, starts_at, starts_at + house.turn(party)
        r.save(update_fields=["table", "party", "date", "starts_at", "ends_at"])
        return r

    _place(starts_at, party, save)
    StatusChange.objects.create(reservation=r, from_status=r.status, to_status=r.status, detail=f"Guest moved it from {before}")
    return r


# Moves allowed at the host stand.
NEXT = {
    Status.CONFIRMED: [Status.SEATED, Status.NO_SHOW, Status.CANCELLED],
    Status.SEATED: [Status.COMPLETED, Status.CONFIRMED],
    Status.COMPLETED: [Status.SEATED],
    Status.CANCELLED: [Status.CONFIRMED],
    Status.NO_SHOW: [Status.CONFIRMED],
}


@transaction.atomic
def change_status(reservation_id, to, *, by=None) -> Reservation:
    """Raises BookingError("invalid") for a move that is not allowed, "slot_taken" if the table has gone."""
    r = Reservation.objects.select_for_update().get(pk=reservation_id)
    if to not in NEXT[r.status] or (by is None and not can_cancel(r)):
        raise BookingError("invalid")
    was_holding, previous = r.status in Reservation.HOLDING, r.status
    r.status = to
    if to not in Reservation.HOLDING:
        r.holds.all().delete()
    elif not was_holding:
        try:
            with transaction.atomic():
                _hold(r)
        except IntegrityError:
            raise BookingError("slot_taken") from None
    r.save(update_fields=["status"])
    StatusChange.objects.create(reservation=r, by=by, from_status=previous, to_status=to)
    return r


def can_cancel(r) -> bool:
    return r.status == Status.CONFIRMED and r.starts_at - timezone.now() >= house.CANCEL_NOTICE


# A guest's private link is the booking id plus a signature only this server can produce.
_signer = signing.Signer(salt="guest-booking-link", sep=".")


def booking_token(reservation) -> str:
    return _signer.sign(str(reservation.pk))


def from_token(token) -> Reservation | None:
    try:
        return Reservation.objects.select_related("table").filter(pk=_signer.unsign(token)).first()
    except signing.BadSignature:
        return None


def find_booking(reference, email) -> Reservation | None:
    """Look up by the short reference and the email together. Neither is enough alone."""
    code = reference.strip().replace("-", "").lower()
    if len(code) != 8 or not email:
        return None
    matches = Reservation.objects.filter(email=email.lower(), date__gte=house.today())
    return next((r for r in matches if r.pk.hex[:8] == code), None)
