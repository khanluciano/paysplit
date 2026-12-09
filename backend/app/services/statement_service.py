"""Salary-account statements (CSV / PDF) derived from the double-entry ledger, so totals always reconcile (FR-23)."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from xml.sax.saxutils import escape as xml_escape

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.ledger import JournalEntry, LedgerLine, LineEntryType
from app.models.user import User
from app.services.split_service import salary_account
from app.services.transaction_service import LAGOS, day_start_utc

MAX_STATEMENT_ROWS = 5_000
MAX_SPAN_DAYS = 366


class StatementTooLarge(Exception):
    pass


class StatementMismatch(Exception):
    """Our own integrity check failed: opening + in - out != the ledger's balance. Should never happen."""


@dataclass
class StatementLine:
    when: datetime
    reference: str
    description: str
    money_in: int = 0
    money_out: int = 0
    balance: int = 0


@dataclass
class Statement:
    holder: str
    account_number: str
    date_from: date
    date_to: date
    opening: int
    total_in: int
    total_out: int
    closing: int
    lines: list[StatementLine] = field(default_factory=list)


# ---------------------------------------------------------------- money formatting (integers only, never floats)
def kobo_plain(kobo: int) -> str:
    sign = "-" if kobo < 0 else ""
    return f"{sign}{abs(kobo) // 100}.{abs(kobo) % 100:02d}"


def kobo_ngn(kobo: int) -> str:
    """PDF/receipt format. Standard PDF fonts cannot draw the naira sign, so it is written as 'NGN'."""
    sign = "-" if kobo < 0 else ""
    return f"{sign}NGN {abs(kobo) // 100:,}.{abs(kobo) % 100:02d}"


def _local(dt: datetime) -> datetime:
    dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return dt.astimezone(LAGOS)


# ---------------------------------------------------------------- building
def _signed_sum(db: Session, account_id, *, before: datetime | None = None, since: datetime | None = None) -> int:
    credit = func.coalesce(func.sum(LedgerLine.amount_kobo).filter(LedgerLine.entry_type == LineEntryType.CREDIT), 0)
    debit = func.coalesce(func.sum(LedgerLine.amount_kobo).filter(LedgerLine.entry_type == LineEntryType.DEBIT), 0)
    stmt = select(credit - debit).where(LedgerLine.account_id == account_id)
    if before is not None:
        stmt = stmt.where(LedgerLine.created_at < before)
    if since is not None:
        stmt = stmt.where(LedgerLine.created_at >= since)
    return int(db.scalar(stmt) or 0)


def build_statement(db: Session, user: User, date_from: date, date_to: date) -> Statement:
    account = salary_account(db, user.id)
    if account is None:
        raise StatementMismatch("no salary account")
    start, end = day_start_utc(date_from), day_start_utc(date_to + timedelta(days=1))

    opening = _signed_sum(db, account.id, before=start)
    rows = db.execute(
        select(LedgerLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == LedgerLine.journal_entry_id)
        .where(LedgerLine.account_id == account.id, LedgerLine.created_at >= start, LedgerLine.created_at < end)
        .order_by(LedgerLine.created_at.asc(), LedgerLine.id.asc())
        .limit(MAX_STATEMENT_ROWS + 1)
    ).all()
    if len(rows) > MAX_STATEMENT_ROWS:
        raise StatementTooLarge()

    lines: list[StatementLine] = []
    running = opening
    total_in = total_out = 0
    for line, entry in rows:
        credit = line.entry_type == LineEntryType.CREDIT
        running += line.amount_kobo if credit else -line.amount_kobo
        total_in += line.amount_kobo if credit else 0
        total_out += 0 if credit else line.amount_kobo
        lines.append(StatementLine(line.created_at, entry.reference, entry.description,
                                   line.amount_kobo if credit else 0, 0 if credit else line.amount_kobo, running))

    closing = opening + total_in - total_out
    # Integrity check: an independent ledger query must agree with what we are about to print.
    if closing != _signed_sum(db, account.id, before=end):
        raise StatementMismatch("statement does not reconcile with the ledger")
    return Statement(user.full_name, account.account_number, date_from, date_to, opening, total_in, total_out, closing, lines)


# ---------------------------------------------------------------- CSV
def _safe_text(value: str) -> str:
    """Spreadsheet formula injection: a cell starting with = + - @ (or tab/CR) would be executed by Excel/Sheets."""
    return "'" + value if value and value[0] in "=+-@\t\r" else value


def statement_csv(st: Statement) -> bytes:
    out = io.StringIO(newline="")
    w = csv.writer(out)
    w.writerow(["Date (Lagos)", "Reference", "Description", "Money in (NGN)", "Money out (NGN)", "Balance (NGN)"])
    w.writerow([st.date_from.isoformat(), "", "Opening balance", "", "", kobo_plain(st.opening)])
    for l in st.lines:
        w.writerow([_local(l.when).strftime("%Y-%m-%d %H:%M"), _safe_text(l.reference), _safe_text(l.description),
                    kobo_plain(l.money_in) if l.money_in else "", kobo_plain(l.money_out) if l.money_out else "", kobo_plain(l.balance)])
    w.writerow([st.date_to.isoformat(), "", "Closing balance", "", "", kobo_plain(st.closing)])
    w.writerow(["", "", "Totals", kobo_plain(st.total_in), kobo_plain(st.total_out), ""])
    return ("﻿" + out.getvalue()).encode("utf-8")  # BOM so Excel reads UTF-8 names correctly


# ---------------------------------------------------------------- PDF
def statement_pdf(st: Statement) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                            title="PaySplit salary account statement", author="PaySplit")
    p = lambda text, style="BodyText": Paragraph(xml_escape(text), styles[style])  # user text is escaped: no markup injection
    reconciles = st.opening + st.total_in - st.total_out == st.closing
    story = [
        p("PaySplit — Salary account statement", "Title"),
        p(f"{st.holder}  |  Account {st.account_number}"),
        p(f"Period: {st.date_from.isoformat()} to {st.date_to.isoformat()} (Africa/Lagos)"),
        Spacer(1, 6 * mm),
    ]
    summary = Table(
        [["Opening balance", kobo_ngn(st.opening)], ["Total money in", kobo_ngn(st.total_in)],
         ["Total money out", kobo_ngn(st.total_out)], ["Closing balance", kobo_ngn(st.closing)]],
        colWidths=[60 * mm, 50 * mm], hAlign="LEFT",
    )
    summary.setStyle(TableStyle([("FONTNAME", (0, 3), (-1, 3), "Helvetica-Bold"), ("LINEABOVE", (0, 3), (-1, 3), 0.6, colors.black),
                                 ("ALIGN", (1, 0), (1, -1), "RIGHT")]))
    story += [summary, Spacer(1, 2 * mm),
              p(f"Opening + in - out = closing: {'reconciled' if reconciles else 'MISMATCH'}"), Spacer(1, 5 * mm)]

    data = [["Date", "Reference", "Description", "In", "Out", "Balance"]]
    for l in st.lines:
        data.append([_local(l.when).strftime("%Y-%m-%d %H:%M"), Paragraph(xml_escape(l.reference[:40]), styles["BodyText"]),
                     Paragraph(xml_escape(l.description[:80]), styles["BodyText"]),
                     kobo_ngn(l.money_in) if l.money_in else "", kobo_ngn(l.money_out) if l.money_out else "", kobo_ngn(l.balance)])
    if len(data) == 1:
        data.append(["", "", "No activity in this period", "", "", ""])
    table = Table(data, repeatRows=1, colWidths=[27 * mm, 38 * mm, 42 * mm, 24 * mm, 24 * mm, 27 * mm])
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF5FF")), ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                               ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D0D7DE")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (3, 1), (-1, -1), "RIGHT")]))
    story.append(table)

    def footer(canvas, document):
        canvas.setFont("Helvetica", 7)
        canvas.drawString(14 * mm, 9 * mm, f"Generated {datetime.now(LAGOS).strftime('%Y-%m-%d %H:%M')} (Lagos)")
        canvas.drawRightString(A4[0] - 14 * mm, 9 * mm, f"Page {document.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
