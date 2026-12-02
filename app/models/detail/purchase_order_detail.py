from sqlalchemy import Column, Numeric, Integer, String, Boolean, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import BaseModel
from app.models.base import BaseMixin


class PurchaseOrderDetail(BaseModel, BaseMixin):
    __tablename__ = "purchase_order_detail"

    purchase_order_id = Column(UUID(as_uuid=True), ForeignKey("purchase_order.id"), nullable=False)
    # === Update #076 — barang_id OPSIONAL (item bebas, mirror #032 SO):
    # baris PO boleh berupa teks bebas (jasa/item di luar master barang).
    # Bila NULL, nama & satuan item tersimpan snapshot di item_nama/
    # item_satuan (dokumen cetak tidak berubah walau master berubah). ===
    barang_id = Column(UUID(as_uuid=True), ForeignKey("barang.id"), nullable=True, index=True)
    item_nama = Column(String(200), nullable=True)
    item_satuan = Column(String(50), nullable=True)
    harga = Column(Numeric(18, 2), default=0, nullable=False)
    qty = Column(Integer, default=0, nullable=False)
    # === Update #086 — diskon baris NOMINAL Rp (semula persen; dilebarkan
    #     5,2 → 18,2 + backfill oleh migrasi cp0000000044). Subtotal baris
    #     = harga × qty − diskon. ===
    diskon = Column(Numeric(18, 2), default=0, nullable=True)
    sub_total = Column(Numeric(18, 2), default=0, nullable=False)

    # === NEW Phase B — Catatan Purchase Order §12: UOM on detail ===
    satuan_id = Column(UUID(as_uuid=True), ForeignKey("satuan.id", name="fk_po_detail_satuan"), nullable=True, index=True)

    # === Update ASAHI #002 — tracking item PO ke SO + kategori belanja ===
    # Satu PO bisa memuat item dari beberapa SO sekaligus (mis. baris 1-3 SO A,
    # baris 4-6 SO B) — relasi per BARIS, bukan per dokumen. Opsional:
    # barang umum/consumable tidak terikat SO.
    # jenis_pembelian = dasar belanja (CONSUMABLE/PROJECT/ASSET/ATK) —
    # menentukan tujuan posting COA saat invoice/penerimaan di-posting.
    sales_order_id = Column(UUID(as_uuid=True), ForeignKey("sales_order.id", name="fk_po_detail_sales_order", ondelete="SET NULL"), nullable=True, index=True)
    jenis_pembelian = Column(String(20), nullable=True)

    # === Update #037 — jejak baris PO berasal dari baris ROP mana ===
    # Satu PO bisa memuat item dari beberapa ROP (relasi per baris, pola
    # sales_order_id). Dipakai modul Pembelian → Detail ROP untuk status
    # "sudah dibelanjakan" (derived: SUM qty PO aktif ≠ DIBATALKAN) → PO
    # dibatalkan/dihapus otomatis mengembalikan item ke "belum dibelanjakan".
    rop_item_id = Column(UUID(as_uuid=True), ForeignKey("request_order_part_item.id", name="fk_po_detail_rop_item", ondelete="SET NULL"), nullable=True, index=True)

    # === Update #076 — PPh23 PER ITEM (Opsi 1):
    # pph23_applicable=True → baris kena PPh23 dengan tarif barisnya sendiri
    # (pph23). Baris TANPA flag mengikuti tarif level dokumen (bila aktif).
    # total_pph23 dokumen = Σ PPh23 per baris (document_totals.refresh_totals). ===
    pph23_applicable = Column(Boolean, nullable=False, default=False, server_default="false")
    pph23 = Column(Numeric(5, 2), default=2, nullable=False, server_default="2")

    # Relationships
    purchase_order = relationship("PurchaseOrder", back_populates="details")
    barang = relationship("Barang")
    satuan = relationship("Satuan", foreign_keys=[satuan_id])
    sales_order = relationship("SalesOrder", foreign_keys=[sales_order_id])
    rop_item = relationship("RequestOrderPartItem", foreign_keys=[rop_item_id])
