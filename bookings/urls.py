from django.contrib.auth.views import LogoutView
from django.templatetags.static import static
from django.urls import path
from django.views.generic import RedirectView, TemplateView

from . import staff, views


def page(template):
    return TemplateView.as_view(template_name=template)


urlpatterns = [
    path("", views.home, name="home"),
    path("menu/", views.menu, name="menu"),
    path("our-story/", page("story.html"), name="story"),
    path("private-events/", views.events, name="events"),
    path("contact/", views.contact, name="contact"),
    path("thank-you/", page("thanks.html"), name="thanks"),
    path("booking-policy/", page("policies/booking.html"), name="booking_policy"),
    path("privacy/", page("policies/privacy.html"), name="privacy"),
    path("accessibility/", page("policies/accessibility.html"), name="accessibility"),

    path("reserve/", views.reserve, name="reserve"),
    path("reserve/times/", views.times, name="times"),
    path("booking/", views.find, name="find"),
    path("booking/<str:token>/", views.booking, name="booking"),
    path("booking/<str:token>/change/", views.move, name="move"),
    path("booking/<str:token>/times/", views.move_times, name="move_times"),
    path("booking/<str:token>/cancel/", views.cancel, name="cancel"),
    path("booking/<str:token>/calendar.ics", views.calendar_file, name="calendar"),

    path("staff/", staff.day, name="staff_day"),
    path("staff/add/", staff.add, name="staff_add"),
    path("staff/add/times/", staff.add_times, name="staff_add_times"),
    path("staff/search/", staff.search, name="staff_search"),
    path("staff/enquiries/", staff.enquiries, name="staff_enquiries"),
    path("staff/enquiries/<int:pk>/", staff.answer, name="staff_answer"),
    path("staff/reservations/<uuid:pk>/status/", staff.set_status, name="staff_status"),
    path("staff/login/", staff.StaffLogin.as_view(), name="staff_login"),
    path("staff/logout/", LogoutView.as_view(), name="staff_logout"),
    path("staff/demo/", staff.demo, name="staff_demo"),

    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
    path("favicon.ico", lambda request: RedirectView.as_view(url=static("brand/favicon.svg"))(request)),
    path("healthz", views.health, name="health"),
    path("tasks/daily/", views.daily, name="daily"),
]
