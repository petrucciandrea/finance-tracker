"""
CSV for the reports, shaped for a spreadsheet opened by double click in an
Italian locale: `;` between fields, a comma before the decimals, UTF-8 with a
BOM (without it Excel reads the file as Windows-1252 and mangles accents and €).

Text cells come from people and banks (descriptions imported from a statement),
so one starting with `=`, `+`, `-`, `@` or a control character is prefixed with
`'`: the spreadsheet would otherwise evaluate it as a formula (CSV injection).
Numbers are written by this module, never taken from text, so they are left
alone; a negative amount must stay a number.
"""

import csv
import io
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal

from fastapi.responses import Response

Cell = str | Decimal | int | date | bool | None

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def format_cell(value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):  # before int: bool is an int
        return "sì" if value else "no"
    if isinstance(value, Decimal):
        # Columns are Numeric(…, 8): "-80.50000000" trimmed to "-80,50", keeping
        # the cents, and the digits a rate or a quantity really has.
        whole, _, fraction = format(value, "f").partition(".")
        return f"{whole},{fraction.rstrip('0').ljust(2, '0')}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def to_csv(header: Sequence[str], rows: Iterable[Sequence[Cell]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow([format_cell(h) for h in header])
    for row in rows:
        writer.writerow([format_cell(value) for value in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def csv_response(content: bytes, filename: str) -> Response:
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
