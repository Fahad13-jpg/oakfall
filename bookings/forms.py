import re
import uuid

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from . import house
from .models import Enquiry


def single_line(value):
    """Control characters can forge email headers and log lines."""
    if re.search(r"[\x00-\x1f\x7f\u2028\u2029]", value):
        raise ValidationError("Remove line breaks or special characters.")


def phone_number(value):
    if not re.fullmatch(r"\+?[\d\s().-]+", value) or len(re.sub(r"\D", "", value)) < 7:
        raise ValidationError("Enter a full phone number, like 555 010 0199.")


class AccessibleErrors:
    """Tie each error message to its field for screen readers."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            for name in set(self.errors) & set(self.fields):
                self.fields[name].widget.attrs.update({"aria-invalid": "true", "aria-describedby": f"{name}-error"})


class WhenForm(forms.Form):
    party = forms.IntegerField(min_value=1, max_value=house.MAX_PARTY)
    date = forms.DateField(input_formats=["%Y-%m-%d"])

    def clean_date(self):
        day = self.cleaned_data["date"]
        if not house.in_window(day):
            raise ValidationError("Choose a date from the calendar.")
        return day


class MoveForm(WhenForm):
    time = forms.TimeField(input_formats=["%H:%M"], error_messages={"required": "Choose a time."})


class BookingForm(AccessibleErrors, WhenForm):
    request_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    time = forms.TimeField(input_formats=["%H:%M"], error_messages={"required": "Choose a time."})
    name = forms.CharField(
        max_length=80, validators=[single_line], error_messages={"required": "Enter your name."},
        widget=forms.TextInput(attrs={"autocomplete": "name"}))
    email = forms.EmailField(
        max_length=254, error_messages={"required": "Enter your email.", "invalid": "Enter an email like name@example.com."},
        widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    phone = forms.CharField(
        max_length=24, validators=[phone_number], error_messages={"required": "Enter a phone number."},
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}))
    notes = forms.CharField(
        required=False, max_length=300, label="Allergies or requests",
        widget=forms.Textarea(attrs={"rows": 3}))
    # Hidden from people. Simple bots fill it in.
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))

    def clean_email(self):
        return self.cleaned_data["email"].lower()


class StaffBookingForm(BookingForm):
    """For phone bookings and walk-ins, where a name may be all we have."""
    email = forms.EmailField(required=False, max_length=254, error_messages={"invalid": "Enter an email like name@example.com."})
    phone = forms.CharField(required=False, max_length=24, validators=[phone_number], widget=forms.TextInput(attrs={"type": "tel"}))


class FindForm(AccessibleErrors, forms.Form):
    reference = forms.CharField(max_length=12, label="Booking reference", error_messages={"required": "Enter your booking reference."},
                                widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}))
    email = forms.EmailField(max_length=254, error_messages={"required": "Enter the email you booked with.", "invalid": "Enter an email like name@example.com."},
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class ContactForm(AccessibleErrors, forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.TextInput(attrs={"tabindex": "-1", "autocomplete": "off"}))
    kind = Enquiry.Kind.QUESTION

    class Meta:
        model = Enquiry
        fields = ["name", "email", "phone", "message"]
        widgets = {
            "name": forms.TextInput(attrs={"autocomplete": "name"}),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
            "phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
            "message": forms.Textarea(attrs={"rows": 6}),
        }
        error_messages = {
            "name": {"required": "Enter your name."},
            "email": {"required": "Enter your email.", "invalid": "Enter an email like name@example.com."},
            "message": {"required": "Write a message."},
        }

    def clean_name(self):
        single_line(self.cleaned_data["name"])
        return self.cleaned_data["name"]

    def clean_phone(self):
        if self.cleaned_data["phone"]:
            phone_number(self.cleaned_data["phone"])
        return self.cleaned_data["phone"]

    def save(self, commit=True):
        self.instance.kind = self.kind
        return super().save(commit)


class EventForm(ContactForm):
    kind = Enquiry.Kind.EVENT
    event_date = forms.DateField(label="Preferred date", input_formats=["%Y-%m-%d"], error_messages={"required": "Choose a date.", "invalid": "Choose a date."},
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    guests = forms.IntegerField(label="Number of guests", min_value=house.MAX_PARTY + 1, max_value=house.SEATS, error_messages={
        "required": "Enter the number of guests.", "min_value": f"For up to {house.MAX_PARTY} guests, book a table online.",
        "max_value": f"We seat up to {house.SEATS}."})

    class Meta(ContactForm.Meta):
        fields = ["name", "email", "phone", "event_date", "guests", "message"]
        labels = {"message": "Tell us about the event"}

    def clean_event_date(self):
        if self.cleaned_data["event_date"] <= house.today():
            raise ValidationError("Choose a date in the future.")
        return self.cleaned_data["event_date"]


class StaffLoginForm(AuthenticationForm):
    error_messages = {
        "invalid_login": "That username and password do not match.",
        "inactive": "That username and password do not match.",
    }
