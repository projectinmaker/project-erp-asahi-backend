import enum
from sqlalchemy import JSON, Column, String, Text, Integer, Numeric, ForeignKey, Enum as SQLEnum, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import BaseModel
from app.models.base import BaseMixin
from app.models.transaksi.jurnal import RefModule


class TipeMutasiStok(str, enum.Enum):
    MASUK = "MASUK"
    KELUAR = "KELUAR"
    PENYESUAIAN_TAMBAH = "PENYESUAIAN_TAMBAH"
    PENYESUAIAN_KURANG = "PENYESUAIAN_KURANG"
    PEMINDAHAN_KELUAR = "PEMINDAHAN_KELUAR"
    PEMINDAHAN_MASUK = "PEMINDAHAN_MASUK"


class StokMutasi(BaseModel, BaseMixin):
    __tablename__ = "stok_mutasi"

    # === Update #093 — qty DESIMAL (Numeric(18,3); semula Integer). ===
    warehouse_qty_before = Column(Numeric(18, 3), nullable=True)
    warehouse_qty_after = Column(Numeric(18, 3), nullable=True)
    global_value_after = Column(Numeric(18, 2), nullable=True)
    cost_parts = Column(JSON, nullable=True)
    inventory_account_id = Column(UUID(as_uuid=True), ForeignKey('akun_perkiraan.id'), nullable=True)
    expense_account_id = Column(UUID(as_uuid=True), ForeignKey('akun_perkiraan.id'), nullable=True)
    barang_id = Column(UUID(as_uuid=True), ForeignKey("barang.id"), nullable=False)
    tipe = Column(SQLEnum(TipeMutasiStok), nullable=False)
    qty = Column(Numeric(18, 3), default=0, nullable=False)
    saldo_sebelum = Column(Numeric(18, 3), default=0, nullable=False)
    saldo_sesudah = Column(Numeric(18, 3), default=0, nullable=False)
    ref_module = Column(SQLEnum(RefModule), nullable=True)
    ref_no = Column(String(30), nullable=True, index=True)
    ref_id = Column(UUID(as_uuid=True), nullable=True)
    gudang_id = Column(UUID(as_uuid=True), ForeignKey("gudang.id"), nullable=True)
    keterangan = Column(Text, nullable=True)

    # === NEW Phase 3 — Reversal traceability ===
    # Kalau mutasi ini adalah reversal dari mutasi lain, isi dengan ID mutasi asli.
    # Kalau mutasi ini sudah di-reverse, satu row lain akan punya reversal_of_id = id ini.
    # Unique constraint tidak dipakai karena satu mutasi bisa di-reverse sebagian (kalau
    # memang dirancang begitu). Untuk Phase 3, reversal bersifat full — satu mutasi
    # hanya bisa di-reverse sekali (di-enforce di service layer).
    reversal_of_id = Column(UUID(as_uuid=True), ForeignKey("stok_mutasi.id", name="fk_stok_mutasi_reversal_of"),
                              nullable=True, index=True)

    # ---- GAP #6: Kolom valuasi stok ----
    # Harga satuan yang digunakan dalam transaksi ini
    harga_satuan = Column(Numeric(18, 2), nullable=True)
    # Total nilai = qty * harga_satuan
    total_nilai = Column(Numeric(18, 2), nullable=True)
    # Total nilai stok sebelum transaksi ini
    saldo_nilai_sebelum = Column(Numeric(18, 2), nullable=True)
    # Total nilai stok sesudah transaksi ini
    saldo_nilai_sesudah = Column(Numeric(18, 2), nullable=True)

    # Relationships
    barang = relationship("Barang")
    gudang = relationship("Gudang")
    # Reversal relationship (self-reference)
    reversal_of = relationship("StokMutasi", remote_side="StokMutasi.id", foreign_keys=[reversal_of_id])
