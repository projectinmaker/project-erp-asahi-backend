from sqlalchemy import Date, Numeric, Column, Integer, String, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from app.database import BaseModel
from app.models.base import BaseMixin


class PenerimaanBarangDetail(BaseModel, BaseMixin):
    __tablename__ = "penerimaan_barang_detail"

    penerimaan_barang_id = Column(UUID(as_uuid=True), ForeignKey("penerimaan_barang.id"), nullable=False)
    # === Update #076 — barang_id OPSIONAL (item bebas dari baris PO bebas,
    # mirror #041 pengiriman_barang_detail): baris jasa/item di luar master
    # barang TIDAK menggerakkan stok (finish_penerimaan skip barang NULL).
    # Nama & satuan tersimpan snapshot di item_nama/item_satuan. ===
    barang_id = Column(UUID(as_uuid=True), ForeignKey("barang.id"), nullable=True, index=True)
    item_nama = Column(String(200), nullable=True)
    item_satuan = Column(String(50), nullable=True)
    harga_perolehan = Column(Numeric(18, 2), nullable=True)
    tanggal_kedaluwarsa = Column(Date, nullable=True)
    qty = Column(Integer, default=0, nullable=False)
    # === Update #076 — satuan_id OPSIONAL untuk baris item bebas ===
    satuan_id = Column(UUID(as_uuid=True), ForeignKey("satuan.id"), nullable=True)

    # === NEW Phase 5 — Source-line trace (Roadmap §19: "Goods Receipt: purchase_order_detail_id") ===
    purchase_order_detail_id = Column(
        UUID(as_uuid=True),
        ForeignKey("purchase_order_detail.id", name="fk_penerimaan_detail_po_detail"),
        nullable=True,
        index=True,
    )

    # Relationships
    penerimaan_barang = relationship("PenerimaanBarang", back_populates="details")
    barang = relationship("Barang")
    satuan = relationship("Satuan")
    # Source-line trace
    purchase_order_detail = relationship("PurchaseOrderDetail", foreign_keys=[purchase_order_detail_id])
