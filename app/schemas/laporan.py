from uuid import UUID
"""
Schemas untuk Laporan/Reporting.
"""

from datetime import date
from decimal import Decimal
from typing import List, Optional

from app.schemas.base import BaseSchema


class Periode(BaseSchema):
    dari: Optional[str] = None
    sampai: Optional[str] = None


class AkunItem(BaseSchema):
    kode_akun: str
    nama_akun: str
    total: Decimal = Decimal("0")


# --- Neraca Saldo (Trial Balance) ---
class NeracaSaldoItem(BaseSchema):
    kode_akun: str
    nama_akun: str
    saldo_normal: str  # DEBIT / KREDIT
    total_debit: Decimal = Decimal("0")
    total_kredit: Decimal = Decimal("0")
    saldo: Decimal = Decimal("0")  # period movement, normal-side sign
    saldo_awal: Decimal = Decimal("0")
    saldo_akhir: Decimal = Decimal("0")
    saldo_debit: Decimal = Decimal("0")
    saldo_kredit: Decimal = Decimal("0")


class NeracaSaldoResponse(BaseSchema):
    total_saldo_debit: Decimal = Decimal("0")
    total_saldo_kredit: Decimal = Decimal("0")
    periode: Periode
    akun: List[NeracaSaldoItem] = []
    total_debit: Decimal = Decimal("0")
    total_kredit: Decimal = Decimal("0")
    selisih: Decimal = Decimal("0")  # harus 0 jika balance


# --- Perubahan Modal (Statement of Changes in Equity) ---
class PerubahanModalItem(BaseSchema):
    kode_akun: str
    nama_akun: str
    saldo_awal: Decimal = Decimal("0")
    mutasi_debit: Decimal = Decimal("0")
    mutasi_kredit: Decimal = Decimal("0")
    perubahan: Decimal = Decimal("0")  # net: kredit - debit (KREDIT normal)
    saldo_akhir: Decimal = Decimal("0")


class PerubahanModalResponse(BaseSchema):
    mutasi_modal_non_penutupan: Decimal = Decimal("0")
    transfer_penutupan: Decimal = Decimal("0")
    laba_belum_ditutup_awal: Decimal = Decimal("0")
    laba_belum_ditutup_akhir: Decimal = Decimal("0")
    selisih_rekonsiliasi: Decimal = Decimal("0")
    periode: Periode
    akun_modal: List[PerubahanModalItem] = []
    laba_rugi_berjalan: Decimal = Decimal("0")
    total_modal_awal: Decimal = Decimal("0")
    total_modal_akhir: Decimal = Decimal("0")


# --- Laba Rugi ---
class LabaRugiResponse(BaseSchema):
    periode: Periode
    pendapatan: List[AkunItem] = []
    # M-02: PENDAPATAN dengan report_group OTHER_INCOME (421xxx) — pendapatan lain-lain.
    pendapatan_lain: list[AkunItem] = []
    hpp: List[AkunItem] = []
    beban: List[AkunItem] = []
    total_pendapatan: Decimal = Decimal("0")
    total_pendapatan_lain: Decimal = Decimal("0")
    total_hpp: Decimal = Decimal("0")
    total_beban: Decimal = Decimal("0")
    laba_kotor: Decimal = Decimal("0")
    # M-02: laba_usaha = laba_kotor − total_beban (beban memuat overhead pabrik 52xxxx).
    laba_usaha: Decimal = Decimal("0")
    laba_bersih: Decimal = Decimal("0")


# --- Neraca ---
class NeracaItem(AkunItem):
    """=== Update #079 — item neraca ber-rentang (dari–sampai). ===

    `total` = posisi akhir (legacy, kompatibel dengan mode posisi tunggal);
    `total_awal` = posisi sebelum tanggal dari; `total_akhir` = posisi
    s.d. tanggal sampai. Mode lama (tanggal tunggal) hanya mengisi `total`
    (awal/akhir default 0)."""
    total_awal: Decimal = Decimal("0")
    total_akhir: Decimal = Decimal("0")


class NeracaResponse(BaseSchema):
    selisih: Decimal = Decimal("0")
    tanggal: str
    # === Update #079 — mode rentang dari–sampai: posisi awal vs akhir. ===
    periode: Optional[Periode] = None
    aset: List[NeracaItem] = []
    kewajiban: List[NeracaItem] = []
    ekuitas: List[NeracaItem] = []
    total_aset: Decimal = Decimal("0")
    total_kewajiban: Decimal = Decimal("0")
    total_ekuitas: Decimal = Decimal("0")
    total_aset_awal: Decimal = Decimal("0")
    total_kewajiban_awal: Decimal = Decimal("0")
    total_ekuitas_awal: Decimal = Decimal("0")
    selisih_awal: Decimal = Decimal("0")


# --- Arus Kas ---
class ArusKasCounterAccount(BaseSchema):
    """Akun lawan pada jurnal mixed (MIXED_UNALLOCATED).

    Hanya diisi ketika alokasi per akun tidak bisa dilakukan secara tepat
    (debit/kredit lawan campuran atau jumlah tidak match). Frontend
    menampilkan ini sebagai detail, bukan sebagai baris nilai utama.
    """
    account_id: Optional[UUID] = None
    account_code: Optional[str] = None
    account_name: Optional[str] = None
    jumlah: Decimal = Decimal("0")


class ArusKasItem(BaseSchema):
    """Satu baris arus kas dengan identitas COA lengkap (revisi arus kas).

    Field legacy (tetap dikirim untuk backward compatibility):
    - journal_id, no_jurnal, nama, jumlah

    Field baru (additive — frontend lama tidak rusak):
    - category: OPERASIONAL/INVESTASI/PEMBIAYAAN/BELUM_DIKLASIFIKASIKAN
    - direction: INFLOW/OUTFLOW
    - account_id/code/name: identitas akun lawan kas (None untuk mixed)
    - cash_account_id/code/name: akun kas/bank yang terdampak
    - transaction_description: keterangan bebas header jurnal
    - line_description: keterangan line akun lawan (jika EXACT)
    - source_module/source_id/source_no: identitas dokumen sumber
    - tanggal: tanggal jurnal (YYYY-MM-DD)
    - reversal_of_id/reversal_of_no_jurnal: trace jurnal sumber pembalik
    - allocation_status: EXACT / MIXED_UNALLOCATED
    - counter_accounts: detail akun lawan untuk jurnal mixed
    """
    journal_id: Optional[UUID] = None
    no_jurnal: Optional[str] = None
    nama: str
    jumlah: Decimal = Decimal("0")

    # === Revisi: identitas COA & narasi (additive) ===
    category: Optional[str] = None
    direction: Optional[str] = None
    account_id: Optional[UUID] = None
    account_code: Optional[str] = None
    account_name: Optional[str] = None
    cash_account_id: Optional[UUID] = None
    cash_account_code: Optional[str] = None
    cash_account_name: Optional[str] = None
    transaction_description: Optional[str] = None
    line_description: Optional[str] = None
    source_module: Optional[str] = None
    source_id: Optional[str] = None
    source_no: Optional[str] = None
    tanggal: Optional[str] = None
    reversal_of_id: Optional[UUID] = None
    reversal_of_no_jurnal: Optional[str] = None
    allocation_status: Optional[str] = None
    counter_accounts: List[ArusKasCounterAccount] = []


class ArusKasAccountGroup(BaseSchema):
    """Ringkasan arus kas per akun lawan (grouping).

    account_id None = kumpulan item mixed/tanpa alokasi akun.
    """
    account_id: Optional[UUID] = None
    account_code: Optional[str] = None
    account_name: Optional[str] = None
    inflow: Decimal = Decimal("0")
    outflow: Decimal = Decimal("0")
    net: Decimal = Decimal("0")
    transaction_count: int = 0


class ArusKasBagian(BaseSchema):
    items: List[ArusKasItem] = []
    total: Decimal = Decimal("0")
    # Ringkasan per akun lawan (additive; view=summary fokus ke sini)
    account_groups: List[ArusKasAccountGroup] = []


class ArusKasResponse(BaseSchema):
    belum_diklasifikasikan: ArusKasBagian
    jumlah_jurnal_belum_diklasifikasi: int = 0
    klasifikasi_lengkap: bool = True
    selisih_rekonsiliasi: Decimal = Decimal("0")
    periode: Periode
    operasional: ArusKasBagian
    investasi: ArusKasBagian
    pembiayaan: ArusKasBagian
    net_change: Decimal = Decimal("0")
    saldo_awal: Decimal = Decimal("0")
    saldo_akhir: Decimal = Decimal("0")


# --- Buku Besar ---
class AkunInfo(BaseSchema):
    kode: str
    nama: str


class BukuBesarTransaksi(BaseSchema):
    tanggal: str
    no_jurnal: str
    deskripsi: str
    debit: Decimal = Decimal("0")
    kredit: Decimal = Decimal("0")
    saldo: Decimal = Decimal("0")


class BukuBesarResponse(BaseSchema):
    akun: AkunInfo
    periode: Periode
    saldo_awal: Decimal = Decimal("0")
    transaksi: List[BukuBesarTransaksi] = []
    total_debit: Decimal = Decimal("0")
    total_kredit: Decimal = Decimal("0")
    saldo_akhir: Decimal = Decimal("0")


# --- Mutasi Kas / Bank ---
class MutasiKasBankTransaksi(BaseSchema):
    tanggal: str
    no_jurnal: str
    deskripsi: str
    debit: Decimal = Decimal("0")
    kredit: Decimal = Decimal("0")
    saldo: Decimal = Decimal("0")
    akun: str = ""


class MutasiKasBankResponse(BaseSchema):
    periode: Periode
    transaksi: List[MutasiKasBankTransaksi] = []


# --- Umur Piutang / Hutang (Aging) ---
class UmurInvoice(BaseSchema):
    invoice_id: Optional[UUID] = None
    nilai_tagihan: Decimal = Decimal("0")
    total_bayar: Decimal = Decimal("0")
    total_retur: Decimal = Decimal("0")
    status_pembayaran: Optional[str] = None
    no_dokumen: str
    tanggal: str
    jatuh_tempo: str
    nilai: Decimal = Decimal("0")
    umur_hari: int = 0  # negatif = belum jatuh tempo


class UmurItem(BaseSchema):
    pihak_id: Optional[UUID] = None
    nama: str
    total: Decimal = Decimal("0")
    belum_jatuh_tempo: Decimal = Decimal("0")
    umur_1_30: Decimal = Decimal("0")
    umur_31_60: Decimal = Decimal("0")
    umur_61_90: Decimal = Decimal("0")
    umur_91_plus: Decimal = Decimal("0")
    rincian: List[UmurInvoice] = []


class UmurPiutangResponse(BaseSchema):
    dokumen_kas_tanpa_alokasi: int = 0
    nilai_kas_tanpa_alokasi: Decimal = Decimal("0")
    retur_tanpa_invoice: int = 0
    nilai_retur_tanpa_invoice: Decimal = Decimal("0")
    kelebihan_pelunasan: Decimal = Decimal("0")
    as_of_date: str
    items: List[UmurItem] = []
    total: Decimal = Decimal("0")
    total_belum_jatuh_tempo: Decimal = Decimal("0")
    total_umur_1_30: Decimal = Decimal("0")
    total_umur_31_60: Decimal = Decimal("0")
    total_umur_61_90: Decimal = Decimal("0")
    total_umur_91_plus: Decimal = Decimal("0")


class UmurHutangResponse(BaseSchema):
    dokumen_kas_tanpa_alokasi: int = 0
    nilai_kas_tanpa_alokasi: Decimal = Decimal("0")
    retur_tanpa_invoice: int = 0
    nilai_retur_tanpa_invoice: Decimal = Decimal("0")
    kelebihan_pelunasan: Decimal = Decimal("0")
    as_of_date: str
    items: List[UmurItem] = []
    total: Decimal = Decimal("0")
    total_belum_jatuh_tempo: Decimal = Decimal("0")
    total_umur_1_30: Decimal = Decimal("0")
    total_umur_31_60: Decimal = Decimal("0")
    total_umur_61_90: Decimal = Decimal("0")
    total_umur_91_plus: Decimal = Decimal("0")


# --- Rekap Kas & Bank ---
class RekapKasBankItem(BaseSchema):
    kode: str
    nama: str
    jenis: str
    saldo_awal: Decimal = Decimal("0")
    total_masuk: Decimal = Decimal("0")
    total_keluar: Decimal = Decimal("0")
    saldo_akhir: Decimal = Decimal("0")


class RekapKasBankResponse(BaseSchema):
    periode: Periode
    akun: List[RekapKasBankItem] = []


class InvalidReportingJournal(BaseSchema):
    journal_id: UUID
    no_jurnal: str


class ReportValidationResponse(BaseSchema):
    periode: Periode
    valid: bool
    checks: dict[str, Decimal]
    jurnal_tidak_valid: List[InvalidReportingJournal]
    klasifikasi_arus_kas_lengkap: bool
    jumlah_jurnal_belum_diklasifikasi: int


# ==========================================
# Tahap 3 — Rekonsiliasi Persediaan vs Buku Besar
# ==========================================

class RekonsiliasiPersediaanAkunItem(BaseSchema):
    id: str
    kode: str
    nama: str
    status: Optional[str] = None


class RekonsiliasiPersediaanBarangItem(BaseSchema):
    id: str
    kode: str
    nama: str
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    qty: Decimal = Decimal("0")
    nilai_stok: Decimal = Decimal("0")
    akun_persediaan_id: Optional[str] = None
    status_mapping: str = "MAPPED"  # MAPPED | FALLBACK


class RekonsiliasiPersediaanAkunRow(BaseSchema):
    akun: RekonsiliasiPersediaanAkunItem
    saldo_buku_besar: Decimal = Decimal("0")
    total_nilai_stok: Decimal = Decimal("0")
    selisih: Decimal = Decimal("0")  # buku_besar - stok
    status: str = "MATCH"  # MATCH | MISMATCH
    barang: List[RekonsiliasiPersediaanBarangItem] = []


class RekonsiliasiPersediaanBarangBelumDipetakan(BaseSchema):
    id: str
    kode: str
    nama: str
    # === Update #093 — qty DESIMAL (mirror kolom stok Numeric(18,3)). ===
    qty: Decimal = Decimal("0")
    nilai_stok: Decimal = Decimal("0")
    kategori: Optional[str] = None


class RekonsiliasiPersediaanRingkasan(BaseSchema):
    total_akun_diperiksa: int = 0
    total_akun_match: int = 0
    total_akun_mismatch: int = 0
    total_akun_unmapped: int = 0
    total_selisih: Decimal = Decimal("0")


class RekonsiliasiPersediaanResponse(BaseSchema):
    basis: str = "CURRENT_ALL_POSTED"
    includes_future_postings: bool = True
    as_of: str
    ringkasan: RekonsiliasiPersediaanRingkasan
    items: List[RekonsiliasiPersediaanAkunRow] = []
    barang_belum_dipetakan: List[RekonsiliasiPersediaanBarangBelumDipetakan] = []


class RekonsiliasiPersediaanRingkasanResponse(BaseSchema):
    basis: str = "CURRENT_ALL_POSTED"
    includes_future_postings: bool = True
    as_of: str
    ringkasan: RekonsiliasiPersediaanRingkasan


# ==========================================
# Tahap 3 — Audit Transaksi Persediaan
# ==========================================

class AuditTransaksiAnomali(BaseSchema):
    tipe: str  # PENERIMAAN | PENGIRIMAN | RETUR_PEMBELIAN | RETUR_PENJUALAN | PENYESUAIAN
    id: str
    no_dokumen: Optional[str] = None
    status: Optional[str] = None
    jurnal_umum_id: Optional[str] = None
    catatan: str


class AuditTransaksiPersediaanResponse(BaseSchema):
    periode: Periode
    summary: dict
    anomali: List[AuditTransaksiAnomali] = []


# ==========================================
# Update AUD-17 — Rekap Pajak PPN & PPh 23
# ==========================================

class RekapPpnItem(BaseSchema):
    """Satu baris dokumen pajak (faktur/retur) dalam rekap PPN."""
    tanggal: date
    no_dokumen: str
    pihak: Optional[str] = None
    jenis: str  # KELUARAN | MASUKAN | RETUR_KELUARAN | RETUR_MASUKAN
    dpp: Decimal = Decimal("0")
    ppn: Decimal = Decimal("0")


class RekapPpnMasaItem(BaseSchema):
    """Agregasi rekap PPN per masa pajak (YYYY-MM)."""
    masa: str
    dpp_keluaran: Decimal = Decimal("0")
    ppn_keluaran: Decimal = Decimal("0")
    dpp_masukan: Decimal = Decimal("0")
    ppn_masukan: Decimal = Decimal("0")
    dpp_retur_keluaran: Decimal = Decimal("0")
    ppn_retur_keluaran: Decimal = Decimal("0")
    dpp_retur_masukan: Decimal = Decimal("0")
    ppn_retur_masukan: Decimal = Decimal("0")
    ppn_neto: Decimal = Decimal("0")  # ppn_keluaran - ppn_masukan (neto koreksi retur)


class RekapPpnResponse(BaseSchema):
    periode: Periode
    ringkasan_masa: List[RekapPpnMasaItem] = []
    rincian: List[RekapPpnItem] = []
    total: RekapPpnMasaItem | None = None


class RekapPph23Item(BaseSchema):
    """Satu baris pemotongan PPh 23 (dari pelunasan)."""
    tanggal: date
    pihak: Optional[str] = None
    npwp: Optional[str] = None
    no_bukti: str  # no dokumen kas
    no_invoice: Optional[str] = None
    dasar: Decimal = Decimal("0")
    pph23: Decimal = Decimal("0")
    sumber: str  # PELUNASAN
    sisi: str  # DIPOTONG_DARI_KITA (AR) | KITA_POTONG (AP)


class RekapPph23PihakItem(BaseSchema):
    """Agregasi PPh 23 per pihak (untuk rekap bukti potong e-Bupot)."""
    pihak: Optional[str] = None
    npwp: Optional[str] = None
    sisi: str
    total_dasar: Decimal = Decimal("0")
    total_pph23: Decimal = Decimal("0")


class RekapPph23Response(BaseSchema):
    periode: Periode
    rincian: List[RekapPph23Item] = []
    per_pihak: List[RekapPph23PihakItem] = []
    total_dipotong_dari_kita: Decimal = Decimal("0")  # akun PPh23 Dibayar di Muka (116003)
    total_kita_potong: Decimal = Decimal("0")  # akun Hutang PPh23 (213002)
