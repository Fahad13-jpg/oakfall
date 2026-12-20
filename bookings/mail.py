import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.utils import timezone

from . import house

log = logging.getLogger("bookings")


def _send(subject, text, to, reply_to=None) -> bool:
    """Plain text, so guest input can never become markup. A failed email never undoes the work it reports."""
    if not settings.EMAIL_HOST or not to:
        return False
    try:
        EmailMessage(subject, text, to=[to], reply_to=[reply_to] if reply_to else None).send()
    except OSError as error:  # SMTP and network errors
        log.warning("Email failed: %s", type(error).__name__)
        return False
    return True


def when(r) -> str:
    local = timezone.localtime(r.starts_at)
    return f"{local:%A, %B} {local.day} at {local.hour % 12 or 12}:{local:%M %p}"


def send_confirmation(r, link, changed=False) -> bool:
    return _send(
        f"{'Booking changed' if changed else 'Booking confirmed'}: {when(r)}",
        f"Your table for {r.party} at {house.NAME} is {'now ' if changed else ''}booked for {when(r)}.\n\n"
        f"Reference: {r.reference}\nAddress: {house.ADDRESS}\nPhone: {house.PHONE}\n\n"
        f"View, change or cancel your booking:\n{link}\n\nAnyone with this link can manage the booking, so keep it private.",
        r.email)


def send_cancellation(r) -> bool:
    return _send(f"Booking canceled: {when(r)}", f"Your booking {r.reference} at {house.NAME} for {when(r)} is canceled.", r.email)


def send_enquiry(enquiry) -> bool:
    details = f"Date: {enquiry.event_date}\nGuests: {enquiry.guests}\n" if enquiry.event_date else ""
    return _send(f"New inquiry: {enquiry.get_kind_display()}", f"From: {enquiry.name}\n{details}\n{enquiry.message}",
                 settings.ENQUIRY_EMAIL, reply_to=enquiry.email)
