from django.conf import settings
from django.contrib import admin

from ag.models import AssembleeGenerale, Resolution


class LectureSeule:
    """L'interface porte les règles d'ordre et de repli : rien ne s'écrit ici."""

    def has_view_permission(self, request, obj=None):
        return settings.MODULE_AG and super().has_view_permission(request, obj)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ResolutionInline(LectureSeule, admin.TabularInline):
    model = Resolution
    extra = 0
    fields = ["rang", "titre", "majorite", "si_rejet_de", "si_adoption_de"]


@admin.register(AssembleeGenerale)
class AssembleeAdmin(LectureSeule, admin.ModelAdmin):
    list_display = ["titre", "date", "lieu"]
    inlines = [ResolutionInline]
