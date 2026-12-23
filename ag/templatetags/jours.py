from django import template
from django.utils.formats import date_format

register = template.Library()


@register.filter
def jour(date, avec_nom=""):
    """« 1er juin 2027 », ou « mardi 1er juin 2027 » avec `jour:"nom"`.

    Le format français de Django écrit « 1 juin »."""
    if not date:
        return ""
    quantieme = "1er" if date.day == 1 else str(date.day)
    prefixe = date_format(date, "l") + " " if avec_nom else ""
    return f"{prefixe}{quantieme} {date_format(date, 'F Y')}"
