from io import BytesIO
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph


INK = HexColor("#201b2b")
MUTED = HexColor("#645e70")
PLUM = HexColor("#50339d")
LAVENDER = HexColor("#eee7ff")
RULE = HexColor("#ded5e8")


def receipt_pdf(order):
    buffer = BytesIO()
    page = canvas.Canvas(buffer, pagesize=A4, pageCompression=1)
    page.setTitle(f"Digital Marketplace - Receipt {order.pk}")
    page.setAuthor("Digital Marketplace")
    width, height = A4
    left = 48
    right = width - left
    body_width = right - left

    def text(value, x, y, size=11, color=INK, bold=False, align_right=False):
        page.setFillColor(color)
        page.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        draw = page.drawRightString if align_right else page.drawString
        draw(x, y, str(value))

    def wrapped(value, x, top, max_width):
        style = ParagraphStyle("receipt", fontName="Helvetica", fontSize=11, leading=16, textColor=INK)
        item = Paragraph(escape(str(value)), style)
        _, block_height = item.wrap(max_width, height)
        item.drawOn(page, x, top - block_height)
        return block_height

    paid_at = timezone.localtime(order.paid_at or order.created_on)
    amount = f"INR {order.amount:,.2f}"
    page.setFillColor(INK)
    page.roundRect(left, height - 195, body_width, 143, 14, stroke=0, fill=1)
    text("DIGITAL MARKETPLACE", left + 24, height - 86, 11, LAVENDER, bold=True)
    text("Payment receipt", left + 24, height - 134, 32, white, bold=True)
    text(f"Order #{order.pk}  /  {paid_at:%d %b %Y}", left + 26, height - 166, 11, LAVENDER)

    y = height - 241
    text("ITEM", left + 14, y, 9, MUTED, bold=True)
    text("AMOUNT", right - 14, y, 9, MUTED, bold=True, align_right=True)
    page.setStrokeColor(RULE)
    page.line(left, y - 12, right, y - 12)
    amount_width = max(105, stringWidth(amount, "Helvetica", 11))
    item_height = wrapped(order.purchased_product_name, left + 14, y - 23, body_width - amount_width - 44)
    text(amount, right - 14, y - 34, align_right=True)

    y -= max(item_height, 20) + 52
    page.setFillColor(LAVENDER)
    page.roundRect(left, y - 58, body_width, 58, 9, stroke=0, fill=1)
    text("Total paid", left + 15, y - 34, 13, PLUM, bold=True)
    text(amount, right - 15, y - 35, 17, PLUM, bold=True, align_right=True)

    y -= 100
    text("PAYMENT REFERENCE", left, y, 9, MUTED, bold=True)
    ref_height = wrapped(order.razor_payment_id or "Unavailable", left, y - 13, body_width)
    text("PAID AT", left, y - ref_height - 39, 9, MUTED, bold=True)
    text(f"{paid_at:%d %b %Y, %H:%M %Z}", left, y - ref_height - 58)

    page.setStrokeColor(RULE)
    page.line(left, 75, right, 75)
    text("Available in My Purchases", left, 56, 9, MUTED)
    page.save()
    buffer.seek(0)
    return buffer
