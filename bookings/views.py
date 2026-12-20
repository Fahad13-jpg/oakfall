from datetime import UTC, timedelta

from django.conf import settings
from django.contrib import messages
from django.core.management import call_command
from django.db import connection
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from . import house
from .forms import BookingForm, ContactForm, EventForm, FindForm, MoveForm, WhenForm
from .limits import allow, client_ip
from .mail import send_cancellation, send_confirmation, send_enquiry
from .models import Closure, MenuItem, Reservation
from .services import (
    BookingError, availability, booking_token, can_cancel, change_status, create_booking, find_booking, from_token,
    move_booking,
)

# key: (name, description, home page photo, its alt text)
STATIONS = {
    "flame": ("Flame", "Grilled quickly over a live oak fire.", "ribs", "Charred short ribs, sliced on a board"),
    "coals": ("Coals", "Cooked slowly over glowing embers.", "tomahawk", "Tomahawk steak in an iron pan with roast carrots"),
    "ash": ("Ash", "Buried in hot ash and roasted whole.", "rosemary-potatoes", "Roast potatoes with rosemary"),
    "cold": ("Cold", "Raw plates, salads and desserts.", "sundae", "Ice cream with hot caramel poured over a wafer"),
    "bar": ("Bar", "Cocktails, wine, beer and drinks without alcohol.", "cocktail", "Whiskey cocktail with rosemary and dried orange"),
}
# The menu page shows one dish from each section: (dish name, photo, alt text). Without that dish there is no photo.
MENU_PHOTOS = {
    "flame": ("Wood-grilled salmon", "salmon", "Grilled salmon with zucchini and herbs"),
    "coals": ("Corn on the cob", "corn", "Charred corn cobs with herbs and salt"),
    "ash": ("Ash-baked potatoes", "ash-potatoes", "Golden potatoes on a dark roasting tray"),
    "cold": ("House salad", "salad", "Salad of greens, red onion, olives and walnuts"),
    "bar": ("Smoked old fashioned", "cocktail", "Whiskey cocktail with rosemary and dried orange"),
}
TROUBLE = {
    "slot_taken": "That time was just taken. Your details are saved below. Please choose another time.",
    "closed": "We are closed at that time. Please choose another day.",
    "too_many": f"This email already has {house.MAX_ACTIVE_PER_EMAIL} upcoming bookings. Call us on {house.PHONE} to add another.",
    "invalid": f"This booking can no longer be changed online. Call us on {house.PHONE}.",
}
CONTACT_FIELDS = ["name", "email", "phone", "notes"]


def too_many(request):
    return render(request, "notice.html", {
        "title": "Too many attempts", "message": f"Please wait a few minutes and try again, or call us on {house.PHONE}."}, status=429)


def stations(items):
    items = list(items)
    names = {item.name for item in items}
    return [{"key": key, "name": name, "line": line, "photo": photo, "alt": alt,
             "dish": dict(zip(("name", "photo", "alt"), MENU_PHOTOS[key])) if MENU_PHOTOS[key][0] in names else None,
             "items": [i for i in items if i.station == key]}
            for key, (name, line, photo, alt) in STATIONS.items()]


def calendar():
    """Whole weeks, Monday first, covering the booking window. Days outside it are None."""
    today = house.today()
    last = today + timedelta(days=house.BOOKING_DAYS - 1)
    closed = set(Closure.objects.filter(date__range=(today, last)).values_list("date", flat=True))
    day, weeks = today - timedelta(days=today.weekday()), []
    while day <= last:
        week = []
        for _ in range(7):
            inside = today <= day <= last
            week.append({"date": day, "open": bool(house.seating_times(day)) and day not in closed,
                         "new_month": day.day == 1 or day == today} if inside else None)
            day += timedelta(days=1)
        weeks.append(week)
    return weeks


def first_bookable_day(party, **rules):
    """The first day that still has a free table, so nobody lands on a full evening."""
    days = [d["date"] for week in calendar() for d in week if d and d["open"]]
    return next((d for d in days[:14] if any(s.available for s in availability(d, party, **rules))), days[0] if days else house.today())


def picker(day, party, chosen=None, **rules):
    """Everything the guests, day and time controls need."""
    return {"weeks": calendar(), "day": day, "party": party, "parties": range(1, house.MAX_PARTY + 1),
            "slots": availability(day, party, **rules), "chosen": chosen}


def times_fragment(request, **rules):
    """The list of times as HTML, fetched when the party size or day changes."""
    if not allow("times", client_ip(request), 120, 60):
        return HttpResponse(status=429)
    when = WhenForm(request.GET)
    if not when.is_valid():
        return HttpResponse(status=400)
    day, party = when.cleaned_data["date"], when.cleaned_data["party"]
    return render(request, "_times.html", {"slots": availability(day, party, **rules), "day": day, "party": party})


@require_safe
def home(request):
    all_stations = stations(MenuItem.objects.filter(available=True))
    return render(request, "home.html", {
        "stations": [s for s in all_stations if s["key"] != "bar"],
        "parties": range(1, house.MAX_PARTY + 1),
        "days": [d for week in calendar() for d in week if d and d["open"]][:14],
    })


@require_safe
def menu(request):
    diet = request.GET.get("diet", "")
    items = MenuItem.objects.all()
    if diet == "vegan":
        items = items.filter(diet="vegan")
    elif diet == "vegetarian":
        items = items.filter(diet__in=["vegan", "vegetarian"])
    elif diet == "gluten-free":
        items = items.filter(gluten_free=True)
    else:
        diet = ""
    return render(request, "menu.html", {
        "stations": [s for s in stations(items) if s["items"]], "diet": diet, "count": len(items),
        "diets": [("", "Full menu"), ("vegetarian", "Vegetarian"), ("vegan", "Vegan"), ("gluten-free", "Gluten-free")],
    })


def enquiry_page(request, template, form_class):
    form = form_class(request.POST or None)
    if request.method == "POST":
        if not allow("enquiry", client_ip(request), 8, 3600):
            return too_many(request)
        if form.is_valid():
            if form.cleaned_data["website"]:
                return too_many(request)
            send_enquiry(form.save())
            return redirect("thanks")
    return render(request, template, {"form": form}, status=422 if form.is_bound else 200)


@require_http_methods(["GET", "HEAD", "POST"])
def contact(request):
    return enquiry_page(request, "contact.html", ContactForm)


@require_http_methods(["GET", "HEAD", "POST"])
def events(request):
    return enquiry_page(request, "events.html", EventForm)


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def reserve(request):
    when = WhenForm(request.GET)
    if when.is_valid():
        day, party = when.cleaned_data["date"], when.cleaned_data["party"]
    else:
        party = 2
        day = first_bookable_day(party)
    form = BookingForm()

    if request.method == "POST":
        if not allow("book", client_ip(request), 20, 3600):
            return too_many(request)
        form = BookingForm(request.POST)
        valid = form.is_valid()
        day = form.cleaned_data.get("date", day)
        party = form.cleaned_data.get("party", party)
        if valid:
            data = form.cleaned_data
            if data["website"]:
                return too_many(request)
            try:
                reservation, created = create_booking(
                    request_key=data["request_key"], day=day, clock=data["time"], party=party,
                    name=data["name"], email=data["email"], phone=data["phone"], notes=data["notes"])
            except BookingError as error:
                form.add_error("time", TROUBLE[error.code])
            else:
                link = reverse("booking", args=[booking_token(reservation)])
                if created and send_confirmation(reservation, request.build_absolute_uri(link)):
                    Reservation.objects.filter(pk=reservation.pk).update(emailed=True)
                return redirect(link)

    return render(request, "reserve.html", {
        "form": form, "contact_fields": CONTACT_FIELDS,
        **picker(day, party, form["time"].value() if form.is_bound else None),
    }, status=422 if form.is_bound else 200)


@never_cache
@require_safe
def times(request):
    return times_fragment(request)


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def find(request):
    form = FindForm(request.POST or None)
    if request.method == "POST":
        if not allow("find", client_ip(request), 10, 900):
            return too_many(request)
        if form.is_valid():
            email = form.cleaned_data["email"].lower()
            if not allow("find-email", email, 10, 900):
                return too_many(request)
            reservation = find_booking(form.cleaned_data["reference"], email)
            if reservation:
                return redirect("booking", token=booking_token(reservation))
            form.add_error(None, "We could not find an upcoming booking with that reference and email. Check both and try again.")
    return render(request, "find.html", {"form": form}, status=422 if form.is_bound else 200)


def _private(response):
    # The URL is the key to the booking, so keep it out of caches, search and Referer headers.
    response["Referrer-Policy"] = "same-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _find(token):
    reservation = from_token(token)
    if not reservation:
        raise Http404
    return reservation


@never_cache
@require_safe
def booking(request, token):
    r = _find(token)
    return _private(render(request, "booking.html", {
        "r": r, "token": token, "can_cancel": can_cancel(r), "upcoming": r.starts_at > timezone.now()}))


@never_cache
@require_POST
def cancel(request, token):
    r = _find(token)
    try:
        send_cancellation(change_status(r.pk, Reservation.Status.CANCELLED))
    except BookingError:
        messages.error(request, TROUBLE["invalid"])
    return _private(redirect("booking", token=token))


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def move(request, token):
    r = _find(token)
    if not can_cancel(r):
        messages.error(request, TROUBLE["invalid"])
        return _private(redirect("booking", token=token))
    form = MoveForm(request.POST or None)
    day, party = r.date, r.party
    chosen = timezone.localtime(r.starts_at).strftime("%H:%M")
    if request.method == "POST":
        if not allow("book", client_ip(request), 20, 3600):
            return too_many(request)
        valid = form.is_valid()
        day, party = form.cleaned_data.get("date", day), form.cleaned_data.get("party", party)
        chosen = form["time"].value()
        if valid:
            try:
                r = move_booking(r.pk, day=day, clock=form.cleaned_data["time"], party=party)
            except BookingError as error:
                form.add_error("time", TROUBLE[error.code])
            else:
                send_confirmation(r, request.build_absolute_uri(reverse("booking", args=[token])), changed=True)
                messages.success(request, "Your booking has been changed.")
                return _private(redirect("booking", token=token))
    return _private(render(request, "move.html", {
        "r": r, "token": token, "form": form, **picker(day, party, chosen, ignore=r)}, status=422 if form.is_bound else 200))


@never_cache
@require_safe
def move_times(request, token):
    return _private(times_fragment(request, ignore=_find(token)))


@never_cache
@require_safe
def calendar_file(request, token):
    r = _find(token)
    stamp = "%Y%m%dT%H%M%SZ"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Oakfall//Bookings//EN", "BEGIN:VEVENT", f"UID:{r.pk}@oakfall",
        f"DTSTAMP:{r.created_at.astimezone(UTC):{stamp}}", f"DTSTART:{r.starts_at.astimezone(UTC):{stamp}}",
        f"DTEND:{r.ends_at.astimezone(UTC):{stamp}}", f"SUMMARY:Dinner at {house.NAME}, table for {r.party}",
        f"LOCATION:{house.ADDRESS}", "END:VEVENT", "END:VCALENDAR", "",
    ]
    response = HttpResponse("\r\n".join(lines), content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="oakfall-booking.ics"'
    return _private(response)


PUBLIC = ["home", "menu", "story", "events", "contact", "reserve", "booking_policy", "privacy", "accessibility"]


@require_safe
def sitemap(request):
    return render(request, "sitemap.xml", {"urls": [request.build_absolute_uri(reverse(n)) for n in PUBLIC]}, content_type="application/xml")


@require_safe
def robots(request):
    return HttpResponse(
        "User-agent: *\nDisallow: /booking/\nDisallow: /staff/\nDisallow: /office/\n"
        f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}\n", content_type="text/plain")


@require_safe
def health(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


@never_cache
@require_safe
def daily(request):
    """Run once a day by the host's scheduler. Deletes old guest details and, on the demo, refills the sample bookings."""
    if not settings.CRON_SECRET or not constant_time_compare(request.headers.get("Authorization", ""), f"Bearer {settings.CRON_SECRET}"):
        raise Http404
    call_command("purge_old")
    if settings.DEMO_MODE:
        call_command("seed", sample_bookings=True)
    return HttpResponse("done", content_type="text/plain")
