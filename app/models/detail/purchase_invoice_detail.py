from sqlalchemy import Column, Numeric, Integer, String, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import BaseModel
from app.models.base import BaseMixin


class PurchaseInvoiceDetail(BaseModel, BaseMixin):
    __tablename__ = "purchase_invoice_detail"

    purchase_invoice_id = Column(UUID(as_uuid=True), ForeignKey("purchase_invoice.id"), nullable=False)
    # === Update #076 — barang_id OPSIONAL (item bebas dari baris PO bebas,
    # mirror sales_invoice_detail #032): baris jasa/item di luar master barang.
    # Nama & satuan tersimpan snapshot di item_nama/item_satuan. ===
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

    # === NEW Phase 5 — Source-line trace (Roadmap §20: "Purchase Invoice: purchase_order_detail_id, penerimaan_barang_detail_id") ===
    purchase_order_detail_id = Column(
        UUID(as_uuid=True),
        ForeignKey("purchase_order_detail.id", name="fk_pinvoice_detail_po_detail"),
        nullable=True,
        index=True,
    )
    penerimaan_barang_detail_id = Column(
        UUID(as_uuid=True),
        ForeignKey("penerimaan_barang_detail.id", name="fk_pinvoice_detail_penerimaan_detail"),
        nullable=True,
        index=True,
    )

    # === NEW Phase D — Catatan Purchase Invoice §3: UOM on detail ===
    satuan_id = Column(UUID(as_uuid=True), ForeignKey("satuan.id", name="fk_pinvoice_detail_satuan"), nullable=True, index=True)

    # Relationships
    purchase_invoice = relationship("PurchaseInvoice", back_populates="details")
    barang = relationship("Barang")
    satuan = relationship("Satuan", foreign_keys=[satuan_id])  # Phase D
    # Source-line trace
    purchase_order_detail = relationship("PurchaseOrderDetail", foreign_keys=[purchase_order_detail_id])
    penerimaan_barang_detail = relationship("PenerimaanBarangDetail", foreign_keys=[penerimaan_barang_detail_id])

    # Three-way match bridge (Roadmap §20) — one invoice detail can match many receipt details
    match_entries = relationship("PurchaseInvoiceReceiptMatch", back_populates="purchase_invoice_detail", cascade="all, delete-orphan")

    # Update #5 — nama satuan baris (kolom Satuan di cetakan FE): pakai satuan
    # baris invoice (Phase D) bila ada, fallback ke satuan dasar barang.
    # Update #076 — baris item bebas (barang NULL): pakai snapshot item_satuan.
    @property
    def satuan_nama(self) -> str | None:
        if self.satuan is not None:
            return self.satuan.nama
        barang = self.barang
        if barang is not None and barang.satuan is not None:
            return barang.satuan.nama
        return self.item_satuan
