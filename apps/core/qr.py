import base64
import io

import qrcode
import qrcode.image.svg


def qr_svg(data, box_size=6):
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=box_size, border=1)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def qr_data_uri(data):
    img = qrcode.make(data, border=1)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def barcode_svg(value):
    """Code128 barcode as inline SVG (used for lab sample labels)."""
    import barcode
    from barcode.writer import SVGWriter

    buf = io.BytesIO()
    barcode.get("code128", value, writer=SVGWriter()).write(
        buf, options={"module_height": 10, "font_size": 8, "text_distance": 3, "quiet_zone": 2}
    )
    svg = buf.getvalue().decode()
    return svg[svg.find("<svg") :]
