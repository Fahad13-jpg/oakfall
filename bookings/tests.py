import io
import threading
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import house, limits
from .forms import BookingForm
from .models import Closure, Enquiry, RateHit, Reservation, StatusChange, TableHold
from .services import BookingError, availability, booking_token, change_status, create_booking, find_booking, from_token, move_booking

# Every test runs at Wednesday Jan 6 2027, 10:00 in the restaurant, and books for that Friday.
NOW = datetime(2027, 1, 6, 10, tzinfo=ZoneInfo("America/New_York"))
FRIDAY = NOW.date() + timedelta(days=2)
PLAIN_STATIC = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}


class Frozen:
    def setUp(self):
        super().setUp()
        self.freeze(NOW)
        call_command("seed", verbosity=0, stdout=io.StringIO())

    def freeze(self, moment):
        p = patch.object(timezone, "now", return_value=moment)
        p.start()
        self.addCleanup(p.stop)


def book(**changes):
    data = {"request_key": uuid.uuid4(), "day": FRIDAY, "clock": house.HOURS[4][0].replace(hour=19), "party": 8, "name": "Guest",
            "email": f"{uuid.uuid4().hex}@example.com", "phone": "5550100100", **changes}
    return create_booking(**data)[0]


class RuleTests(Frozen, TestCase):
    def code(self, **changes):
        with self.assertRaises(BookingError) as caught:
            book(**changes)
        return caught.exception.code

    def free(self, party=8):
        return [s.time.strftime("%H:%M") for s in availability(FRIDAY, party) if s.available]

    def test_only_table_for_eight_is_given_once(self):
        book()
        self.assertEqual(self.code(), "slot_taken")

    def test_database_itself_refuses_a_second_hold(self):
        r = book()
        with self.assertRaises(IntegrityError), transaction.atomic():
            TableHold.objects.create(reservation=r, table=r.table, slot=r.starts_at)

    def test_overlaps_are_hidden_then_freed_by_cancelling(self):
        before = self.free()
        r = book()
        self.assertEqual(self.free(), ["21:30", "22:00"])  # 150 minutes either side of 19:00
        change_status(r.pk, "cancelled")
        self.assertEqual(self.free(), before)

    def test_smallest_suitable_table_is_used(self):
        self.assertEqual([book(party=n).table.seats for n in (2, 3, 5, 7)], [2, 4, 6, 8])

    def test_repeated_request_returns_the_same_booking(self):
        key = uuid.uuid4()
        a = book(request_key=key, email="a@example.com", party=2)
        self.assertEqual(book(request_key=key, email="a@example.com", party=2).pk, a.pk)
        self.assertEqual(self.code(request_key=key, email="thief@example.com"), "slot_taken")

    def test_limit_per_email(self):
        for _ in range(3):
            book(email="a@example.com", party=2)
        self.assertEqual(self.code(email="a@example.com", party=2), "too_many")

    def test_unbookable_moments(self):
        Closure.objects.create(date=FRIDAY + timedelta(days=1))
        clock = house.HOURS[4][0]
        for day in (FRIDAY + timedelta(days=1), FRIDAY + timedelta(days=3), NOW.date() - timedelta(days=1), FRIDAY + timedelta(days=70)):
            self.assertEqual(self.code(day=day), "closed")
            self.assertEqual(availability(day, 2), [])
        self.assertEqual(self.code(clock=clock.replace(minute=10)), "closed")
        self.freeze(house.at(FRIDAY, clock.replace(hour=18, minute=30)))
        self.assertEqual(self.code(), "slot_taken")

    def test_daylight_saving_change(self):
        winter, summer = datetime(2027, 3, 13).date(), datetime(2027, 3, 14).date()
        clock = house.HOURS[4][0]
        self.assertEqual(house.at(summer, clock) - house.at(winter, clock), timedelta(hours=23))

    def test_status_rules(self):
        r = book()
        with self.assertRaises(BookingError):
            change_status(r.pk, "completed", by=User.objects.create(username="h"))
        host = User.objects.get(username="h")
        change_status(r.pk, "no_show", by=host)
        book()  # takes the freed table
        with self.assertRaises(BookingError) as caught:
            change_status(r.pk, "confirmed", by=host)
        self.assertEqual(caught.exception.code, "slot_taken")
        r.refresh_from_db()
        self.assertEqual((r.status, r.holds.count(), StatusChange.objects.count()), ("no_show", 0, 1))

    def test_guest_cannot_cancel_late(self):
        r = book()
        self.freeze(r.starts_at - timedelta(minutes=90))
        with self.assertRaises(BookingError):
            change_status(r.pk, "cancelled")

    def test_moving_a_booking(self):
        seven, six = (house.HOURS[4][0].replace(hour=h) for h in (19, 18))
        r = book()
        old = r.holds.count()
        # 18:00 overlaps the table's own 19:00 booking, which must not block the move.
        move_booking(r.pk, day=FRIDAY, clock=six, party=8)
        r.refresh_from_db()
        self.assertEqual((timezone.localtime(r.starts_at).hour, r.holds.count()), (18, old))
        saturday = FRIDAY + timedelta(days=1)
        book(day=saturday)
        with self.assertRaises(BookingError):
            move_booking(r.pk, day=saturday, clock=seven, party=8)
        r.refresh_from_db()
        self.assertEqual((r.date, r.holds.count()), (FRIDAY, old))  # the old booking survives a failed move
        move_booking(r.pk, day=FRIDAY, clock=six, party=2)
        r.refresh_from_db()
        self.assertEqual((r.table.seats, r.holds.count()), (2, 3))
        self.freeze(r.starts_at - timedelta(minutes=90))
        with self.assertRaises(BookingError):
            move_booking(r.pk, day=saturday, clock=six, party=2)

    def test_staff_may_book_at_short_notice(self):
        host = User.objects.create(username="h")
        seven = house.HOURS[4][0].replace(hour=19)
        self.freeze(house.at(FRIDAY, seven) + timedelta(minutes=20))
        self.assertEqual(self.code(party=2), "slot_taken")
        r = book(party=2, email="", phone="", by=host)
        self.assertEqual(StatusChange.objects.get(reservation=r).by, host)
        for _ in range(3):  # no per-email limit when there is no email
            book(party=2, email="", clock=seven.replace(hour=21), by=host)

    def test_lookup_needs_reference_and_email(self):
        r = book(email="a@example.com")
        self.assertEqual(find_booking(r.reference.lower(), "A@example.com"), r)
        for reference, email in ((r.reference, "b@example.com"), (r.reference, ""), ("", "a@example.com"), ("ZZZZZZZZ", "a@example.com")):
            self.assertIsNone(find_booking(reference, email))

    def test_old_details_are_deleted(self):
        book()
        Enquiry.objects.create(kind="question", name="A", email="a@example.com", message="Hi")
        call_command("purge_old", stdout=io.StringIO())
        self.assertEqual((Reservation.objects.count(), Enquiry.objects.count()), (1, 1))
        Enquiry.objects.update(created_at=NOW)
        self.freeze(NOW + timedelta(days=400))
        call_command("purge_old", stdout=io.StringIO())
        self.assertEqual((Reservation.objects.count(), Enquiry.objects.count(), TableHold.objects.count()), (0, 0, 0))

    def test_sample_bookings_top_up_without_repeating(self):
        def fill():
            call_command("seed", sample_bookings=True, verbosity=0, stdout=io.StringIO())
            return Reservation.objects.count(), Enquiry.objects.count()

        first = fill()
        self.assertGreater(first[0], 40)
        self.assertEqual(fill(), first)
        self.freeze(NOW + timedelta(days=3))
        later = fill()
        self.assertGreater(later[0], first[0])
        self.assertEqual(later[1], 2)

    def test_links_cannot_be_forged(self):
        a, b = book(), book(party=2)
        token = booking_token(a)
        self.assertEqual(from_token(token), a)
        self.assertIsNone(from_token(token.replace(str(a.pk), str(b.pk))))
        self.assertIsNone(from_token(str(a.pk)))

    def test_rate_limit(self):
        self.assertEqual([limits.allow("t", "a", 2, 60) for _ in range(3)], [True, True, False])
        self.assertTrue(limits.allow("t", "b", 2, 60))
        self.freeze(NOW + timedelta(seconds=60))
        self.assertTrue(limits.allow("t", "a", 2, 60))
        self.assertFalse(RateHit.objects.filter(key__endswith=":a").exists())  # callers are stored hashed


@override_settings(STORAGES=PLAIN_STATIC, SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=["testserver"], DEMO_MODE=True)
class WebTests(Frozen, TestCase):
    def form(self, **changes):
        return {"request_key": str(uuid.uuid4()), "date": FRIDAY.isoformat(), "time": "19:00", "party": "2", "name": "Ada Lovelace",
                "email": "Ada@Example.com", "phone": "+1 555 010 0199", "notes": "", "website": "", **changes}

    def post(self, **changes):
        return self.client.post(reverse("reserve"), self.form(**changes))

    def test_public_pages(self):
        for url in ("/", "/our-story/", "/private-events/", "/contact/", "/thank-you/", "/booking-policy/", "/privacy/", "/accessibility/", "/booking/", "/sitemap.xml", "/menu/", "/menu/?diet=vegan", "/reserve/", "/reserve/?party=99&date=nope", "/staff/login/", "/robots.txt", "/healthz"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertIn("script-src 'self';", response["Content-Security-Policy"])
            self.assertEqual(self.client.head(url).status_code, 200, url)
            self.assertEqual(response["X-Frame-Options"], "DENY")
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertNotRegex(response.content.decode(), r"<style|\sstyle=|\son\w+=|<script(?! src)")
        vegan = self.client.get("/menu/?diet=vegan")
        self.assertNotContains(vegan, "short ribs")
        self.assertNotContains(vegan, "salmon")  # Its photo goes with it.
        self.assertContains(self.client.get("/menu/"), "photos/salmon")

    def test_daily_task_needs_its_secret(self):
        self.assertEqual(self.client.get("/tasks/daily/", headers={"Authorization": "Bearer "}).status_code, 404)
        with override_settings(CRON_SECRET="s3cret-for-tests", DEMO_MODE=True):
            self.assertEqual(self.client.get("/tasks/daily/").status_code, 404)
            self.assertEqual(self.client.get("/tasks/daily/", headers={"Authorization": "Bearer wr\u00f6ng"}).status_code, 404)
            self.assertFalse(Reservation.objects.exists())
            self.assertEqual(self.client.get("/tasks/daily/", headers={"Authorization": "Bearer s3cret-for-tests"}).status_code, 200)
            self.assertTrue(Reservation.objects.exists())

    def test_book_view_and_cancel(self):
        response = self.post(notes="<script>alert(1)</script>")
        self.assertEqual(response.status_code, 302)
        page = self.client.get(response.url)
        self.assertContains(page, "Your table is booked")
        self.assertContains(page, "Ada Lovelace")
        self.assertContains(page, "&lt;script&gt;alert(1)")
        self.assertEqual(page["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertContains(self.client.get(response.url + "calendar.ics"), "DTSTART:20270109T000000Z")
        self.assertEqual(self.client.get(response.url + "cancel/").status_code, 405)
        self.assertContains(self.client.post(response.url + "cancel/", follow=True), "Your booking is canceled")
        self.assertEqual(self.client.get("/booking/forged.token/").status_code, 404)

    def test_change_and_find_a_booking(self):
        url = self.post().url
        self.assertContains(self.client.get(url + "change/"), "Save changes")
        self.assertContains(self.client.get(url + "times/", {"date": FRIDAY, "party": 2}), 'value="19:00"')
        response = self.client.post(url + "change/", {"date": FRIDAY, "time": "20:30", "party": "3"}, follow=True)
        self.assertContains(response, "Your booking has been changed.")
        self.assertContains(response, "8:30 PM")
        self.assertEqual(self.client.post(url + "change/", {"date": FRIDAY, "time": "20:10", "party": "3"}).status_code, 422)
        self.assertEqual(self.client.get("/booking/forged/change/").status_code, 404)

        r = Reservation.objects.get()
        self.assertEqual(self.client.post("/booking/", {"reference": r.reference, "email": "ada@example.com"}).url, url)
        codes = [self.client.post("/booking/", {"reference": "00000000", "email": "ada@example.com"}).status_code for _ in range(10)]
        self.assertEqual((codes[0], codes[-1]), (422, 429))

    @override_settings(EMAIL_HOST="smtp.example", ENQUIRY_EMAIL="owner@example.com")
    def test_emails(self):
        url = self.post().url
        self.client.post(url + "change/", {"date": FRIDAY, "time": "20:30", "party": "3"})
        self.client.post(url + "cancel/")
        self.client.post("/contact/", {"name": "Ada", "email": "ada@example.com", "message": "Hello"})
        self.assertEqual([m.subject for m in mail.outbox], [
            "Booking confirmed: Friday, January 8 at 7:00 PM", "Booking changed: Friday, January 8 at 8:30 PM",
            "Booking canceled: Friday, January 8 at 8:30 PM", "New inquiry: Question"])
        self.assertIn(f"http://testserver{url}", mail.outbox[0].body)
        self.assertEqual((mail.outbox[0].to, mail.outbox[3].to, mail.outbox[3].reply_to), (["ada@example.com"], ["owner@example.com"], ["ada@example.com"]))
        with patch("bookings.mail.EmailMessage.send", side_effect=OSError), self.assertLogs("bookings", "WARNING"):
            self.assertEqual(self.post().status_code, 302)  # a mail failure does not lose the booking

    def test_enquiries(self):
        event = {"name": "Ada", "email": "ada@example.com", "event_date": "2027-03-01", "guests": "24", "message": "<b>Dinner</b>", "website": ""}
        for bad in ({"event_date": "2026-01-01"}, {"guests": "8"}, {"guests": "49"}, {"message": ""}, {"name": "A\nB: c"}, {"phone": "abc"}):
            self.assertEqual(self.client.post("/private-events/", {**event, **bad}).status_code, 422, bad)
        self.assertFalse(Enquiry.objects.exists())
        self.assertRedirects(self.client.post("/private-events/", event), "/thank-you/")
        self.client.post("/contact/", {**event, "website": "spam"})
        self.assertEqual(self.client.post("/contact/", event).status_code, 429)  # ninth post this hour
        e = Enquiry.objects.get()
        self.assertEqual((e.kind, e.guests), ("event", 24))

        self.client.post(reverse("staff_demo"))
        html = self.client.get("/staff/enquiries/").content.decode()
        self.assertNotRegex(html, r"Ada|ada@|Dinner")
        for url in ("/staff/search/?q=ada", "/staff/add/", "/staff/add/times/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(f"/staff/enquiries/{e.pk}/").status_code, 403)

        host = User.objects.create_user("host")
        host.groups.add(Group.objects.get(name="Hosts"))
        self.client.force_login(host)
        self.assertContains(self.client.get("/staff/enquiries/"), "&lt;b&gt;Dinner&lt;/b&gt;")
        self.client.post(f"/staff/enquiries/{e.pk}/")
        e.refresh_from_db()
        self.assertEqual(e.answered_by, host)

    def test_host_adds_and_searches(self):
        host = User.objects.create_user("host")
        host.groups.add(Group.objects.get(name="Hosts"))
        self.client.force_login(host)
        response = self.client.post("/staff/add/", self.form(email="", phone="", name="Walk-in Wendy"), follow=True)
        self.assertContains(response, "Booked Walk-in Wendy on table")
        r = Reservation.objects.get()
        for query in ("wendy", r.reference):
            self.assertContains(self.client.get("/staff/search/", {"q": query}), "Walk-in Wendy")
        self.assertContains(self.client.get("/staff/search/", {"q": "nobody"}), "No bookings match")

    def test_server_rejects_bad_input(self):
        bad = {"date": "2027-02-30", "time": "19:07", "party": "9", "name": "Ada\r\nBcc: x@example.com", "email": "ada@",
               "phone": "<b>1234567</b>", "notes": "x" * 301, "request_key": "1", "website": "spam"}
        for field, value in bad.items():
            self.assertIn(self.post(**{field: value}).status_code, (422, 429), field)
        for field in ("date", "time", "party", "name", "email", "phone", "request_key"):
            self.assertEqual(self.post(**{field: ""}).status_code, 422, field)
        self.assertFalse(Reservation.objects.exists())

    def test_lost_slot_keeps_what_was_typed(self):
        book()
        response = self.post(party="8")
        self.assertContains(response, "That time was just taken.", status_code=422)
        self.assertContains(response, "Ada Lovelace", status_code=422)

    def test_booking_posts_are_limited_and_need_csrf(self):
        codes = [self.post(email="bad").status_code for _ in range(21)]
        self.assertEqual((codes[0], codes[-1]), (422, 429))
        strict = Client(enforce_csrf_checks=True)
        for url in (reverse("reserve"), reverse("staff_login"), reverse("staff_demo")):
            self.assertEqual(strict.post(url, self.form()).status_code, 403)

    def test_login_is_limited(self):
        codes = [self.client.post(reverse("staff_login"), {"username": "owner", "password": "x"}).status_code for _ in range(11)]
        self.assertEqual((codes[9], codes[10]), (200, 429))
        self.assertIn("/staff/login/", self.client.get("/office/login/").url)

    def test_login_does_not_redirect_off_site(self):
        User.objects.create_user("host", password="a-long-enough-pass")
        response = self.client.post(reverse("staff_login"), {"username": "host", "password": "a-long-enough-pass", "next": "https://evil.example/"})
        self.assertEqual(response.url, reverse("staff_day"))

    def test_staff_access_by_role(self):
        r = book(name="Grace Hopper", email="grace@example.com", notes="Secret note")
        day, status = f"/staff/?date={FRIDAY}", reverse("staff_status", args=[r.pk])
        self.assertEqual(self.client.get(day).status_code, 302)
        self.assertEqual(self.client.post(status, {"status": "seated"}).status_code, 302)

        self.client.post(reverse("staff_demo"))
        html = self.client.get(day).content.decode()
        self.assertNotRegex(html, r"Grace|Hopper|grace@|Secret note|5550100100")
        self.assertEqual(self.client.post(status, {"status": "seated"}).status_code, 403)
        self.assertEqual(self.client.get("/office/bookings/reservation/", follow=True).status_code, 403)
        r.refresh_from_db()
        self.assertEqual(r.status, "confirmed")

        host = User.objects.create_user("host", password="x")
        host.groups.add(Group.objects.get(name="Hosts"))
        self.client.force_login(host)
        self.assertContains(self.client.get(day), "Grace Hopper")
        self.client.post(status, {"status": "seated"})
        self.client.post(status, {"status": "nonsense"})
        r.refresh_from_db()
        self.assertEqual(r.status, "seated")
        self.assertEqual(StatusChange.objects.get().by, host)

    def test_staff_dates_survive_nonsense(self):
        self.client.post(reverse("staff_demo"))
        for value in ("", "x", "0001-01-01", "9999-12-31", "2027-13-01"):
            self.assertEqual(self.client.get("/staff/", {"date": value}).status_code, 200, value)

    @override_settings(DEMO_MODE=False)
    def test_demo_is_off_unless_enabled(self):
        self.assertEqual(self.client.post(reverse("staff_demo")).status_code, 404)

    def test_office_pages_open_for_owner(self):
        self.client.force_login(User.objects.create_superuser("boss", password="x"))
        book()
        for name in ("menuitem", "closure", "table", "reservation", "statuschange"):
            self.assertEqual(self.client.get(f"/office/bookings/{name}/").status_code, 200, name)
        self.assertEqual(self.client.get("/office/bookings/reservation/add/").status_code, 403)

    def test_proxy_header_is_ignored_unless_configured(self):
        request = self.client.get("/", headers={"X-Forwarded-For": "6.6.6.6, 1.2.3.4"}).wsgi_request
        self.assertEqual(limits.client_ip(request), "127.0.0.1")
        with override_settings(TRUSTED_PROXY_COUNT=1):
            self.assertEqual(limits.client_ip(request), "1.2.3.4")

    def test_form_lowercases_email(self):
        form = BookingForm(self.form())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["email"], "ada@example.com")


class RaceTests(Frozen, TransactionTestCase):
    def race(self, jobs):
        results, barrier = [], threading.Barrier(len(jobs))

        def run(changes):
            try:
                barrier.wait()
                results.append(book(**changes).pk)
            except BookingError as error:
                results.append(error.code)
            except Exception as error:  # surfaced by the assertion below
                results.append(repr(error))
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
        [t.start() for t in threads]
        [t.join() for t in threads]
        return results

    def test_ten_people_want_the_last_table(self):
        results = self.race([{}] * 10)
        self.assertEqual(results.count("slot_taken"), 9, results)
        self.assertEqual(Reservation.objects.count(), 1)

    def test_double_click_makes_one_booking(self):
        same = {"request_key": uuid.uuid4(), "email": "a@example.com", "party": 2}
        results = self.race([same] * 4)
        self.assertEqual(len(set(results)), 1, results)

    def test_parallel_requests_cannot_beat_the_email_limit(self):
        results = self.race([{"email": "a@example.com", "party": 2}] * 6)
        self.assertEqual(results.count("too_many"), 3, results)
