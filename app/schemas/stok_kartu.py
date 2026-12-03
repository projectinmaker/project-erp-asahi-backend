from datetime import date, datetime
from decimal import Decimal
from typing import Optional, List
from uuid import UUID

from app.schemas.base import BaseSchema


# ==========================================
# HELPER: Nested response untuk relasi
# ==========================================

class BarangSimpleResponse(BaseSchema):
    id: UUID
    kode: str
    nama: str


class GudangSimpleResponse(BaseSchema):
    id: UUID
    kode: str
    nama: str


class MetodeValuasiOption(BaseSchema):
    value: str
    label: str


# ==========================================
# STOK KARTU ENTRY (satu baris kartu stok)
# ==========================================

class StokKartuEntryResponse(BaseSchema):
    """Satu baris dalam kartu stok (stok card)."""
    id: UUID
    tanggal: datetime
    tipe: str
    ref_module: Optional[str] = None
    ref_no: Optional[str] = None
    keterangan: Optional[str] = None

    # MASUK
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    masuk_qty: Decimal = Decimal("0")
    masuk_harga: Decimal = Decimal("0")
    masuk_total: Decimal = Decimal("0")

    # KELUAR
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    keluar_qty: Decimal = Decimal("0")
    keluar_harga: Decimal = Decimal("0")
    keluar_total: Decimal = Decimal("0")

    # SALDO
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    saldo_qty: Decimal = Decimal("0")
    saldo_harga: Decimal = Decimal("0")
    saldo_total: Decimal = Decimal("0")
    saldo_tersedia: bool = True

    gudang: Optional[GudangSimpleResponse] = None


# ==========================================
# STOK KARTU SUMMARY (ringkasan nilai stok saat ini)
# ==========================================

class StokKartuLayerInfo(BaseSchema):
    """Info satu layer FIFO/FEFO."""
    id: UUID
    harga_satuan: Decimal
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    qty_sisa: Decimal
    total_nilai: Decimal
    tanggal_masuk: datetime
    tanggal_kedaluwarsa: Optional[date] = None
    ref_no: Optional[str] = None


class StokKartuSummaryResponse(BaseSchema):
    """Ringkasan posisi stok + nilai saat ini."""
    barang_id: UUID
    barang_kode: str
    barang_nama: str
    metode_valuasi: str

    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    stok_qty: Decimal
    harga_pokok: Decimal
    total_nilai: Decimal

    # Detail layer (hanya diisi jika FIFO/FEFO)
    layers: List[StokKartuLayerInfo] = []
