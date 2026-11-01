from django.contrib import admin

from .models import Candidate, Organisation, Source

# Only metadata: what people search for and find belongs to them.


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ["user", "kind", "active", "last_run", "last_count", "last_error"]
    list_filter = ["kind", "active"]
    fields = list_display
    readonly_fields = fields


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = ["user", "origin", "status", "score", "found_at", "matched_at"]
    list_filter = ["origin", "status"]
    fields = list_display
    readonly_fields = fields


@admin.register(Organisation)
class OrganisationAdmin(admin.ModelAdmin):
    list_display = ["user", "kind", "watch_careers", "careers_checked_at", "created_at"]
    list_filter = ["kind", "watch_careers"]
    fields = list_display
    readonly_fields = fields
