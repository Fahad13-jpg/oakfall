import random
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import RateHit


def client_ip(request) -> str:
    """X-Forwarded-For can be forged, so only entries added by our own proxies are believed."""
    if settings.TRUSTED_PROXY_COUNT:
        hops = [h.strip() for h in request.headers.get("X-Forwarded-For", "").split(",")]
        if len(hops) >= settings.TRUSTED_PROXY_COUNT:
            return hops[-settings.TRUSTED_PROXY_COUNT]
    return request.META.get("REMOTE_ADDR", "")


def allow(bucket: str, who: str, limit: int, seconds: int) -> bool:
    """Count this attempt and say whether it is within the limit. Callers are stored as keyed hashes."""
    now = timezone.now()
    window = now - timedelta(seconds=now.timestamp() % seconds)
    window = window.replace(microsecond=0)
    row, _ = RateHit.objects.get_or_create(key=f"{bucket}:{salted_hmac('rate', who).hexdigest()[:32]}", window=window)
    RateHit.objects.filter(pk=row.pk).update(hits=F("hits") + 1)
    row.refresh_from_db(fields=["hits"])
    if random.random() < 0.01:
        RateHit.objects.filter(window__lt=now - timedelta(days=1)).delete()
    return row.hits <= limit
