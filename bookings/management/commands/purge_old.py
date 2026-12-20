from datetime import timedelta

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from bookings import house
from bookings.models import Enquiry, RateHit, Reservation


class Command(BaseCommand):
    help = f"Delete guest details older than {house.KEEP_DAYS} days, as the privacy page promises. Run it daily."

    def handle(self, *args, **options):
        limit = timezone.now() - timedelta(days=house.KEEP_DAYS)
        bookings = Reservation.objects.filter(ends_at__lt=limit)
        enquiries = Enquiry.objects.filter(created_at__lt=limit)
        self.stdout.write(f"Deleting {bookings.count()} bookings and {enquiries.count()} enquiries.")
        bookings.delete()
        enquiries.delete()
        RateHit.objects.filter(window__lt=timezone.now() - timedelta(days=1)).delete()
        call_command("clearsessions")
