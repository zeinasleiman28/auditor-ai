"""Build ``tb_xlsx_numeric_codes.xlsx`` so that every rebuild is byte-identical.

Run from the repository root::

    uv run python data/synthetic/build_xlsx.py

The workbook is written by openpyxl from the rows below, then two kinds of
fix-up are applied to the saved bytes. For reproducibility: the ``modified``
property that openpyxl stamps at save time is reset to a fixed instant, and
the zip is rewritten with epoch entry dates, no compression, and fixed
creator-system and file-mode fields, so the bytes do not depend on the clock,
the zlib build or the operating system (``ZipInfo`` otherwise records whether
it ran on Windows or Unix, and openpyxl copies the mode of its temporary
files into some entries). For realism: openpyxl writes
``101.0`` as ``101`` and shortens ``18000.300000000003`` to ``18000.3``, so the
sheet XML is patched to hold what a spreadsheet export really writes: account
codes stored as numbers (``101.0``; an ``0401`` would have lost its zero) and
one amount carrying a binary floating-point artefact (one ulp above 18000.3),
which ingest must round with a note, never silently.
"""

import io
import math
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent
TARGET = HERE / "tb_xlsx_numeric_codes.xlsx"
PINNED = datetime(2026, 10, 17, 12, 0, 0, tzinfo=UTC)
DOS_EPOCH = (1980, 1, 1, 0, 0, 0)
CREATE_SYSTEM = 0
"""Zip "made by" host system: 0 (FAT), what Python writes on Windows."""
FILE_MODE = 0o600 << 16
"""External attributes of every entry: a regular file, owner read/write."""

ARTEFACT = math.nextafter(18000.3, math.inf)
"""One ulp above 18000.3 (18000.300000000003): what an Excel SUM can leave behind."""

ROWS: list[list[object]] = [
    ["Numeric Codes SAL - trial balance 31/12/2025 (fabricated)", None, None, None],
    [None, None, None, None],
    ["Account Code", "Account Name", "Debit", "Credit"],
    [101.0, "Share capital", None, 50000.0],
    [213.0, "Buildings", 40000.0, None],
    [411.0, "Customers", ARTEFACT, None],
    [512.0, "Bank", 11999.7, None],
    [601.0, "Purchases of goods", 30000.0, None],
    [701.0, "Sales of goods", None, 50000.0],
]
FIRST_ACCOUNT_ROW = 4

MODIFIED = re.compile(rb"<dcterms:modified([^>]*)>[^<]*</dcterms:modified>")


def build() -> bytes:
    """The workbook as bytes, identical on every run."""
    if repr(ARTEFACT) == "18000.3":
        raise RuntimeError("the floating-point artefact this fixture relies on is missing")
    workbook = Workbook()
    sheet = workbook.active
    if sheet is None:
        raise RuntimeError("openpyxl created a workbook without a worksheet")
    sheet.title = "TB"
    for row in ROWS:
        sheet.append(row)
    workbook.properties.creator = "synthetic fixture"
    workbook.properties.lastModifiedBy = "synthetic fixture"
    workbook.properties.created = PINNED
    workbook.properties.modified = PINNED
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _rewrite_zip(buffer.getvalue())


def _sheet_patches() -> list[tuple[bytes, bytes]]:
    """What openpyxl wrote for each numeric cell -> what an exporter writes."""
    patches = []
    for offset, row in enumerate(ROWS[FIRST_ACCOUNT_ROW - 1 :]):
        cell = f'<c r="A{FIRST_ACCOUNT_ROW + offset}" t="n">'.encode()
        code = int(row[0])  # type: ignore[call-overload]
        patches.append((cell + f"<v>{code}</v>".encode(), cell + f"<v>{code}.0</v>".encode()))
    patches.append((b"<v>18000.3</v>", f"<v>{ARTEFACT!r}</v>".encode()))
    return patches


def _patched(filename: str, data: bytes) -> bytes:
    if filename == "xl/worksheets/sheet1.xml":
        for old, new in _sheet_patches():
            if data.count(old) != 1:
                raise RuntimeError(f"expected exactly one {old!r} in the sheet XML")
            data = data.replace(old, new)
    if filename == "docProps/core.xml":
        stamp = PINNED.strftime("%Y-%m-%dT%H:%M:%SZ").encode()

        def pin(match: re.Match[bytes]) -> bytes:
            return b"<dcterms:modified" + match.group(1) + b">" + stamp + b"</dcterms:modified>"

        data, count = MODIFIED.subn(pin, data)
        if count != 1:
            raise RuntimeError("expected exactly one dcterms:modified in core.xml")
    return data


def _rewrite_zip(data: bytes) -> bytes:
    """Apply the patches and rewrite the zip with fixed entry dates and no compression."""
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as target:
        for item in source.infolist():
            info = zipfile.ZipInfo(item.filename, date_time=DOS_EPOCH)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = CREATE_SYSTEM
            info.external_attr = FILE_MODE
            target.writestr(info, _patched(item.filename, source.read(item.filename)))
    return out.getvalue()


def main(argv: list[str]) -> None:
    target = Path(argv[1]) if len(argv) > 1 else TARGET
    target.write_bytes(build())
    print(f"wrote {target} ({target.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv)
