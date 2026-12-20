from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Permission, User
from django.contrib.auth.views import LoginView
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from . import house
from .forms import StaffBookingForm, StaffLoginForm, WhenForm
from .limits import allow, client_ip
from .models import Closure, Enquiry, Reservation, Table
from .services import NEXT, BookingError, change_status, create_booking
from .views import CONTACT_FIELDS, first_bookable_day, picker, times_fragment, too_many

Status = Reservation.Status
ACTIONS = {
    Status.SEATED: "Seat", Status.COMPLETED: "Finish", Status.NO_SHOW: "No-show",
    Status.CANCELLED: "Cancel", Status.CONFIRMED: "Undo",
}


@method_decorator(never_cache, name="dispatch")
class StaffLogin(LoginView):
    template_name = "staff/login.html"
    authentication_form = StaffLoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        # Per address to slow guessing, per account to slow guessing from many addresses.
        username = request.POST.get("username", "")[:150].lower()
        by_ip = allow("login-ip", client_ip(request), 10, 900)
        by_user = allow("login-user", username, 30, 900)
        return super().post(request, *args, **kwargs) if by_ip and by_user else too_many(request)


@require_POST
def demo(request):
    """Sign in as a read-only user. Exists only in DEMO_MODE, and never sees real guest details."""
    if not settings.DEMO_MODE:
        raise Http404
    if not allow("demo", client_ip(request), 30, 3600):
        return too_many(request)
    user, created = User.objects.get_or_create(username="demo-viewer")
    if created:
        user.set_unusable_password()
        user.save()
    if not user.has_perm("bookings.view_enquiry"):
        user.user_permissions.set(Permission.objects.filter(content_type__app_label="bookings", codename__in=["view_reservation", "view_enquiry"]))
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect("staff_day")


def masked(r):
    """Replace personal details before they reach the template."""
    r.name = f"{r.name[:1]}. (name hidden)"
    r.email = r.phone = ""
    r.notes = "Note hidden" if r.notes else ""
    return r


def shell(request):
    """What the staff navigation needs on every page."""
    return {"new_enquiries": Enquiry.objects.filter(answered_at=None).count(),
            "may_edit": request.user.has_perm("bookings.change_reservation")}


def with_actions(r, may_edit):
    r.actions = [(s.value, ACTIONS[s]) for s in NEXT[r.status]] if may_edit else []
    return r


@never_cache
@login_required
@permission_required("bookings.view_reservation", raise_exception=True)
@require_safe
def day(request):
    try:
        shown = date.fromisoformat(request.GET.get("date", ""))
        previous, following = shown - timedelta(days=1), shown + timedelta(days=1)
    except (ValueError, OverflowError):
        shown = house.today()
        previous, following = shown - timedelta(days=1), shown + timedelta(days=1)

    may_edit = request.user.has_perm("bookings.change_reservation")
    rows = list(Reservation.objects.filter(date=shown).select_related("table"))
    if not may_edit:
        rows = [masked(r) for r in rows]
    opening = house.at(shown, next(iter(house.HOURS.values()))[0])
    for r in rows:
        r.column = (r.starts_at - opening) // house.SLOT + 1
        r.span = (r.ends_at - r.starts_at) // house.SLOT
        with_actions(r, may_edit)

    on_floor = [r for r in rows if r.status not in (Status.CANCELLED, Status.NO_SHOW)]
    return render(request, "staff/day.html", {
        **shell(request),
        "day": shown, "previous": previous, "next": following, "today": house.today(), "rows": rows, "may_edit": may_edit,
        "covers": sum(r.party for r in on_floor), "parties": len(on_floor),
        "closure": Closure.objects.filter(date=shown).first(), "normally_closed": not house.seating_times(shown),
        "floor": [(t, [r for r in on_floor if r.table_id == t.id]) for t in Table.objects.order_by("id")],
        "ticks": [opening + timedelta(hours=h) for h in range(8)],
    })


@require_POST
@login_required
@permission_required("bookings.change_reservation", raise_exception=True)
def set_status(request, pk):
    r = get_object_or_404(Reservation, pk=pk)
    to = request.POST.get("status")
    try:
        if to not in Status.values:
            raise BookingError("invalid")
        change_status(pk, to, by=request.user)
    except BookingError as error:
        messages.error(request, f"Table {r.table.label} has been given to another party since then."
                       if error.code == "slot_taken" else "That booking changed in the meantime. Check it and try again.")
    return redirect(f"{reverse('staff_day')}?date={r.date.isoformat()}")


@never_cache
@login_required
@permission_required("bookings.change_reservation", raise_exception=True)
@require_safe
def search(request):
    """Only for staff who may see guest details. The demo user could otherwise guess names by searching."""
    query = request.GET.get("q", "").strip()[:100]
    rows = []
    if len(query) >= 2:
        match = Q(name__icontains=query) | Q(email__icontains=query) | Q(phone__icontains=query)
        code = query.replace("-", "").lower()
        if len(code) == 8 and all(c in "0123456789abcdef" for c in code):
            match |= Q(pk__gte=f"{code}-0000-0000-0000-000000000000", pk__lte=f"{code}-ffff-ffff-ffff-ffffffffffff")
        rows = [with_actions(r, True) for r in Reservation.objects.filter(match).select_related("table").order_by("-starts_at")[:50]]
    return render(request, "staff/search.html", {**shell(request), "query": query, "rows": rows})


@never_cache
@login_required
@permission_required("bookings.change_reservation", raise_exception=True)
@require_http_methods(["GET", "HEAD", "POST"])
def add(request):
    """Phone bookings and walk-ins."""
    rules = {"notice": -house.WALK_IN_GRACE}
    when = WhenForm(request.GET)
    party = when.cleaned_data["party"] if when.is_valid() else 2
    day = when.cleaned_data["date"] if when.is_valid() else first_bookable_day(party, **rules)
    form = StaffBookingForm(request.POST or None)
    if request.method == "POST":
        valid = form.is_valid()
        day, party = form.cleaned_data.get("date", day), form.cleaned_data.get("party", party)
        if valid:
            data = form.cleaned_data
            try:
                r, _ = create_booking(
                    request_key=data["request_key"], day=day, clock=data["time"], party=party, name=data["name"],
                    email=data["email"], phone=data["phone"], notes=data["notes"], by=request.user)
            except BookingError as error:
                form.add_error("time", "No table is free at that time." if error.code == "slot_taken" else "We are closed at that time.")
            else:
                messages.success(request, f"Booked {r.name} on table {r.table.label}. Reference {r.reference}.")
                return redirect(f"{reverse('staff_day')}?date={day.isoformat()}")
    return render(request, "staff/add.html", {
        **shell(request), "form": form, "contact_fields": CONTACT_FIELDS,
        **picker(day, party, form["time"].value() if form.is_bound else None, **rules),
    }, status=422 if form.is_bound else 200)


@never_cache
@login_required
@permission_required("bookings.change_reservation", raise_exception=True)
@require_safe
def add_times(request):
    return times_fragment(request, notice=-house.WALK_IN_GRACE)


@never_cache
@login_required
@permission_required("bookings.view_enquiry", raise_exception=True)
@require_safe
def enquiries(request):
    rows = list(Enquiry.objects.order_by("answered_at", "-created_at").select_related("answered_by")[:100])
    rows.sort(key=lambda e: e.answered_at is not None)  # unanswered first on every database
    if not request.user.has_perm("bookings.change_enquiry"):
        for e in rows:
            e.name, e.email, e.phone, e.message = f"{e.name[:1]}. (name hidden)", "", "", "Message hidden"
    return render(request, "staff/enquiries.html", {
        **shell(request), "rows": rows, "may_answer": request.user.has_perm("bookings.change_enquiry")})


@require_POST
@login_required
@permission_required("bookings.change_enquiry", raise_exception=True)
def answer(request, pk):
    enquiry = get_object_or_404(Enquiry, pk=pk)
    done = enquiry.answered_at is None
    enquiry.answered_at, enquiry.answered_by = (timezone.now(), request.user) if done else (None, None)
    enquiry.save(update_fields=["answered_at", "answered_by"])
    return redirect("staff_enquiries")
