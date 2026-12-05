"""Anonymous usage counter: which solvers are used and what people download or copy."""

from __future__ import annotations

import logging

from django.db import DatabaseError, transaction
from django.db.models import F
from django.utils import timezone

from .catalog import PROBLEMS_BY_SLUG
from .models import UsageCount

logger = logging.getLogger(__name__)

SERVER_EVENTS = {"solve", "excel", "report", "notebook"}  # counted by the views
CLIENT_EVENTS = {"png", "svg", "csv", "python", "cite", "colab"}  # sent by the page (api/count/)
CITATION_PAGES = {"article", "package"}


def valid(event: str, page: str) -> bool:
    if event not in SERVER_EVENTS | CLIENT_EVENTS:
        return False
    if event == "cite":
        return page in CITATION_PAGES
    return page in PROBLEMS_BY_SLUG


def record(event: str, page: str, language: str = "") -> None:
    """Add one to today's count. Never raises: counting must not break a page."""
    if not valid(event, page):
        return
    try:
        with transaction.atomic():
            row, _created = UsageCount.objects.get_or_create(
                day=timezone.localdate(), event=event, page=page, language=(language or "")[:5],
            )
            UsageCount.objects.filter(pk=row.pk).update(count=F("count") + 1)
    except DatabaseError:
        logger.exception("Could not record usage %s %s", event, page)
