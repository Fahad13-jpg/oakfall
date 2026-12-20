import os
import random
import uuid
from datetime import timedelta

from django.contrib.auth.models import Group, Permission, User
from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand

from bookings import house
from bookings.models import Enquiry, MenuItem, Reservation, Table
from bookings.services import BookingError, availability, create_booking

TABLES = [(str(n), 2 if n <= 4 else 4 if n <= 9 else 6 if n <= 11 else 8) for n in range(1, 13)]

# name, station, price, diet, gluten free, allergens, description
MENU = [
    ("Grilled beef short ribs", "flame", 34, "", False, "mustard, gluten", "Black pepper glaze, pickled red onion, grilled bread."),
    ("Wood-grilled salmon", "flame", 29, "", True, "fish", "Crisp skin, shaved zucchini, lime and herbs."),
    ("Garlic prawns", "flame", 17, "", True, "shellfish, milk", "Grilled in the shell with garlic and chili butter."),
    ("Charred leeks", "flame", 13, "vegan", True, "nuts", "Hazelnut dressing, parsley, lemon."),
    ("Grilled flatbread", "flame", 7, "vegan", False, "gluten", "Made daily, brushed with rosemary oil."),
    ("Tomahawk steak for two", "coals", 98, "", True, "milk", "40 oz bone-in rib steak, roast carrots, thyme butter."),
    ("Half chicken", "coals", 27, "", True, "", "Brined overnight, with lemon and pan juices."),
    ("Roasted cabbage", "coals", 21, "vegan", True, "soy", "White bean puree and chili crisp."),
    ("Corn on the cob", "coals", 9, "vegetarian", True, "milk", "Smoked butter and sea salt."),
    ("Ash-baked potatoes", "ash", 9, "vegan", True, "", "Crushed with olive oil, garlic and thyme."),
    ("Ash-roasted beets", "ash", 14, "vegetarian", True, "milk, nuts", "Goat cheese, walnuts and beet greens."),
    ("Smoked eggplant", "ash", 19, "vegan", True, "sesame", "Tahini, pomegranate and mint."),
    ("Beef tartare", "cold", 18, "", False, "egg, gluten, mustard", "Hand-cut tenderloin, egg yolk, grilled bread."),
    ("House salad", "cold", 12, "vegetarian", True, "milk, nuts", "Greens, shaved carrot, olives, walnuts and feta."),
    ("Caramel brownie sundae", "cold", 12, "vegetarian", False, "milk, gluten, egg", "Vanilla ice cream, warm caramel, chocolate brownie."),
    ("Blood orange sorbet", "cold", 9, "vegan", True, "", "Two scoops with fresh mint."),
    ("Smoked old fashioned", "bar", 16, "vegan", True, "", "Bourbon, maple, bitters, orange and rosemary."),
    ("Grilled lemon sour", "bar", 15, "vegetarian", True, "egg", "Gin, charred lemon, honey and egg white."),
    ("House red or white", "bar", 12, "vegan", True, "sulfites", "By the glass. Ask for this week's bottles."),
    ("Draft lager", "bar", 8, "vegan", False, "gluten", "16 oz."),
    ("Ginger and lime soda", "bar", 7, "vegan", True, "", "Made in house, no alcohol."),
]
GUESTS = [f"{first} Sample" for first in (
    "Amara", "Ben", "Chloe", "Diego", "Emre", "Fatima", "Grace", "Hiro", "Imani", "Jonas", "Kavya", "Leo", "Mina", "Noor")]


class Command(BaseCommand):
    help = "Create tables, menu, the Hosts group and the first owner. Safe to repeat: existing rows are left alone."

    def add_arguments(self, parser):
        parser.add_argument("--sample-bookings", action="store_true", help="Also fill any day of the coming week that has no made-up bookings yet.")

    def handle(self, *args, sample_bookings, **options):
        for label, seats in TABLES:
            Table.objects.get_or_create(label=label, defaults={"seats": seats})
        for i, (name, station, price, diet, gf, allergens, description) in enumerate(MENU):
            MenuItem.objects.get_or_create(name=name, defaults={
                "station": station, "price": price, "diet": diet, "gluten_free": gf,
                "allergens": allergens, "description": description, "position": i})
        hosts, _ = Group.objects.get_or_create(name="Hosts")
        hosts.permissions.add(*Permission.objects.filter(
            content_type__app_label="bookings", codename__in=["view_reservation", "change_reservation", "view_enquiry", "change_enquiry"]))

        username, password = os.environ.get("OWNER_USERNAME"), os.environ.get("OWNER_PASSWORD")
        if username and password and not User.objects.filter(is_superuser=True).exists():
            validate_password(password)
            User.objects.create_superuser(username, password=password)
            self.stdout.write(f"Created owner account: {username}")

        if sample_bookings:
            made = 0
            filled = set(Reservation.objects.filter(email__endswith="@sample.example").values_list("date", flat=True))
            for offset in range(8):
                day = house.today() + timedelta(days=offset)
                if day in filled:
                    continue
                rng = random.Random(day.toordinal())
                for i in range(13):
                    party = rng.choice([1, 2, 2, 2, 3, 4, 4, 5, 6])
                    free = [s.time for s in availability(day, party) if s.available]
                    if not free:
                        continue
                    name = rng.choice(GUESTS)
                    try:
                        create_booking(
                            request_key=uuid.uuid4(), day=day, clock=rng.choice(free), party=party, name=name,
                            email=f"guest-{day}-{i}@sample.example", phone="555 010 0100",
                            notes=rng.choice(["", "", "", "Window seat if possible", "Nut allergy at the table"]))
                        made += 1
                    except BookingError:
                        pass
            if not Enquiry.objects.exists():
                self.sample_enquiries()
            self.stdout.write(f"Created {made} sample bookings")
        self.stdout.write(self.style.SUCCESS("Ready."))

    def sample_enquiries(self):
        Enquiry.objects.create(
            kind="event", name="Priya Sample", email="priya@sample.example", phone="555 010 0100", guests=24,
            event_date=house.today() + timedelta(days=45),
            message="We are planning a retirement dinner for 24 people. Do you offer a set menu, and can we bring a cake?")
        Enquiry.objects.create(
            kind="question", name="Tom Sample", email="tom@sample.example",
            message="Is there a step-free entrance? One of our group uses a wheelchair.")
