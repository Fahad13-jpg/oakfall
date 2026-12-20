"""House rules: opening hours, party sizes and how long a table is held."""
from datetime import UTC, date, datetime, time, timedelta

from django.utils import timezone

NAME = "Oakfall"
STREET = "14 Foundry Lane"
TOWN = "Ashford, New York"
ADDRESS = f"{STREET}, {TOWN}"
PHONE = "(212)\u00a0555\u20110142"  # no-break space and hyphen. 555-01xx numbers are reserved for fiction.
PHONE_LINK = "tel:+12125550142"
EMAIL = "hello@oakfall.example"
SEATS = 48
OPENING = [("Monday", "Closed"), ("Tuesday to Thursday", "5 PM to 9 PM"), ("Friday and Saturday", "5 PM to 10 PM"), ("Sunday", "5 PM to 9 PM")]

MAX_PARTY = 8
BOOKING_DAYS = 35
SLOT = timedelta(minutes=30)
BOOKING_NOTICE = timedelta(hours=1)
CANCEL_NOTICE = timedelta(hours=2)
WALK_IN_GRACE = timedelta(minutes=30)  # staff can still use a seating time that has just started
KEEP_DAYS = 365  # guest details are deleted after this, see the purge_old command
MAX_ACTIVE_PER_EMAIL = 3

# Monday is 0. (first seating, last seating); a missing day is closed.
HOURS = {
    1: (time(17), time(21)), 2: (time(17), time(21)), 3: (time(17), time(21)),
    4: (time(17), time(22)), 5: (time(17), time(22)), 6: (time(17), time(21)),
}


def today() -> date:
    return timezone.localdate()


def turn(party: int) -> timedelta:
    return timedelta(minutes=90 if party <= 2 else 120 if party <= 4 else 150)


def seating_times(day: date) -> list[time]:
    if day.weekday() not in HOURS:
        return []
    first, last = (datetime.combine(day, t) for t in HOURS[day.weekday()])
    return [(first + SLOT * i).time() for i in range((last - first) // SLOT + 1)]


def at(day: date, clock: time) -> datetime:
    """Restaurant wall-clock time as a UTC instant, so arithmetic stays right when the clocks change."""
    return timezone.make_aware(datetime.combine(day, clock)).astimezone(UTC)


def in_window(day: date) -> bool:
    return today() <= day < today() + timedelta(days=BOOKING_DAYS)
