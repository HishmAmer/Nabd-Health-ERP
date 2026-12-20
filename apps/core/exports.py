import io
from decimal import Decimal

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils import timezone


def xlsx_response(filename, headers, rows, title=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Sheet")[:30]
    ws.sheet_view.rightToLeft = True
    ws.append([str(h) for h in headers])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0E6B6B")
        cell.alignment = Alignment(horizontal="center")
    for row in rows:
        ws.append([_xl(v) for v in row])
    for column in ws.columns:
        width = max(len(str(c.value or "")) for c in column)
        ws.column_dimensions[column[0].column_letter].width = min(max(width + 2, 10), 50)
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    response = HttpResponse(
        buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response


def _xl(value):
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "tzinfo") and getattr(value, "tzinfo", None) is not None:
        return timezone.localtime(value).replace(tzinfo=None)
    if value is None or isinstance(value, (int, float, str)) or hasattr(value, "year"):
        return value
    return str(value)


def render_pdf(template, context, request=None):
    from weasyprint import HTML

    from .models import ClinicSettings

    context = {"clinic": ClinicSettings.load(), "now": timezone.now(), **context}
    html = render_to_string(template, context, request=request)
    return HTML(string=html, base_url=ASSET_BASE, url_fetcher=_local_fetcher()).write_pdf()


ASSET_BASE = "http://nabd.local/"


def _local_fetcher():
    """Read /static/ and /media/ from disk. Fetching over HTTP would call this server from inside a request
    and fail on login-protected media; any other URL is refused so a document never reaches the network."""
    import re
    from pathlib import Path
    from urllib.parse import unquote, urlparse

    from django.conf import settings
    from django.contrib.staticfiles import finders
    from django.utils._os import safe_join
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    def local_file(url):
        if not url.startswith(ASSET_BASE):
            return None
        path = unquote(urlparse(url).path)
        if path.startswith(settings.STATIC_URL):
            name = path[len(settings.STATIC_URL) :]
            built = Path(safe_join(settings.STATIC_ROOT, name))
            if built.is_file():
                return built
            found = finders.find(re.sub(r"\.[0-9a-f]{12}(\.[^./]+)$", r"\1", name))
            return Path(found) if found else None
        if path.startswith(settings.MEDIA_URL):
            return Path(safe_join(settings.MEDIA_ROOT, path[len(settings.MEDIA_URL) :]))
        return None

    class LocalFetcher(URLFetcher):
        def fetch(self, url, headers=None):
            file = local_file(url)
            if not file or not file.is_file():
                raise ValueError(f"Not a local asset: {url}")
            return URLFetcherResponse(url, body=file.read_bytes())

    return LocalFetcher()


def pdf_response(filename, template, context, request=None, inline=True):
    response = HttpResponse(render_pdf(template, context, request), content_type="application/pdf")
    disposition = "inline" if inline else "attachment"
    response["Content-Disposition"] = f'{disposition}; filename="{filename}.pdf"'
    return response
