"""Unit coverage for the dependency-free PDF writer and CSV cell hardening."""

from __future__ import annotations

import re

from paysplit.modules.transactions.pdf import render_text_pdf
from paysplit.modules.transactions.service import _csv_cell, statement_totals


def test_pdf_structure_offsets_and_escaping() -> None:
    lines = [f"Line {n} (paren) \\ back" for n in range(120)] + ["Naira ₦ 中"]
    pdf = render_text_pdf("Title", lines)
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert b"\\(paren\\)" in pdf
    pages = int(re.search(rb"/Count (\d+)", pdf).group(1))
    assert pages == 3
    xref_pos = int(re.search(rb"startxref\n(\d+)", pdf).group(1))
    assert pdf[xref_pos:].startswith(b"xref")
    offsets = re.findall(rb"(\d{10}) 00000 n", pdf)
    assert offsets
    for number, offset in enumerate(offsets, start=1):
        assert pdf[int(offset) :].startswith(f"{number} 0 obj".encode())
    for match in re.finditer(rb"/Length (\d+) >>\nstream\n", pdf):
        start = match.end()
        assert pdf[start + int(match.group(1)) :].startswith(b"\nendstream")


def test_csv_cell_neutralises_formula_injection() -> None:
    assert _csv_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _csv_cell("@x") == "'@x"
    assert _csv_cell("Rent") == "Rent"
    assert _csv_cell(None) == ""


def test_statement_totals_count_only_successful_money() -> None:
    rows = [
        {"type": "salary_received", "status": "success", "amount_kobo": 100},
        {"type": "wallet_allocation", "status": "success", "amount_kobo": 30},
        {"type": "beneficiary_transfer", "status": "failed", "amount_kobo": 20},
        {"type": "beneficiary_transfer", "status": "processing", "amount_kobo": 10},
    ]
    totals = statement_totals(rows)
    assert totals["salary_received_kobo"] == 100
    assert totals["wallet_allocations_kobo"] == 30
    assert totals["beneficiary_transfers_kobo"] == 0
    assert totals["pending_kobo"] == 10
    assert totals["transaction_count"] == 4
