from django.contrib import admin

from .models import UsageCount


@admin.register(UsageCount)
class UsageCountAdmin(admin.ModelAdmin):
    """Usage statistics: filter by event, language and date; nothing here identifies a visitor."""

    list_display = ("day", "event", "page", "language", "count")
    list_filter = ("event", "language", "day")
    search_fields = ("page",)
    date_hierarchy = "day"
    readonly_fields = ("day", "event", "page", "language", "count")

    def has_add_permission(self, request):
        return False
