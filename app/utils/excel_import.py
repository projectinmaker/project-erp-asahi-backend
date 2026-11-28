"""Helper parsing file Excel import — dipakai endpoint parse-import
(Update #076: ROP item import & PO detail import).

Extract dari pola endpoint master.py (Update #5) supaya bisa dipakai lintas
router (produksi & pembelian) tanpa import antar modul endpoint.
"""

from decimal import Decimal, InvalidOperation
from io import BytesIO

from fastapi import HTTPException


def norm_header(value) -> str:
    """Normalisasi nama kolom header: trim, buang tanda wajib '*', lowercase."""
    return str(value or "").strip().strip("*").strip().lower()


def cell_str(value):
    """Nilai sel sebagai string trim; None/kosong → None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_decimal_text(text: str) -> Decimal:
    """Parse teks angka toleran (Rp, pemisah ribuan '.',/',' , desimal ',')."""
    cleaned = text.replace("Rp", "").replace(" ", "").strip()
    if "." in cleaned and "," in cleaned:
        # 1.234.567,89 → 1234567.89 ('.' ribuan, ',' desimal)
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        head, _, tail = cleaned.rpartition(",")
        # 1.234,89 → 1.234.89 (desimal); 1,234 → 1234 (ribuan US)
        cleaned = f"{head}.{tail}" if len(tail) in (1, 2) else cleaned.replace(",", "")
    return Decimal(cleaned)


def cell_decimal(value, default=None):
    """Sel → Decimal; None/kosong → default; format salah → ValueError (error baris)."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("nilai harus angka")
    if isinstance(value, int | float | Decimal):
        return Decimal(str(value))
    text = str(value).strip()
    if not text:
        return default
    try:
        return parse_decimal_text(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"'{value}' bukan angka yang valid") from exc


def cell_int(value, default=0):
    """Sel → bilangan bulat; None/kosong → default; pecahan/format salah → ValueError."""
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("nilai harus bilangan bulat")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not float(value).is_integer():
            raise ValueError("nilai harus bilangan bulat")
        return int(value)
    text = str(value).strip()
    if not text:
        return default
    number = cell_decimal(text)
    if number != number.to_integral_value():
        raise ValueError("nilai harus bilangan bulat")
    return int(number)


def load_import_sheet(content: bytes):
    """Baca file xlsx upload → (header_map, data_rows).

    - Sheet PERTAMA; baris pertama = header (dicocokkan berdasar NAMA kolom,
      bukan posisi — toleran terhadap urutan; nama dinormalisasi).
    - File bukan xlsx / rusak → HTTPException 400.
    """
    from openpyxl import load_workbook
    try:
        wb = load_workbook(BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="File harus berupa Excel .xlsx yang valid") from exc
    try:
        if not wb.worksheets:
            raise HTTPException(status_code=400, detail="File Excel tidak memiliki sheet data")
        ws = wb.worksheets[0]
        rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    if not rows:
        return {}, []
    header_map: dict[str, int] = {}
    for idx, name in enumerate(rows[0]):
        key = norm_header(name)
        if key and key not in header_map:
            header_map[key] = idx
    return header_map, rows[1:]


def get_col(raw: tuple, header_map: dict, key: str):
    """Ambil nilai sel berdasar nama kolom normalisasi; None bila kolom tak ada."""
    idx = header_map.get(key)
    if idx is None or idx >= len(raw):
        return None
    return raw[idx]
