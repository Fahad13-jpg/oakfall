from django.contrib import admin

from .models import Closure, Enquiry, MenuItem, Reservation, StatusChange, Table


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ["name", "station", "price", "available", "position"]
    list_editable = ["price", "available", "position"]
    list_filter = ["station", "available", "diet"]
    search_fields = ["name"]


@admin.register(Closure)
class ClosureAdmin(admin.ModelAdmin):
    list_display = ["date", "reason", "existing_bookings"]

    @admin.display(description="Confirmed bookings to contact")
    def existing_bookings(self, closure):
        return Reservation.objects.filter(date=closure.date, status=Reservation.Status.CONFIRMED).count()


@admin.register(Table)
class TableAdmin(admin.ModelAdmin):
    list_display = ["label", "seats"]


class ReadOnlyAdmin(admin.ModelAdmin):
    """Status changes go through the booking rules on the staff page, never straight to the table."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Reservation)
class ReservationAdmin(ReadOnlyAdmin):
    list_display = ["starts_at", "name", "party", "table", "status"]
    list_filter = ["status", "date"]
    search_fields = ["name", "email"]


@admin.register(StatusChange)
class StatusChangeAdmin(ReadOnlyAdmin):
    list_display = ["at", "reservation", "from_status", "to_status", "detail", "by"]


@admin.register(Enquiry)
class EnquiryAdmin(ReadOnlyAdmin):
    list_display = ["created_at", "kind", "name", "email", "answered_at"]
    list_filter = ["kind"]
