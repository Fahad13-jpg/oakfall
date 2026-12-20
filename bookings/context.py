from django.conf import settings

from . import house


def restaurant(request):
    return {"house": house, "demo_mode": settings.DEMO_MODE, "canonical": request.build_absolute_uri(request.path)}
