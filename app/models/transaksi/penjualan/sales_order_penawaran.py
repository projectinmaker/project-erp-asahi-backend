from sqlalchemy import Column, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import BaseModel
from app.models.base import BaseMixin


class SalesOrderPenawaran(BaseModel, BaseMixin):
    """=== Update #086 — junction SO ↔ Penawaran (SO dari BEBERAPA penawaran). ===

    Menjawab kebutuhan "2 penawaran digabung jadi 1 Sales Order": satu SO kini
    boleh dicatat berasal dari lebih dari satu penawaran. Setiap baris = satu
    penawaran sumber; SEMUA baris dihitung dalam:

    - counter "dipakai N× SO" tiap penawaran (digunakan_count),
    - sisa penawaran (proporsional atas nilai penawaran — lihat
      Penawaran.dipakai_so_total),
    - dropdown "Pilih Penawaran" form SO (penawaran yang sudah dipakai SO
      aktif tidak ditawarkan lagi — #077),
    - guard hapus penawaran yang sudah terpakai.

    Kolom lama ``sales_order.penawaran_id`` TETAP dipakai sebagai SUMBER
    PRIMER (penawaran pertama yang dipilih) demi kompatibilitas penuh dengan
    response/jurnal/cetakan lama; junction adalah daftar lengkap sumber.
    Baris junction dibuat otomatis oleh create_sales_order untuk semua
    penawaran sumber (dari ``penawaran_ids``) termasuk penawaran primer.
    """

    __tablename__ = "sales_order_penawaran"
    __table_args__ = (
        UniqueConstraint("sales_order_id", "penawaran_id", name="uq_so_penawaran_pair"),
    )

    sales_order_id = Column(
        UUID(as_uuid=True), ForeignKey("sales_order.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    penawaran_id = Column(
        UUID(as_uuid=True), ForeignKey("penawaran.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    # Relationships
    sales_order = relationship("SalesOrder", back_populates="penawaran_links")
    penawaran = relationship("Penawaran", back_populates="so_links")
