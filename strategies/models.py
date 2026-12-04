"""Anonymous usage counts. User accounts use django.contrib.auth."""

from django.db import models
from django.utils.translation import gettext_lazy as _


class UsageCount(models.Model):
    """How often something was done on one day: one row per (day, event, page, language).

    Nothing about the visitor (address, account, browser) is stored, only the number."""

    day = models.DateField(_("day"))
    event = models.CharField(_("event"), max_length=20)
    page = models.CharField(_("page"), max_length=40, blank=True)
    language = models.CharField(_("language"), max_length=5, blank=True)
    count = models.PositiveIntegerField(_("count"), default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "event", "page", "language"], name="one_count_per_key")]
        ordering = ["-day", "event", "page"]
        verbose_name = _("usage count")
        verbose_name_plural = _("usage counts")

    def __str__(self) -> str:
        return f"{self.day} {self.event} {self.page} {self.language}: {self.count}"
