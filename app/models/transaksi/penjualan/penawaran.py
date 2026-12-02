from decimal import Decimal

from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import BaseModel
from app.models.base import BaseMixin
from app.models.transaksi.penjualan.sales_order import StatusPenjualan


class Penawaran(BaseModel, BaseMixin):
    """Penawaran (quotation) — dokumen pra-order penjualan.

    Blueprint = SalesOrder (header + detail + TransaksiBiaya), TANPA jurnal
    dan TANPA workflow (tidak pernah diposting).

    Siklus status (Update #032 — revisi + repeat order; #086 — final langsung):
    - DRAFT     : LEGACY — penawaran lama yang dibuat sebelum #086; masih
                  bisa diedit langsung (tanpa dokumen baru).
    - SELESAI   : === Update #086 — penawaran BARU langsung dibuat dengan
                  status ini (FINAL), bukan DRAFT lagi. === Sudah final:
                  tidak bisa diedit langsung — perubahan isi HARUS lewat
                  tombol Revisi (dokumen baru nomor sama + Rev. N) supaya
                  jejak audit utuh. TETAP bisa dipakai membuat SO (minimal
                  1×; repeat order selalu diizinkan — penawaran tidak
                  "hangus"; jumlah pemakaian terlihat di daftar
                  digunakan_count).
    - DIREVISI  : sudah digantikan dokumen revisi lebih baru (nomor sama,
                  revisi_ke lebih tinggi). Terkunci: tidak bisa dipakai buat SO,
                  tidak bisa diedit. Jejak harga lama tetap utuh untuk audit.
    - DIBATALKAN: dibatalkan/dihapus permanen (hard delete modul Histori).

    Revisi (Update #032): penawaran SELESAI direvisi → dibuatkan dokumen BARU
    berstatus SELESAI (final — #086) dengan no_penawaran SAMA + revisi_ke+1
    (tampil "Rev. N" di daftar & cetakan); dokumen asal berubah jadi
    DIREVISI. Revisi dari revisi (Rev 2 SELESAI → Rev 3) berlanjut pada
    rantai yang sama.

    Total (sub_total/total_diskon/total_biaya_tambahan/grand_total) dihitung
    dengan pola yang sama dengan SalesOrder (TANPA PPN sejak Update #042):
    lihat app.services.document_totals.refresh_totals (order_docs).
    === Update #086 — `diskon_global` bersifat NOMINAL Rp (bukan persen;
    mirror SalesOrder.diskon_global). Perubahan isi pasca-final lewat Revisi.
    ===
    """

    __tablename__ = "penawaran"

    # Update #032: unique per (no_penawaran, revisi_ke) — bukan lagi unik
    # sendiri (dokumen revisi memakai nomor sama); ditegakkan lewat index
    # unik komposit (lihat migrasi cp0000000026). Dilebarkan 30 → 60 agar
    # aman untuk singkatan panjang.
    no_penawaran = Column(String(60), nullable=False, index=True)
    tanggal = Column(DateTime(timezone=True), nullable=False)
    berlaku_hingga = Column(Date, nullable=True)
    pelanggan_id = Column(UUID(as_uuid=True), ForeignKey("pelanggan.id"), nullable=False)
    syarat_bayar_id = Column(UUID(as_uuid=True), ForeignKey("syarat_bayar.id"), nullable=True)
    alamat_pengiriman = Column(String(255), nullable=True)
    keterangan = Column(Text, nullable=True)
    # === Update ASAHI #003 — dibawa ke SO saat konversi (SO langsung lengkap) ===
    # No. PO customer (referensi PO dari pelanggan, mis. diterima bersama
    # konfirmasi order) → SalesOrder.customer_po_number.
    customer_po_number = Column(String(50), nullable=True)
    # Singkatan nama perusahaan customer (snapshot; mirror SO.customer_code)
    # → segmen nomor SO hasil konversi: "SO ASI/<singkatan>/YYYY/NNN".
    customer_code = Column(String(20), nullable=True)
    mata_uang = Column(String(10), nullable=False, default="IDR")
    # === Update #086 — diskon_global NOMINAL Rp (semula persen). Nilai
    #     dikonversi otomatis oleh migrasi cp0000000044 (total dokumen lama
    #     tidak berubah). Perhitungan: document_totals.refresh_totals. ===
    diskon_global = Column(Numeric(18, 2), default=0, nullable=False)
    # === Update #066 — PPN & PPh23 OPSIONAL pada Penawaran (mirror Purchase
    #     Order): flag dipilih saat input (checkbox di form); total dihitung
    #     otomatis document_totals.refresh_totals — grand_total = DPP + PPN
    #     + biaya − PPh23. Kolom pajak sempat dihapus di #042 (pajak hanya
    #     di invoice); kini kembali opsional per dokumen sesuai request user.
    #     Default ppn_applicable=True membuat penawaran BARU ber-PPN 11%
    #     bila frontend tidak mengirim flag (frontend update ini selalu
    #     mengirim flag sesuai checkbox). ===
    ppn = Column(Numeric(5, 2), default=11, nullable=False, server_default="11")
    ppn_applicable = Column(Boolean, nullable=False, default=True, server_default="true")
    pph23 = Column(Numeric(5, 2), default=2, nullable=False, server_default="2")
    pph23_applicable = Column(Boolean, nullable=False, default=False, server_default="false")
    total_ppn = Column(Numeric(18, 2), default=0, nullable=False, server_default="0")
    total_pph23 = Column(Numeric(18, 2), default=0, nullable=False, server_default="0")
    # === Update #042 — PPN dihapus dari Penawaran (mirror SalesOrder): pajak
    #     hanya dihitung/diterapkan di INVOICE. Kolom `ppn` & `total_ppn`
    #     di-drop; grand total = subtotal − diskon + biaya (tanpa PPN). ===
    sub_total = Column(Numeric(18, 2), default=0, nullable=False)
    total_diskon = Column(Numeric(18, 2), default=0, nullable=False)
    total_biaya_tambahan = Column(Numeric(18, 2), default=0, nullable=False)
    grand_total = Column(Numeric(18, 2), default=0, nullable=False)
    # === Update #086 — penawaran BARU langsung FINAL (SELESAI): sudah
    #     selesai disusun saat dibuat, bisa langsung direvisi / dibuatkan SO.
    #     DRAFT hanya dimiliki dokumen lama (pra-#086) — tetap bisa diedit
    #     langsung (kompatibilitas penuh, tanpa migrasi data status). ===
    status = Column(String(20), nullable=False, default="SELESAI")
    # === Update #032 — penanda revisi dokumen: 1 = dokumen asal; 2 = revisi
    # pertama; dst. Nomor penawaran TIDAK berubah antar revisi.
    # === Update #087 — LABEL TAMPILAN "Rev. N" = revisi_ke − 1 (revisi
    # pertama tampil "Rev. 1"; dokumen asal tanpa label). ===
    revisi_ke = Column(Integer, nullable=False, default=1, server_default="1")
    created_by = Column(UUID(as_uuid=True), ForeignKey("pengguna.id"), nullable=True)

    # Relationships (mirror SalesOrder)
    pelanggan = relationship("Pelanggan")
    syarat_bayar = relationship("SyaratBayar")
    creator = relationship("Pengguna", foreign_keys=[created_by])
    details = relationship(
        "PenawaranDetail", back_populates="penawaran", cascade="all, delete-orphan"
    )
    biaya_tambahan = relationship(
        "TransaksiBiaya", back_populates="penawaran", cascade="all, delete-orphan"
    )
    # Update #032 — SO-SO yang dibuat dari penawaran ini (repeat order:
    # satu penawaran boleh dipakai beberapa SO; link dipakai untuk counter
    # "dipakai N× SO" dan menjaga hard-delete penawaran yang sudah terpakai).
    # === Update #086 — LEGACY primer: hanya SO yang menaut kolom
    # sales_order.penawaran_id (= penawaran PRIMER form multi-select).
    # Daftar LENGKAP semua SO pemakai (termasuk pemakaian sebagai sumber
    # non-primer dari merge penawaran) ada di so_links (junction). ===
    sales_orders = relationship("SalesOrder", back_populates="penawaran")
    # === Update #086 — junction SO ↔ Penawaran (2 penawaran → 1 SO):
    # SEMUA SO yang memakai penawaran ini sebagai sumber (primer/non-primer).
    so_links = relationship(
        "SalesOrderPenawaran", back_populates="penawaran",
        cascade="all, delete-orphan",
    )

    # === Update #032 — ringkasan untuk response/daftar ===
    # === Update #086 — counter & pemakaian kini junction-aware (so_links):
    # memperhitungkan SO yang memakai penawaran ini sebagai sumber PRIMER
    # (sales_orders) MAUPUN sumber tambahan hasil merge penawaran. ===
    @property
    def _so_pemakai_aktif(self) -> list:
        """SO AKTIF (non-DIBATALKAN) yang memakai penawaran ini via junction
        (sumber primer maupun tambahan) — list objek SO unik."""
        seen: dict = {}
        for link in self.so_links or []:
            so = getattr(link, "sales_order", None)
            if so is None:
                continue
            if getattr(so.status, "value", so.status) == StatusPenjualan.DIBATALKAN:
                continue
            seen[so.id] = so
        # Legacy safety: SO primer via FK yang (karena data lama) belum punya
        # baris junction — tetap dihitung supaya counter tidak turun pasca-#086.
        for so in self.sales_orders or []:
            if getattr(so.status, "value", so.status) == StatusPenjualan.DIBATALKAN:
                continue
            seen.setdefault(so.id, so)
        return list(seen.values())

    @property
    def digunakan_count(self) -> int:
        """Berapa kali penawaran ini dipakai membuat SO (repeat order)."""
        return len(self._so_pemakai_aktif)

    # === Update #039 — SISA PENAWARAN (alur DP bertahap: satu penawaran,
    # banyak SO per tahap pembayaran; acuan tagihan tetap invoice). ===
    # Sisa dihitung ON-THE-FLY dari link SO (tanpa kolom baru yang bisa basi):
    #   sisa = grand_total penawaran − Σ grand_total SO AKTIF turunannya.
    # SO DIBATALKAN tidak dihitung → nilainya otomatis kembali ke sisa begitu
    # SO dibatalkan. Sisa bisa NEGATIF bila SO-SO turunan melebihi nilai
    # penawaran (repeat order nambah scope) — UI menampilkan warning, bukan
    # blok (keputusan user #039). ===
    @property
    def dipakai_so_total(self) -> Decimal:
        """Σ grand_total SO AKTIF (non-DIBATALKAN) yang memakai penawaran ini.

        === Update #086 — prorasi untuk SO multi-penawaran: bila satu SO
        dibuat dari BEBERAPA penawaran (merge), pemakaian tiap penawaran
        dihitung PROPORSIONAL atas nilai (grand_total) penawarannya —
        Σ share seluruh penawaran sumber = grand_total SO. SO sumber tunggal
        (mayoritas) memakai nilai penuhnya (perilaku lama #039). ===
        """
        total = Decimal("0")
        for so in self._so_pemakai_aktif:
            share = self._so_share_nilai(so)
            total += share if share is not None else (so.grand_total or Decimal("0"))
        return total

    def _so_share_nilai(self, so):
        """Porsi nilai SO untuk penawaran ini (None = nilai penuh — SO sumber
        tunggal / bobot tidak terdefinisi). Prorasi = grand_total SO ×
        (grand_total penawaran ini / Σ grand_total seluruh penawaran sumber)."""
        sumber = list(getattr(so, "penawaran_links", None) or [])
        if len(sumber) <= 1:
            return None
        bobot_total = Decimal("0")
        bobot_saya = Decimal("0")
        for link in sumber:
            p = getattr(link, "penawaran", None)
            nilai = (p.grand_total or Decimal("0")) if p is not None else Decimal("0")
            bobot_total += nilai
            if p is not None and p.id == self.id:
                bobot_saya = nilai
        if bobot_total <= 0:
            return None
        return (so.grand_total or Decimal("0")) * bobot_saya / bobot_total

    @property
    def sisa_penawaran(self) -> Decimal:
        """Grand Total − dipakai_so_total (bisa negatif bila SO melebihi)."""
        return (self.grand_total or Decimal("0")) - self.dipakai_so_total

    @property
    def so_list(self) -> list:
        """SO pemakai AKTIF (non-DIBATALKAN) urut tanggal — kartu sisa di UI.
        Update #086: junction-aware (termasuk pemakaian non-primer)."""
        aktif = self._so_pemakai_aktif
        return sorted(aktif, key=lambda so: (so.tanggal, so.created_at or so.tanggal))
