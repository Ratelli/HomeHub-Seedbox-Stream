import base64

import qrcode

from qrcode.image.svg import SvgPathFillImage


def generate_qrcode(data):

    if not data:
        return None

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4
    )

    qr.add_data(data)

    qr.make(fit=True)

    image = qr.make_image(
        image_factory=SvgPathFillImage
    )

    svg = image.to_string(encoding="utf-8")

    encoded = base64.b64encode(svg).decode("ascii")

    return f"data:image/svg+xml;base64,{encoded}"
