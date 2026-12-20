from django.conf import settings


def client_ip(request):
    """The visitor's address. Behind nginx the socket address is the proxy, so the header it sets is used,
    but only when configured: a header from an untrusted client could be forged."""
    header = getattr(settings, "CLIENT_IP_HEADER", "")
    if header and request.META.get(header):
        return request.META[header].split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")
