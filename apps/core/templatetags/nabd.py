import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django import template
from django.utils import formats
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.core.crud import badge, tone_for

register = template.Library()
ICONS_FILE = Path(__file__).resolve().parent.parent / "icons.json"


@lru_cache(maxsize=1)
def _icons():
    try:
        return json.loads(ICONS_FILE.read_text())
    except FileNotFoundError:
        return {}


# Icons whose meaning depends on reading direction (mirrored under RTL by CSS).
DIRECTIONAL = {
    "chevron-left",
    "chevron-right",
    "arrow-left",
    "arrow-right",
    "log-out",
    "undo-2",
    "redo-2",
    "panel-left-close",
    "panel-left-open",
    "chevrons-left",
    "chevrons-right",
    "corner-down-left",
}


@register.simple_tag
def icon(name, size=18, cls=""):
    body = _icons().get(name, _icons().get("circle", ""))
    flip = " icon-dir" if name in DIRECTIONAL else ""
    return mark_safe(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" '
        f'class="icon shrink-0{flip} {cls}" aria-hidden="true">{body}</svg>'
    )


@register.simple_tag
def status_badge(value, label=None):
    return badge(value, label if label is not None else value)


@register.filter
def tone(value):
    return tone_for(value)


@register.filter
def money(value, places=2):
    if value in (None, ""):
        return "—"
    try:
        value = Decimal(value)
    except Exception:
        return value
    return formats.number_format(value, places, use_l10n=True, force_grouping=True)


@register.filter
def pct(value, places=1):
    if value in (None, ""):
        return "—"
    return f"{Decimal(value):.{places}f}%"


@register.filter
def get_item(d, key):
    return d.get(key) if hasattr(d, "get") else None


@register.inclusion_tag("core/partials/field.html")
def field(bound_field, span=None, hint=None):
    return {"f": bound_field, "span": span, "hint": hint or bound_field.help_text}


@register.simple_tag(takes_context=True)
def qs_replace(context, **kwargs):
    query = context["request"].GET.copy()
    for k, v in kwargs.items():
        if v in (None, ""):
            query.pop(k, None)
        else:
            query[k] = v
    return query.urlencode()


@register.simple_tag
def delta(current, previous):
    """KPI comparison: arrow + percentage versus the previous period."""
    current, previous = Decimal(current or 0), Decimal(previous or 0)
    if previous == 0:
        return format_html('<span class="kpi-delta text-muted">{}</span>', "—")
    change = (current - previous) / previous * 100
    up = change >= 0
    arrow = "trending-up" if up else "trending-down"
    cls = "text-success" if up else "text-danger"
    return format_html(
        '<span class="kpi-delta {}">{} <span dir="ltr">{}</span></span>',
        cls,
        icon(arrow, 14),
        f"{'+' if up else ''}{change:.1f}%",
    )


@register.filter
def has_perm(user, perm):
    return user.has_perm(perm)


@register.filter
def jsonify(value):
    return mark_safe(json.dumps(value, default=str, ensure_ascii=False))


@register.filter
def index(sequence, i):
    try:
        return sequence[i]
    except (IndexError, KeyError, TypeError):
        return None
