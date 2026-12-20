"""Configuration-driven CRUD screens.

Each module declares a ``Crud`` subclass per model; this keeps list/form/detail/export
behaviour (branch scoping, permissions, HTMX tables, soft delete) identical everywhere.
"""

import contextlib
import datetime
from dataclasses import dataclass, field
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import FieldDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.forms import modelform_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import formats, timezone
from django.utils.html import format_html
from django.utils.text import capfirst
from django.utils.translation import gettext as _

from .exports import pdf_response, xlsx_response
from .forms import StyledModelForm
from .permissions import perm_name

STATUS_TONES = {
    "success": {
        "active",
        "paid",
        "approved",
        "accepted",
        "completed",
        "finished",
        "verified",
        "posted",
        "received",
        "dispensed",
        "signed",
        "closed",
        "present",
        "done",
        "resolved",
        "ready",
        "sent",
        "delivered",
        "open_ok",
    },
    "warning": {
        "pending",
        "draft",
        "requested",
        "booked",
        "partial",
        "partially_paid",
        "submitted",
        "in_progress",
        "scheduled",
        "waiting",
        "partially_rejected",
        "on_leave",
        "late",
        "open",
        "processing",
        "queued",
        "collected",
        "checked_in",
        "in_consultation",
        "partially_received",
        "sample_collected",
        "urgent",
        "performed",
    },
    "danger": {
        "cancelled",
        "rejected",
        "no_show",
        "failed",
        "critical",
        "expired",
        "overdue",
        "absent",
        "void",
        "terminated",
        "out_of_service",
        "out_of_order",
        "disposed",
        "refunded",
        "stat",
    },
    "info": {
        "resulted",
        "reported",
        "confirmed",
        "issued",
        "ordered",
        "in_review",
        "result_ready",
        "arrived",
        "maintenance",
    },
}


def tone_for(value):
    value = str(value or "").lower()
    for tone, values in STATUS_TONES.items():
        if value in values:
            return tone
    return "neutral"


def badge(value, label=None):
    return format_html('<span class="badge badge-{}">{}</span>', tone_for(value), label if label is not None else value)


@dataclass
class Column:
    field: str
    label: str = None
    num: bool = False
    link: bool = False
    badge: bool = False
    accessor: object = None
    sortable: bool = True
    ltr: bool = False


@dataclass
class Action:
    label: str
    url_name: str
    icon: str = "chevron-left"
    perm: str = None
    post: bool = False
    confirm: str = None
    condition: object = None


@dataclass
class Inline:
    title: str
    accessor: str
    columns: list = field(default_factory=list)


def resolve_attr(obj, path):
    for part in path.split("__"):
        if obj is None:
            return None
        display = getattr(obj, f"get_{part}_display", None)
        obj = display() if callable(display) else getattr(obj, part, None)
        if callable(obj) and not hasattr(obj, "all"):
            obj = obj()
    return obj


def raw_attr(obj, path):
    for part in path.split("__"):
        obj = getattr(obj, part, None) if obj is not None else None
    return obj


def format_value(value):
    if value is None or value == "":
        return format_html('<span class="text-muted">—</span>')
    if isinstance(value, bool):
        return badge("active" if value else "cancelled", _("Yes") if value else _("No"))
    if isinstance(value, Decimal):
        return formats.number_format(value, 2, use_l10n=True, force_grouping=True)
    if isinstance(value, datetime.datetime):
        value = timezone.localtime(value) if timezone.is_aware(value) else value
        return formats.date_format(value, "Y-m-d H:i")
    if isinstance(value, datetime.time):
        return formats.time_format(value, "H:i")
    if hasattr(value, "year") and hasattr(value, "day"):
        return formats.date_format(value, "Y-m-d")
    if hasattr(value, "all"):
        return ", ".join(str(v) for v in value.all()) or "—"
    if hasattr(value, "url") and hasattr(value, "name"):
        return (
            format_html('<a class="link" href="{}" target="_blank">{}</a>', value.url, _("Open file")) if value else "—"
        )
    return str(value)


def plain_value(value):
    if hasattr(value, "all"):
        return ", ".join(str(v) for v in value.all())
    if isinstance(value, bool):
        return _("Yes") if value else _("No")
    if hasattr(value, "url") and hasattr(value, "name"):
        return value.name if value else ""
    if isinstance(value, (Decimal, int, float, str)) or value is None or hasattr(value, "year"):
        return value
    return str(value)


class Crud:
    model = None
    namespace = None
    slug = None
    fields = None
    form_class = None
    columns = ()
    search_fields = ()
    filters = ()
    date_filter = None
    ordering = ("-id",)
    select_related = ()
    prefetch_related = ()
    paginate_by = 25
    detail_fields = None
    inlines = ()
    row_actions = ()
    detail_actions = ()
    allow_create = True
    allow_edit = True
    allow_delete = True
    icon = "list"
    list_template = "core/crud/list.html"
    form_template = "core/crud/form.html"
    detail_template = "core/crud/detail.html"
    empty_text = None
    form_sections = None
    # [(title, InlineFormSet)] edited together with the main form, e.g. document lines.
    formsets = ()

    def __init__(self):
        self.opts = self.model._meta
        self.slug = self.slug or self.opts.model_name

    # --- naming -----------------------------------------------------------
    @property
    def title(self):
        return capfirst(self.opts.verbose_name)

    @property
    def title_plural(self):
        return capfirst(self.opts.verbose_name_plural)

    def url_name(self, action):
        return f"{self.namespace}:{self.slug}_{action}"

    def perm(self, action):
        return perm_name(self.model, action)

    # --- data -------------------------------------------------------------
    def get_queryset(self, request):
        qs = self.model._default_manager.all()
        if hasattr(qs, "for_branch"):
            qs = qs.for_branch(getattr(request, "branch", None))
        if self.select_related:
            qs = qs.select_related(*self.select_related)
        if self.prefetch_related:
            qs = qs.prefetch_related(*self.prefetch_related)
        return qs

    def get_form_class(self, request, obj=None):
        if self.form_class:
            return self.form_class
        fields = self.fields or [
            f.name
            for f in self.opts.fields + self.opts.many_to_many
            if f.editable and not f.auto_created and f.name not in {"id", "number"}
        ]
        return modelform_factory(self.model, form=StyledModelForm, fields=fields)

    def get_object(self, request, pk):
        return get_object_or_404(self.get_queryset(request), pk=pk)

    def can_edit(self, request, obj):
        return self.allow_edit and request.user.has_perm(self.perm("change"))

    def can_delete(self, request, obj):
        return self.allow_delete and request.user.has_perm(self.perm("delete"))

    def get_initial(self, request):
        return {k: v for k, v in request.GET.items() if k in {f.name for f in self.opts.fields}}

    def on_saved(self, request, obj, created):
        pass

    def success_url(self, obj):
        try:
            return reverse(self.url_name("detail"), args=[obj.pk])
        except Exception:
            return reverse(self.url_name("list"))

    def extra_detail_context(self, request, obj):
        return {}

    # --- list helpers -----------------------------------------------------
    def get_columns(self):
        if self.columns:
            return [c if isinstance(c, Column) else Column(c) for c in self.columns]
        return [Column("__str__", self.title, link=True, sortable=False)]

    def column_label(self, col):
        if col.label:
            return col.label
        try:
            f = self.opts.get_field(col.field.split("__")[0])
            return capfirst(f.verbose_name)
        except FieldDoesNotExist:
            return col.field

    def _filter_field(self, name):
        """Resolves ``exam__modality`` style paths to the final model field."""
        opts, f = self.opts, None
        for part in name.split("__"):
            f = opts.get_field(part)
            if f.is_relation and f.related_model is not None:
                opts = f.related_model._meta
        return f

    def filter_specs(self, request):
        specs = []
        for name in self.filters:
            f = self._filter_field(name)
            current = request.GET.get(name, "")
            if f.choices:
                options = [(str(k), v) for k, v in f.choices]
            elif f.get_internal_type() == "BooleanField":
                options = [("1", _("Yes")), ("0", _("No"))]
            elif f.is_relation:
                qs = f.related_model._default_manager.all()
                branch = getattr(request, "branch", None)
                if branch is not None and any(x.name == "branch" for x in f.related_model._meta.fields):
                    qs = qs.filter(branch=branch)
                options = [(str(o.pk), str(o)) for o in qs[:300]]
            else:
                continue
            specs.append({"name": name, "label": capfirst(f.verbose_name), "options": options, "current": current})
        return specs

    def apply_filters(self, request, qs):
        q = request.GET.get("q", "").strip()
        if q and self.search_fields:
            cond = Q()
            for f in self.search_fields:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        for name in self.filters:
            value = request.GET.get(name)
            if value in (None, ""):
                continue
            f = self._filter_field(name)
            if f.get_internal_type() == "BooleanField":
                value = value == "1"
            qs = qs.filter(**{name: value})
        if self.date_filter:
            if request.GET.get("date_from"):
                qs = qs.filter(
                    **{
                        f"{self.date_filter}__date__gte" if self._is_dt() else f"{self.date_filter}__gte": request.GET[
                            "date_from"
                        ]
                    }
                )
            if request.GET.get("date_to"):
                qs = qs.filter(
                    **{
                        f"{self.date_filter}__date__lte" if self._is_dt() else f"{self.date_filter}__lte": request.GET[
                            "date_to"
                        ]
                    }
                )
        order = request.GET.get("o")
        sortable = {c.field for c in self.get_columns() if c.sortable and c.field != "__str__"}
        if order and order.lstrip("-") in sortable:
            qs = qs.order_by(order, "-pk")
        elif self.ordering:
            qs = qs.order_by(*self.ordering)
        return qs

    def _is_dt(self):
        return self.opts.get_field(self.date_filter).get_internal_type() == "DateTimeField"

    def render_cell(self, obj, col):
        value = (
            col.accessor(obj)
            if col.accessor
            else (str(obj) if col.field == "__str__" else resolve_attr(obj, col.field))
        )
        if col.badge:
            raw = col.accessor(obj) if col.accessor else raw_attr(obj, col.field)
            html = badge(raw, value)
        else:
            html = format_value(value)
        if col.ltr:
            html = format_html('<span dir="ltr" class="ltr-inline">{}</span>', html)
        if col.link:
            with contextlib.suppress(Exception):
                html = format_html(
                    '<a class="link font-medium" href="{}">{}</a>',
                    reverse(self.url_name("detail"), args=[obj.pk]),
                    html,
                )
        return html

    def row_action_links(self, request, obj):
        links = []
        user = request.user
        if user.has_perm(self.perm("view")):
            links.append({"label": _("View"), "url": reverse(self.url_name("detail"), args=[obj.pk]), "icon": "eye"})
        if self.can_edit(request, obj):
            links.append({"label": _("Edit"), "url": reverse(self.url_name("update"), args=[obj.pk]), "icon": "pencil"})
        for a in self.row_actions:
            if a.perm and not user.has_perm(a.perm):
                continue
            if a.condition and not a.condition(obj):
                continue
            links.append(
                {
                    "label": a.label,
                    "url": reverse(a.url_name, args=[obj.pk]),
                    "icon": a.icon,
                    "post": a.post,
                    "confirm": a.confirm,
                }
            )
        if self.can_delete(request, obj):
            links.append(
                {
                    "label": _("Delete"),
                    "url": reverse(self.url_name("delete"), args=[obj.pk]),
                    "icon": "trash-2",
                    "post": True,
                    "danger": True,
                    "confirm": _("Delete this record? It will be archived and hidden from lists."),
                }
            )
        return links

    # --- views ------------------------------------------------------------
    def list_view(self, request):
        if not request.user.has_perm(self.perm("view")):
            raise PermissionDenied
        qs = self.apply_filters(request, self.get_queryset(request))
        columns = self.get_columns()
        export = request.GET.get("export")
        if export in {"xlsx", "pdf"}:
            if not request.user.has_perm(self.perm("print")):
                raise PermissionDenied
            return self.export(request, qs[:5000], columns, export)
        page = Paginator(qs, self.paginate_by).get_page(request.GET.get("page"))
        rows = [
            {
                "obj": obj,
                "cells": [(self.render_cell(obj, c), c.num) for c in columns],
                "actions": self.row_action_links(request, obj),
            }
            for obj in page.object_list
        ]
        ctx = {
            "crud": self,
            "page_obj": page,
            "rows": rows,
            "headers": [
                {
                    "label": self.column_label(c),
                    "field": c.field,
                    "num": c.num,
                    "sortable": c.sortable and c.field != "__str__",
                }
                for c in columns
            ],
            "filters": self.filter_specs(request),
            "q": request.GET.get("q", ""),
            "order": request.GET.get("o", ""),
            "can_create": self.allow_create and request.user.has_perm(self.perm("add")),
            "can_export": request.user.has_perm(self.perm("print")),
            "date_filter": self.date_filter,
            "querystring": request.GET.urlencode(),
        }
        if request.htmx and request.htmx.target == "crud-table":
            return render(request, "core/crud/_table.html", ctx)
        return render(request, self.list_template, ctx)

    def export(self, request, qs, columns, kind):
        headers = [self.column_label(c) for c in columns]
        data = []
        for obj in qs:
            row = []
            for c in columns:
                v = (
                    c.accessor(obj)
                    if c.accessor
                    else (str(obj) if c.field == "__str__" else resolve_attr(obj, c.field))
                )
                row.append(plain_value(v))
            data.append(row)
        name = f"{self.slug}-{timezone.localdate():%Y%m%d}"
        if kind == "xlsx":
            return xlsx_response(name, headers, data, title=str(self.title_plural))
        return pdf_response(
            name, "core/pdf/table.html", {"title": self.title_plural, "headers": headers, "rows": data}, request
        )

    def form_view(self, request, pk=None):
        obj = self.get_object(request, pk) if pk else None
        if obj is None:
            if not (self.allow_create and request.user.has_perm(self.perm("add"))):
                raise PermissionDenied
        elif not self.can_edit(request, obj):
            raise PermissionDenied
        form_class = self.get_form_class(request, obj)
        if request.method == "POST":
            form = form_class(request.POST, request.FILES, instance=obj, request=request)
            formsets = self.build_formsets(request, obj, data=request.POST, files=request.FILES)
            if form.is_valid() and all(fs.is_valid() for _t, fs in formsets):
                created = obj is None
                try:
                    with transaction.atomic():
                        saved = form.save()
                        for _t, fs in formsets:
                            fs.instance = saved
                            fs.save()
                        self.on_saved(request, saved, created)
                except ValidationError as exc:
                    if created:
                        form.instance.pk = None
                    form.add_error(None, exc)
                else:
                    messages.success(request, _("Saved."))
                    return redirect(request.POST.get("next") or self.success_url(saved))
        else:
            form = form_class(instance=obj, initial=self.get_initial(request) if obj is None else None, request=request)
            formsets = self.build_formsets(request, obj)
        return render(
            request,
            self.form_template,
            {
                "crud": self,
                "form": form,
                "formsets": formsets,
                "object": obj,
                "sections": self.form_sections,
                "next": request.GET.get("next", ""),
            },
        )

    def build_formsets(self, request, obj, data=None, files=None):
        return [
            (
                title,
                fs_class(data, files, instance=obj or self.model(), prefix=f"fs{i}", form_kwargs={"request": request}),
            )
            for i, (title, fs_class) in enumerate(self.formsets)
        ]

    def detail_view(self, request, pk):
        if not request.user.has_perm(self.perm("view")):
            raise PermissionDenied
        obj = self.get_object(request, pk)
        names = self.detail_fields or [
            f.name for f in self.opts.fields if f.name not in {"id", "is_deleted", "deleted_at", "updated_by"}
        ]
        fields = []
        for name in names:
            try:
                label = capfirst(self.opts.get_field(name.split("__")[0]).verbose_name)
            except FieldDoesNotExist:
                label = name
            fields.append((label, format_value(resolve_attr(obj, name))))
        inlines = []
        for inline in self.inlines:
            items = resolve_attr(obj, inline.accessor)
            items = list(items.all()) if hasattr(items, "all") else list(items or [])
            cols = [c if isinstance(c, Column) else Column(c) for c in inline.columns]
            model = items[0]._meta if items else None
            heads = []
            for c in cols:
                label = c.label
                if not label and model:
                    try:
                        label = capfirst(model.get_field(c.field.split("__")[0]).verbose_name)
                    except FieldDoesNotExist:
                        label = c.field
                heads.append({"label": label or c.field, "num": c.num})
            inline_rows = [
                [(format_value(c.accessor(i) if c.accessor else resolve_attr(i, c.field)), c.num) for c in cols]
                for i in items
            ]
            inlines.append({"title": inline.title, "headers": heads, "rows": inline_rows})
        actions = []
        for a in self.detail_actions:
            if (a.perm and not request.user.has_perm(a.perm)) or (a.condition and not a.condition(obj)):
                continue
            actions.append(
                {
                    "label": a.label,
                    "url": reverse(a.url_name, args=[obj.pk]),
                    "icon": a.icon,
                    "post": a.post,
                    "confirm": a.confirm,
                }
            )
        ctx = {
            "crud": self,
            "object": obj,
            "fields": fields,
            "inlines": inlines,
            "actions": actions,
            "can_edit": self.can_edit(request, obj),
            "can_delete": self.can_delete(request, obj),
            **self.extra_detail_context(request, obj),
        }
        return render(request, self.detail_template, ctx)

    def delete_view(self, request, pk):
        if request.method != "POST":
            raise Http404
        obj = self.get_object(request, pk)
        if not self.can_delete(request, obj):
            raise PermissionDenied
        try:
            obj.delete()
            messages.success(request, _("Deleted."))
        except ProtectedError:
            messages.error(request, _("This record is linked to other records and cannot be deleted."))
        return redirect(self.url_name("list"))

    def urls(self):
        s = self.slug
        return [
            path(f"{s}/", login_required(self.list_view), name=f"{s}_list"),
            path(f"{s}/new/", login_required(self.form_view), name=f"{s}_create"),
            path(f"{s}/<int:pk>/", login_required(self.detail_view), name=f"{s}_detail"),
            path(f"{s}/<int:pk>/edit/", login_required(self.form_view), name=f"{s}_update"),
            path(f"{s}/<int:pk>/delete/", login_required(self.delete_view), name=f"{s}_delete"),
        ]


def crud_urls(*cruds):
    patterns = []
    for c in cruds:
        patterns += c().urls()
    return patterns
