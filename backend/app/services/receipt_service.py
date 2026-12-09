"""One-page PDF receipt for a successful transaction (FR-23)."""
from __future__ import annotations

import io
import re

from app.services.statement_service import _local, kobo_ngn
from app.services.transaction_service import LAGOS  # noqa: F401  (re-exported for callers)


def receipt_filename(reference: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", reference).strip("._") or "receipt"
    return f"receipt-{safe[:60]}.pdf"


def build_receipt_pdf(detail: dict, holder: str) -> bytes:
    from datetime import datetime, timezone

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("PaySplit transaction receipt")
    c.setAuthor("PaySplit")
    width, height = A4
    y = height - 28 * mm
    c.setFont("Helvetica-Bold", 18)
    c.drawString(20 * mm, y, "PaySplit")
    c.setFont("Helvetica", 11)
    c.drawString(20 * mm, y - 7 * mm, "Transaction receipt")
    y -= 24 * mm

    when = _local(datetime.fromisoformat(detail["dateIso"]) if isinstance(detail["dateIso"], str) else detail["dateIso"])
    rows = [
        ("Amount", kobo_ngn(detail["amountKobo"])),
        ("Status", detail["status"]),
        ("Type", detail["kind"].replace("_", " ").title()),
        ("Reference", detail["reference"]),
    ]
    if detail.get("providerReference"):
        rows.append(("Provider reference", detail["providerReference"]))
    rows += [("Date", when.strftime("%Y-%m-%d %H:%M") + " (Lagos)"), ("From", detail["source"]), ("To", detail["destination"]),
             ("Account holder", holder)]
    if detail.get("feeKobo"):
        rows.append(("Fee", kobo_ngn(detail["feeKobo"])))
    if detail.get("ruleName"):
        rows.append(("Split rule", detail["ruleName"]))
    for label, value in rows:
        c.setFont("Helvetica", 9)
        c.setFillGray(0.4)
        c.drawString(20 * mm, y, label)
        c.setFillGray(0)
        c.setFont("Helvetica-Bold" if label == "Amount" else "Helvetica", 14 if label == "Amount" else 10)
        c.drawString(65 * mm, y, str(value)[:90])
        y -= 9 * mm
    c.setFont("Helvetica", 7)
    c.setFillGray(0.5)
    c.drawString(20 * mm, 15 * mm, f"Generated {datetime.now(timezone.utc).astimezone(LAGOS).strftime('%Y-%m-%d %H:%M')} (Lagos). "
                                   "This receipt reflects the PaySplit ledger record.")
    c.showPage()
    c.save()
    return buf.getvalue()
