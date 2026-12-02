"""Request Order Part — form pre-PO yang diajukan Engineering.

Catatan update (Request Order Part):
Sebelum masuk ke PO, Engineering mengisi form REQUEST ORDER PART.
Isi form: Project Name, Model, Customer (ditarik otomatis dari Sales Order
yang dipilih), Tanggal, lalu tabel part dengan kolom
NO | ID PART | DESCRIPTION | MATERIAL | QTY | QS | SUPPLIER | KETERANGAN
(NO s.d. SUPPLIER sejajar satu baris header; KETERANGAN dibagi dua
sub-kolom: ORDER dan STOK — update ASAHI #003).
Terdapat kolom Note (kiri) dan blok tanda tangan DIBUAT / DIPERIKSA /
DIKETAHUI / DISETUJUI (input nama) di kanan bawah.

Workflow (update ASAHI #003; #085): form diisi → Simpan Draft (DRAFT) /
Terbitkan (tombol "Buat ROP") → status PROSES (MASIH BISA DIEDIT — tiap
simpan edit menaikkan kolom `rev`, tampil "... Rev.N") → SELESAI OTOMATIS
saat semua item sudah dibelanjakan PO aktif (lihat produksi_service.
sync_rop_status_from_po_changes). DIBUAT = legacy pra-#085 (dianggap
SELESAI di tampilan/filter — tanpa migrasi data).

Distribusi salinan cetak: PUTIH = PURCHASING, KUNING = PRODUKSI,
MERAH = ENGINEERING.
"""

import enum
from sqlalchemy import Column, String, Text, Numeric, Integer, ForeignKey, Enum as SQLEnum, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import BaseModel
from app.models.base import BaseMixin


class StatusRequestOrderPart(str, enum.Enum):
    """DRAFT = masih disusun (bisa diedit/dihapus);
    PROSES = diterbitkan Engineering, menunggu item dibelanjakan PO — masih
    bisa diedit (rev naik tiap simpan) — update #085 (menggantikan alur lama
    yang langsung final DIBUAT, update ASAHI #003);
    SELESAI = otomatis saat SEMUA item sudah dibelanjakan PO aktif atau stok
    gudang mencukupi — terkunci (read-only);
    DIBUAT = LEGACY pra-#085 — dokumen final alur lama; TANPA migrasi data,
    dianggap/ditampilkan sebagai SELESAI."""

    DRAFT = "DRAFT"
    PROSES = "PROSES"
    SELESAI = "SELESAI"
    DIBUAT = "DIBUAT"


class RequestOrderPart(BaseModel, BaseMixin):
    __tablename__ = "request_order_part"

    no_rop = Column(String(40), unique=True, nullable=False, index=True)  # "ROP ASI/YYYY/NNN"
    # === Update #085 — jumlah revisi edit pasca-terbit (status PROSES).
    # 0 = belum pernah diedit (tampil tanpa suffix); 1 → "ROP ASI/2026/001
    # Rev.1", 2 → Rev.2, dst. Nomor DASAR tidak pernah berubah. ===
    rev = Column(Integer, nullable=False, default=0, server_default="0")
    tanggal = Column(DateTime(timezone=True), nullable=False)

    # Header form
    project_name = Column(String(200), nullable=False)
    model = Column(String(200), nullable=True)
    # Customer ditarik dari SO yang dipilih (denormalisasi pelanggan_id)
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_order.id"), nullable=False, index=True)
    pelanggan_id = Column(UUID(as_uuid=True), ForeignKey("pelanggan.id"), nullable=False, index=True)

    # Kolom note di sisi kiri bawah form
    catatan = Column(Text, nullable=True)

    # Blok tanda tangan (input NAMA — gaya form kertas)
    dibuat_oleh = Column(String(150), nullable=True)
    diperiksa_oleh = Column(String(150), nullable=True)
    diketahui_oleh = Column(String(150), nullable=True)
    disetujui_oleh = Column(String(150), nullable=True)

    status = Column(SQLEnum(StatusRequestOrderPart), default=StatusRequestOrderPart.DRAFT, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("pengguna.id"), nullable=False)

    # Relationships
    sales_order = relationship("SalesOrder", foreign_keys=[sales_order_id])
    pelanggan = relationship("Pelanggan", foreign_keys=[pelanggan_id])
    creator = relationship("Pengguna", foreign_keys=[created_by])
    items = relationship(
        "RequestOrderPartItem",
        back_populates="request_order_part",
        cascade="all, delete-orphan",
        order_by="RequestOrderPartItem.no",
    )


class RequestOrderPartItem(BaseModel, BaseMixin):
    __tablename__ = "request_order_part_item"

    request_order_part_id = Column(
        UUID(as_uuid=True),
        ForeignKey("request_order_part.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    no = Column(Integer, nullable=False, default=1)

    # ── Kelompok kolom ORDER ──────────────────────────────────────────
    # Update #037 — link opsional ke master barang: baris part bisa dipilih
    # dari master (stok gudang terbaca akurat → dasar hitung kekurangan di
    # modul Pembelian → Detail ROP). NULL = part belum ada di master
    # (diperlakukan stok 0 → seluruh qty dibelanjakan; saat PO dibuat,
    # barang masternya bisa di-auto-create).
    barang_id = Column(UUID(as_uuid=True), ForeignKey("barang.id", ondelete="SET NULL"), nullable=True, index=True)
    id_part = Column(String(100), nullable=True)
    description = Column(String(500), nullable=True)
    material = Column(String(200), nullable=True)
    qty = Column(Numeric(18, 2), default=0, nullable=False)

    # ── Kolom STOK ───────────────────────────────────────────
    # QS bertipe data seperti ID PART (kode, bisa alfanumerik) — update #003.
    qs = Column(String(100), nullable=True)
    supplier_id = Column(UUID(as_uuid=True), ForeignKey("supplier.id"), nullable=True)

    # KETERANGAN — dibagi dua sub-kolom (update ASAHI #003):
    # header grup KETERANGAN dengan sub-kolom ORDER dan STOK.
    keterangan_order = Column(String(500), nullable=True)
    keterangan_stok = Column(String(500), nullable=True)

    # Relationships
    barang = relationship("Barang")
    supplier = relationship("Supplier")
    request_order_part = relationship("RequestOrderPart", back_populates="items")

    # === Update #037 — helper serialize (dipakai nested RopPoLinkResponse
    # di baris PO: menampilkan "dari ROP ASI/..." tanpa join tambahan). ===
    @property
    def rop_no(self) -> "str | None":
        try:
            return self.request_order_part.no_rop if self.request_order_part else None
        except Exception:
            return None
