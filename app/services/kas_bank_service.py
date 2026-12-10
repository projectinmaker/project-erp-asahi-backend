"""
kas_bank_service.py

Service layer untuk modul Kas & Bank.
Menghandle CRUD + auto-posting jurnal untuk:
- PembayaranKas (+ PembayaranRincian)
- PenerimaanKas (+ PenerimaanRincian)
- TransferBank
"""

from app.services.accounting_control import atomic_accounting_write, require_unposted, require_no_stock_movement
from app.services.posting_service import reverse_journal

from datetime import datetime, date, timezone
from decimal import Decimal
from typing import List, Optional, Tuple
from uuid import UUID

from loguru import logger
from sqlalchemy.orm import Session, joinedload

from app.models.akun_perkiraan import AkunPerkiraan
from app.models.transaksi.kas_bank.pembayaran import (
    PembayaranKas, StatusTransaksi,
    JENIS_TRANSAKSI_PELUNASAN_INVOICE, JENIS_TRANSAKSI_LAINNYA,
    JENIS_TRANSAKSI_KAS,
)
from app.models.transaksi.kas_bank.penerimaan import PenerimaanKas
from app.models.transaksi.kas_bank.transfer_bank import TransferBank
from app.models.detail.pembayaran_rincian import PembayaranRincian
from app.models.detail.penerimaan_rincian import PenerimaanRincian
from app.models.master.kas_bank_akun import KasBankAkun
from app.models.master.pengguna import Pengguna
from app.models.transaksi.payment_allocation import PaymentAllocation
# === Update #083 — JurnalUmum dipakai _detach_stale_journals (fix edit
# nominal ditolak "Dokumen sumber sudah memiliki jurnal untuk jenis
# posting ini" — lihat update_pembayaran_nominal). ===
from app.models.transaksi.jurnal import RefModule, JurnalUmum
from app.services.posting_service import auto_posting_jurnal, JurnalEntryItem
from app.services.setting_akun_service import (
    get_akun_id_or_raise,
    KEY_BEBAN_TRANSFER_BANK, KEY_POTONGAN_HUTANG,
    KEY_HUTANG_PPH23, KEY_PPH23_DIBAYAR_DIMUKA,
)
from app.utils.nomor_dokumen import get_nomor_dokumen, get_nomor_dokumen_tahunan, resolve_prefix


# ==========================================
# UPDATE #02 — JENIS TRANSAKSI KAS & BANK
# ==========================================
# Guard Transaksi Lainnya: akun piutang/hutang (kontrol AR/AP maupun
# subledger per pelanggan/supplier) hanya boleh tersentuh lewat alur
# Pelunasan Invoice (dengan alokasi invoice) — bukan lewat Transaksi
# Lainnya tanpa alokasi (koreksi miskom catatan-update-01).
AR_AP_FORBIDDEN_SYSTEM_TYPES = {"AR_CONTROL", "AP_CONTROL"}
AR_AP_FORBIDDEN_SUBCLASSES = {"ACCOUNTS_RECEIVABLE", "ACCOUNTS_PAYABLE"}


def normalize_jenis_transaksi(jenis_transaksi, is_settlement: bool = False) -> str:
    """Update #02 — resolusi jenis transaksi dokumen kas.

    - ``is_settlement=True`` (alur pelunasan /pelunasan/{piutang|hutang})
      SELALU menghasilkan PELUNASAN_INVOICE — akun piutang/hutang hanya
      boleh tersentuh lewat alokasi invoice.
    - ``None``/kosong → TRANSAKSI_LAINNYA (perilaku lama/backward compat).
    - PELUNASAN_INVOICE eksplisit lewat payload umum → ditolak dengan
      pesan mengarah ke alur Pelunasan Invoice.
    """
    if is_settlement:
        return JENIS_TRANSAKSI_PELUNASAN_INVOICE
    jenis = (jenis_transaksi or "").strip().upper() or JENIS_TRANSAKSI_LAINNYA
    if jenis == JENIS_TRANSAKSI_PELUNASAN_INVOICE:
        raise ValueError(
            "Pelunasan invoice harus dicatat lewat jenis transaksi 'Pelunasan Invoice' "
            "(pilih pelanggan/supplier → invoice outstanding → nominal → posting), "
            "bukan lewat payload penerimaan/pembayaran umum"
        )
    if jenis not in JENIS_TRANSAKSI_KAS:
        raise ValueError(
            f"Jenis transaksi tidak dikenal: {jenis_transaksi} "
            f"(pilihan: {', '.join(JENIS_TRANSAKSI_KAS)})"
        )
    return jenis


def _validate_akun_lawan_bukan_piutang_hutang(db: Session, akun_id) -> AkunPerkiraan:
    """Update #02 — Transaksi Lainnya dilarang memakai akun piutang/hutang.

    Mencakup akun kontrol AR/AP (system_account_type AR_CONTROL/AP_CONTROL
    atau account_subclass ACCOUNTS_RECEIVABLE/ACCOUNTS_PAYABLE) maupun
    subledger piutang/hutang per pelanggan/supplier (is_subledger).
    """
    akun = db.get(AkunPerkiraan, akun_id)
    if akun is None:
        raise ValueError("Akun rincian tidak ditemukan")
    system_type = (akun.system_account_type or "").upper()
    subclass = (akun.account_subclass or "").upper()
    if (system_type in AR_AP_FORBIDDEN_SYSTEM_TYPES
            or subclass in AR_AP_FORBIDDEN_SUBCLASSES
            or akun.is_subledger):
        raise ValueError(
            f"Akun {akun.kode} ({akun.nama}) adalah akun piutang/hutang. "
            "Pelunasan invoice tidak boleh dicatat lewat Transaksi Lainnya "
            "tanpa alokasi invoice — gunakan jenis transaksi 'Pelunasan Invoice' "
            "dan pilih invoice yang dilunasi."
        )
    return akun


def _guard_jenis_transaksi_immutable(db_obj, jenis_transaksi) -> None:
    """Update #02 — jenis transaksi dokumen kas immutable setelah create.

    Dipakai update_penerimaan/update_pembayaran: ``jenis_transaksi`` hanya
    boleh dikirim sama dengan nilai tersimpan (guard perubahan jenis).
    (Update #14 — cabang nilai tunggal BELUM_TERIDENTIFIKASI dihapus bersama
    fitur Identifikasi & Alokasi.)
    """
    if jenis_transaksi is not None:
        jenis_baru = (jenis_transaksi or "").strip().upper()
        jenis_lama = (getattr(db_obj, "jenis_transaksi", None) or JENIS_TRANSAKSI_LAINNYA).upper()
        if jenis_baru != jenis_lama:
            raise ValueError(
                "Jenis transaksi tidak dapat diubah setelah dokumen dibuat — "
                "batalkan dokumen ini dan buat dokumen baru dengan jenis yang tepat"
            )


def rincian(doc) -> list:
    """Akses aman relasi rincian dokumen kas (kosong bila belum ter-load)."""
    return list(getattr(doc, "rincian", None) or [])


def _guard_post_jenis_transaksi(db: Session, doc, rincian_rows) -> None:
    """Update #02 — validasi jenis transaksi saat posting (defense in depth).

    - TRANSAKSI_LAINNYA: akun rincian tidak boleh piutang/hutang (guard yang
      sama dengan create — juga melindungi draft lama yang dibuat sebelum
      validasi jenis transaksi ada).
    - PELUNASAN_INVOICE: invariant alokasi sudah divalidasi
      settlement_service.validate_payment (dipanggil sebelum guard ini).
    """
    jenis = (getattr(doc, "jenis_transaksi", None) or JENIS_TRANSAKSI_LAINNYA)
    if jenis == JENIS_TRANSAKSI_LAINNYA:
        for r in rincian_rows:
            _validate_akun_lawan_bukan_piutang_hutang(db, r.akun_perkiraan_id)


# ==========================================
# PEMBAYARAN KAS
# ==========================================

def get_pembayaran_list(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    status: Optional[str] = None,
    kas_bank_id: Optional[UUID] = None,
    tanggal_from: Optional[date] = None,
    tanggal_to: Optional[date] = None,
    jenis_transaksi: Optional[str] = None,
) -> Tuple[List[PembayaranKas], int]:
    """Ambil daftar pembayaran kas dengan filter & pagination.

    Update #02 — filter ``jenis_transaksi`` (PELUNASAN_INVOICE /
    TRANSAKSI_LAINNYA).
    """
    query = db.query(PembayaranKas).options(
        joinedload(PembayaranKas.kas_bank).joinedload(KasBankAkun.akun_perkiraan),
        joinedload(PembayaranKas.creator),
        joinedload(PembayaranKas.rincian).joinedload(PembayaranRincian.akun_perkiraan),
        joinedload(PembayaranKas.jurnal),
        # Update cetak "Pembayaran Lain" — supaya list bisa membedakan dokumen
        # settlement (Bayar Pemasok) vs pembayaran biasa (Pembayaran Lain):
        # relasi supplier + alokasi di-eager-load (schema response sudah punya
        # field-nya; tanpa ini list selalu tampak "tanpa alokasi").
        joinedload(PembayaranKas.supplier),
        joinedload(PembayaranKas.alokasi),
    )

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            PembayaranKas.no_bukti.ilike(pattern)
            | PembayaranKas.penerima.ilike(pattern)
            | PembayaranKas.no_nukti.ilike(pattern)
        )

    if status:
        query = query.filter(PembayaranKas.status == status)
    if kas_bank_id:
        query = query.filter(PembayaranKas.kas_bank_id == kas_bank_id)
    if tanggal_from:
        query = query.filter(PembayaranKas.tanggal >= tanggal_from)
    if tanggal_to:
        query = query.filter(PembayaranKas.tanggal <= tanggal_to)
    # === Update #02 — filter jenis transaksi ===
    if jenis_transaksi:
        query = query.filter(PembayaranKas.jenis_transaksi == jenis_transaksi.strip().upper())

    total = query.count()
    data = query.order_by(PembayaranKas.created_at.desc()).offset(skip).limit(limit).all()
    return data, total


def get_pembayaran_by_id(db: Session, pembayaran_id: UUID) -> Optional[PembayaranKas]:
    """Ambil 1 pembayaran berdasarkan ID dengan rincian."""
    item = (
        db.query(PembayaranKas)
        .options(
            joinedload(PembayaranKas.kas_bank).joinedload(KasBankAkun.akun_perkiraan),
            joinedload(PembayaranKas.creator),
            joinedload(PembayaranKas.supplier),
            joinedload(PembayaranKas.rincian).joinedload(PembayaranRincian.akun_perkiraan),
            joinedload(PembayaranKas.alokasi).joinedload(PaymentAllocation.purchase_invoice),
            joinedload(PembayaranKas.jurnal),
        )
        .filter(PembayaranKas.id == pembayaran_id)
        .first()
    )
    return item


# ═══════════════════════════════════════════════════════════════════════════
# Update #16 — Preview nomor dokumen berikutnya (form ala Accurate Desktop)
# ═══════════════════════════════════════════════════════════════════════════
def _prefix_nomor_pembayaran(db: Session, jenis: Optional[str]) -> str:
    """Prefix nomor dokumen pembayaran per jenis (kaidah Update #16):
    PELUNASAN_INVOICE → "PAY" (bayar invoice); lainnya → "VC" (Pembayaran Lain).

    === Update ASAHI #019 — prefix kini dibaca dari Preferensi → Penomoran ===
    (key PREFIX_PEMBAYARAN / PREFIX_PEMBAYARAN_LAIN; fallback nilai lama).
    """
    if (jenis or "").strip().upper() == "PELUNASAN_INVOICE":
        return resolve_prefix(db, "PEMBAYARAN", "PAY")
    return resolve_prefix(db, "PEMBAYARAN_LAIN", "VC")


def _prefix_nomor_penerimaan(db: Session, jenis: Optional[str]) -> str:
    """Prefix nomor dokumen penerimaan per jenis (kaidah Update #16):
    PELUNASAN_INVOICE → "REC" (terima pelunasan); lainnya → "PB" (Penerimaan Lain).

    === Update ASAHI #019 — prefix kini dibaca dari Preferensi → Penomoran ===
    (key PREFIX_PENERIMAAN / PREFIX_PENERIMAAN_LAIN; fallback nilai lama).

    === Update #031 — TERMIN_SO (pembayaran termin Sales Order dari pelanggan)
    ikut prefix PENERIMAAN "REC" — sama-sama penerimaan dari pelanggan. ===
    """
    if (jenis or "").strip().upper() in ("PELUNASAN_INVOICE", "TERMIN_SO"):
        return resolve_prefix(db, "PENERIMAAN", "REC")
    return resolve_prefix(db, "PENERIMAAN_LAIN", "PB")


def peek_nomor_pembayaran(db: Session, jenis: Optional[str] = None, tanggal: Optional[date] = None) -> str:
    """Hitung nomor dokumen pembayaran BERIKUTNYA tanpa membuat dokumen.

    Indikatif saja (bisa bergeser bila ada dokumen lain dibuat lebih dulu);
    nomor final tetap di-generate ulang create_pembayaran saat create.
    """
    tgl = tanggal or date.today()
    return get_nomor_dokumen_tahunan(
        db, PembayaranKas, prefix=_prefix_nomor_pembayaran(db, jenis),
        no_column="no_bukti", tanggal=tgl,
    )


def peek_nomor_penerimaan(db: Session, jenis: Optional[str] = None, tanggal: Optional[date] = None) -> str:
    """Hitung nomor dokumen penerimaan BERIKUTNYA tanpa membuat dokumen."""
    tgl = tanggal or date.today()
    return get_nomor_dokumen_tahunan(
        db, PenerimaanKas, prefix=_prefix_nomor_penerimaan(db, jenis),
        no_column="no_bukti", tanggal=tgl,
    )


@atomic_accounting_write
def create_pembayaran(
    db: Session,
    no_nukti: Optional[str],  # Update #16 — boleh None (auto-isi = no_bukti)
    tanggal: datetime,
    kas_bank_id: UUID,
    rincian_data: list,
    no_cek: Optional[str] = None,
    cek_kosong: bool = False,  # Update #16 — paritas Accurate "Cek Kosong"
    penerima: Optional[str] = None,
    catatan: Optional[str] = None,
    auto_post_jurnal: bool = False,
    created_by: UUID = None,
    is_settlement: bool = False,
    tanggal_cek: Optional[date] = None,
    jumlah_cek: Optional[Decimal] = None,
    mata_uang: Optional[str] = None,
    nilai_tukar: Optional[Decimal] = None,
    jenis_transaksi: Optional[str] = None,
) -> PembayaranKas:
    """
    Buat PembayaranKas baru beserta rincian.
    - Generate no_bukti otomatis
    - Hitung total_nilai dari sum rincian
    - Auto-post jurnal jika auto_post_jurnal=True dan status=SELESAI

    Parameter:
        is_settlement: True kalau ini adalah pelunasan AP (punya allocation
            ke purchase_invoice). Akan memakai RefModule.AP_SETTLEMENT
            (canonical) di jurnal + jenis_transaksi PELUNASAN_INVOICE.
        tanggal_cek / jumlah_cek / mata_uang / nilai_tukar:
            Update cetak "Bayar Pemasok" — info header tambahan untuk layout
            cetak (tgl cek, jumlah cek, mata uang, nilai tukar).
        jenis_transaksi: Update #02 — jenis transaksi Kas & Bank
            (TRANSAKSI_LAINNYA default; PELUNASAN_INVOICE ditolak di sini —
            harus lewat alur settlement).
    """
    try:
        # Phase G: validate kas_bank ACTIVE
        from app.services.cash_bank_validation import validate_active_kas_bank
        kas_bank = validate_active_kas_bank(db, kas_bank_id, "Pembayaran Kas")

        # === Update #02 — resolusi jenis transaksi + rincian ===
        jenis = normalize_jenis_transaksi(jenis_transaksi, is_settlement)
        if not is_settlement:
            if not rincian_data:
                raise ValueError("Rincian akun lawan wajib diisi untuk Transaksi Lainnya")
            for r in rincian_data:
                _validate_akun_lawan_bukan_piutang_hutang(db, r.get("akun_perkiraan_id"))

        # Generate nomor bukti (pembayaran/pengeluaran kas)
        # Update ASAHI: pola penomoran seragam "PAY ASI/YYYY/NNN" (reset tahunan).
        # Update #16 — prefix PER JENIS transaksi (paritas Accurate Desktop):
        #   PELUNASAN_INVOICE (bayar invoice/pemasok) → "PAY" (tetap, menunggu
        #       konfirmasi klien);
        #   lainnya (TRANSAKSI_LAINNYA = "Pembayaran Lain", PELUNASAN_PAJAK)
        #       → "VC" (voucher pengeluaran, ala Accurate).
        # Sequence terpisah per prefix + reset tahunan (lihat
        # get_nomor_dokumen_tahunan) — dokumen lama "PAY ASI/..." tetap aman.
        _prefix_byr = _prefix_nomor_pembayaran(db, jenis)
        no_bukti = get_nomor_dokumen_tahunan(
            db, PembayaranKas, prefix=_prefix_byr,
            no_column="no_bukti", tanggal=tanggal.date()
        )

        # Update #16 — no_nukti (no bukti fisik) kini opsional ala Accurate:
        # kosong → auto-isi = nomor dokumen sistem (no_bukti).
        no_nukti_final = (no_nukti or "").strip() or no_bukti

        # Hitung total dari rincian
        total_nilai = sum(Decimal(str(r.get("nilai", 0))) for r in rincian_data)

        # Update cetak "Bayar Pemasok" — normalisasi mata uang & nilai tukar
        mata_uang = (mata_uang or "IDR").strip().upper()[:8] or "IDR"
        nilai_tukar = Decimal(str(nilai_tukar)) if nilai_tukar is not None else Decimal("1")
        if nilai_tukar <= 0:
            raise ValueError("Nilai tukar harus lebih dari 0")
        if jumlah_cek is not None:
            jumlah_cek = Decimal(str(jumlah_cek))
            if jumlah_cek < 0:
                raise ValueError("Jumlah cek tidak boleh negatif")

        # Buat header
        pembayaran = PembayaranKas(
            no_bukti=no_bukti,
            tanggal=tanggal,
            kas_bank_id=kas_bank_id,
            no_nukti=no_nukti_final,
            no_cek=no_cek,
            cek_kosong=cek_kosong,  # Update #16 — paritas Accurate
            tanggal_cek=tanggal_cek,
            jumlah_cek=jumlah_cek,
            mata_uang=mata_uang,
            nilai_tukar=nilai_tukar,
            penerima=penerima,
            catatan=catatan,
            total_nilai=total_nilai,
            auto_post_jurnal=auto_post_jurnal,
            status=StatusTransaksi.SELESAI if auto_post_jurnal else StatusTransaksi.DRAFT,
            created_by=created_by,
            jenis_transaksi=jenis,  # Update #02
        )
        db.add(pembayaran)
        db.flush()  # Flush untuk dapat ID

        # Buat rincian
        for r in rincian_data:
            detail = PembayaranRincian(
                pembayaran_id=pembayaran.id,
                akun_perkiraan_id=r["akun_perkiraan_id"],
                nilai=Decimal(str(r["nilai"])),
                # Update #16 — keterangan per baris rincian (opsional)
                keterangan=(r.get("keterangan") or None),
            )
            db.add(detail)

        # Auto-post jurnal
        from app.services.document_totals import refresh_totals
        db.flush()
        refresh_totals(pembayaran)
        if auto_post_jurnal:
            post_pembayaran(db, pembayaran, created_by, is_settlement=is_settlement)

        db.commit()
        db.refresh(pembayaran)
        logger.info(f"PembayaranKas created: {no_bukti} | total={total_nilai}")
        return pembayaran

    except Exception as e:
        db.rollback()
        logger.error(f"Error creating PembayaranKas: {e}")
        raise


@atomic_accounting_write
def update_pembayaran(
    db: Session,
    db_obj: PembayaranKas,
    tanggal: Optional[datetime] = None,
    kas_bank_id: Optional[UUID] = None,
    no_nukti: Optional[str] = None,
    no_cek: Optional[str] = None,
    cek_kosong: Optional[bool] = None,  # Update #16 — paritas Accurate
    penerima: Optional[str] = None,
    catatan: Optional[str] = None,
    auto_post_jurnal: Optional[bool] = None,
    tanggal_cek: Optional[date] = None,
    jumlah_cek: Optional[Decimal] = None,
    mata_uang: Optional[str] = None,
    nilai_tukar: Optional[Decimal] = None,
    jenis_transaksi: Optional[str] = None,
) -> PembayaranKas:
    """Update data pembayaran (hanya field yang diberikan).

    Update #02 — ``jenis_transaksi`` hanya boleh dikirim sama dengan jenis
    saat ini (tidak bisa berubah jenis; batalkan dokumen bila salah jenis).
    """
    require_unposted(db_obj)
    # === Update #02 — guard jenis transaksi immutable ===
    _guard_jenis_transaksi_immutable(db_obj, jenis_transaksi)
    if tanggal is not None:
        db_obj.tanggal = tanggal
    if kas_bank_id is not None:
        db_obj.kas_bank_id = kas_bank_id
    if no_nukti is not None:
        db_obj.no_nukti = no_nukti
    if no_cek is not None:
        db_obj.no_cek = no_cek
    # Update #16 — "Cek Kosong" (paritas Accurate)
    if cek_kosong is not None:
        db_obj.cek_kosong = cek_kosong
    # Update cetak "Bayar Pemasok" — info cek & mata uang
    if tanggal_cek is not None:
        db_obj.tanggal_cek = tanggal_cek
    if jumlah_cek is not None:
        db_obj.jumlah_cek = Decimal(str(jumlah_cek))
    if mata_uang is not None:
        db_obj.mata_uang = mata_uang.strip().upper()[:8] or "IDR"
    if nilai_tukar is not None:
        nilai_tukar = Decimal(str(nilai_tukar))
        if nilai_tukar <= 0:
            raise ValueError("Nilai tukar harus lebih dari 0")
        db_obj.nilai_tukar = nilai_tukar
    if penerima is not None:
        db_obj.penerima = penerima
    if catatan is not None:
        db_obj.catatan = catatan
    if auto_post_jurnal is not None:
        db_obj.auto_post_jurnal = auto_post_jurnal

    db.add(db_obj)
    from app.services.document_totals import refresh_totals
    refresh_totals(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


@atomic_accounting_write
def cancel_pembayaran(db: Session, db_obj: PembayaranKas, user_id: Optional[UUID] = None) -> PembayaranKas:
    """Batalkan pembayaran (status -> BATAL)."""
    if db_obj.status == StatusTransaksi.BATAL:
        raise ValueError("Pembayaran sudah dibatalkan")
    if getattr(db_obj, "jurnal_umum_id", None):
        reverse_journal(db, db_obj.jurnal_umum_id, user_id or db_obj.created_by)
    db_obj.status = StatusTransaksi.BATAL
    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    logger.info(f"PembayaranKas cancelled: {db_obj.no_bukti}")
    return db_obj


# ==========================================
# === Update #083 — DETACH JURNAL LAMA DARI IDENTITAS DOKUMEN ===
# ==========================================
def _detach_stale_journals(db: Session, db_obj, keep_ids=()) -> int:
    """Lepas ref_module / ref_id / ref_no jurnal-jurnal lama dokumen kas.

    Fix bug #083: edit nominal Pembayaran dokumen SELESAI ditolak dengan
    "Dokumen sumber sudah memiliki jurnal untuk jenis posting ini".

    Akar masalah: ``auto_posting_jurnal`` (posting_service) menjalankan guard
    anti-posting-ganda — bila sudah ada jurnal yang menunjuk dokumen sumber
    (ref_module/ref_id/ref_no) untuk jenis posting yang sama, posting ulang
    ditolak. Problemnya, saat edit nominal #081 jurnal lama HANYA dibalik
    (reverse_journal) — jurnal lama + jurnal pembaliknya TETAP memegang ref
    dokumen, jadi guard selalu menolak jurnal baru (setiap kali nominal
    dikurangi MAUPUN ditambah — keduanya gagal dengan notice yang sama).

    Solusi: setelah jurnal lama dibalik, seluruh jurnal "usang" dokumen ini
    (jurnal lama aktif, jurnal pembaliknya, dan sisa jurnal edit-edit
    sebelumnya yang masih ter-link) dilepas ref-nya (ref_module/ref_id/
    ref_no → NULL). Keterangan jurnal TIDAK disentuh — keterangan jurnal
    pembalik memuat no bukti + alasan edit ("Edit nominal VC ASI/2026/001:
    nombok 30rb") dan keterangan jurnal lama memuat no bukti juga, jadi
    jejak audit tetap terbaca di Daftar Jurnal / Buku Besar. Jurnal baru
    hasil edit menjadi SATU-SATUNYA jurnal aktif yang menunjuk dokumen —
    guard duplikat lolos dan edit tersimpan.

    Aman dipanggil berulang (idempotent): bila tidak ada jurnal usang,
    tidak ada yang diubah. Dipanggil di dalam transaksi
    atomic_accounting_write — rollback otomatis bila ada yang gagal.

    Return: jumlah jurnal yang dilepas ref-nya.
    """
    stale_ids = set()

    # 1) Jurnal aktif dokumen (jurnal_umum_id) — bila masih terpasang.
    active_jid = getattr(db_obj, "jurnal_umum_id", None)
    if active_jid is not None:
        stale_ids.add(active_jid)

    # 2) Jurnal yang masih menunjuk dokumen lewat no bukti (ref_no — string,
    #    type-safe utk semua tipe kolom). Menangkap jurnal aktif era #081
    #    yang ref_id-nya tidak menunjuk dokumen maupun jurnal edit sebelumnya.
    no_bukti = getattr(db_obj, "no_bukti", None)
    if no_bukti:
        for j in db.query(JurnalUmum).filter(JurnalUmum.ref_no == no_bukti).all():
            stale_ids.add(j.id)

    # 3) Jurnal yang menunjuk dokumen lewat ref_id (bisa UUID ataupun string —
    #    coba keduanya; query yang tipe kolomnya tak kompatibel dilewati).
    doc_id = getattr(db_obj, "id", None)
    if doc_id is not None:
        for cand in (doc_id, str(doc_id)):
            try:
                rows = db.query(JurnalUmum).filter(JurnalUmum.ref_id == cand).all()
            except Exception:  # noqa: BLE001 — tipe kolom tak kompatibel
                continue
            for j in rows:
                stale_ids.add(j.id)

    # 4) Jurnal pembalik atas jurnal-jurnal usang (termasuk hasil
    #    reverse_journal yang baru saja dibuat oleh pemanggil).
    if stale_ids:
        for r in db.query(JurnalUmum).filter(
            JurnalUmum.reversal_of_id.in_(list(stale_ids))
        ).all():
            stale_ids.add(r.id)

    stale_ids -= {k for k in (keep_ids or ()) if k}

    detached = 0
    for jid in stale_ids:
        j = db.get(JurnalUmum, jid)
        if j is None:
            continue
        # Keterangan memuat no bukti (+ alasan edit utk jurnal pembalik) —
        # identitas manusiawi tetap terbaca; hanya ref struktural yang dilepas.
        if j.ref_module is not None or j.ref_id is not None or j.ref_no is not None:
            j.ref_module = None
            j.ref_id = None
            j.ref_no = None
            db.add(j)
            detached += 1
    if detached:
        db.flush()
        logger.info(
            f"Update #083: {detached} jurnal lama dokumen "
            f"{getattr(db_obj, 'no_bukti', db_obj.id)} dilepas ref-nya "
            f"(reverse + repost edit nominal)"
        )
    return detached


# ==========================================
# === Update #081 — EDIT NOMINAL PEMBAYARAN (rincian + alasan wajib) ===
# ==========================================
@atomic_accounting_write
def update_pembayaran_nominal(
    db: Session,
    db_obj: PembayaranKas,
    rincian_data: list,
    alasan: Optional[str],
    user_id: Optional[UUID] = None,
) -> PembayaranKas:
    """Edit nominal (rincian) Pembayaran dari kolom Aksi daftar + alasan edit.

    Permintaan user #081: "tambah fitur edit di kolom Aksi Pembayaran agar
    nominalnya bisa diedit dan tambahkan kolom alasan kenapa diedit".

    Perilaku:
    - Dokumen DRAFT: rincian diganti, total dihitung ulang (tanpa jurnal).
    - Dokumen SELESAI (posted): jurnal lama DIBALIK dulu (same-date reversal,
      keterangan memuat alasan), rincian diganti, lalu jurnal BARU diposting
      ulang di tanggal dokumen yang sama — jejak audit utuh (jurnal pembalik
      + jurnal baru + event workflow 'edit' oleh decorator).
      Update #083: jurnal lama/pembalik yang sudah dibalik juga DILEPAS dari
      ref dokumen (lihat _detach_stale_journals) supaya posting ulang tidak
      ditolak guard "Dokumen sumber sudah memiliki jurnal untuk jenis
      posting ini".
    - Alasan edit WAJIB (disimpan ke kolom alasan_edit — kolom "Alasan Edit"
      di daftar Pembayaran; edited_by/edited_at ikut tercatat).
    - Pembayaran PELUNASAN INVOICE (punya alokasi faktur) ditolak: nominalnya
      terikat alokasi invoice — batalkan & buat pelunasan baru.
    - Akun lawan yang SAMA boleh dipakai berkali-kali (#081) — guard duplikat
      tidak ada; guard piutang/hutang Transaksi Lainnya tetap berlaku.
    """
    status_val = (getattr(db_obj.status, "value", db_obj.status) or "").upper()
    if status_val == "BATAL":
        raise ValueError("Pembayaran sudah dibatalkan, tidak bisa diedit")
    if list(getattr(db_obj, "alokasi", None) or []):
        raise ValueError(
            "Pembayaran pelunasan invoice tidak bisa diedit nominalnya — nominal "
            "terikat alokasi faktur pelunasan. Batalkan dokumen ini dan buat "
            "pelunasan baru."
        )
    alasan_final = (alasan or "").strip()
    if not alasan_final:
        raise ValueError("Alasan edit wajib diisi")
    if not rincian_data:
        raise ValueError("Rincian pembayaran wajib diisi")

    # Guard jenis transaksi (mirror create): Transaksi Lainnya tidak boleh
    # memakai akun piutang/hutang tanpa alokasi invoice.
    jenis = (getattr(db_obj, "jenis_transaksi", None) or JENIS_TRANSAKSI_LAINNYA)
    if jenis == JENIS_TRANSAKSI_LAINNYA:
        for r in rincian_data:
            _validate_akun_lawan_bukan_piutang_hutang(db, r.get("akun_perkiraan_id"))

    rows = []
    total = Decimal("0")
    for r in rincian_data:
        nilai = Decimal(str(r.get("nilai", 0)))
        if nilai <= 0:
            raise ValueError("Semua rincian harus bernilai lebih dari 0")
        total += nilai
        rows.append((r["akun_perkiraan_id"], nilai, (r.get("keterangan") or None)))

    was_posted = getattr(db_obj, "jurnal_umum_id", None) is not None
    if was_posted:
        reverse_journal(
            db, db_obj.jurnal_umum_id, user_id or db_obj.created_by,
            reason=f"Edit nominal {db_obj.no_bukti}: {alasan_final}",
        )
        # === Update #083 — FIX "Dokumen sumber sudah memiliki jurnal untuk
        # jenis posting ini" saat edit nominal dokumen SELESAI (mau nominal
        # dikurangi MAUPUN ditambah, keduanya sempat ditolak): jurnal lama +
        # jurnal pembaliknya (+ sisa jurnal edit sebelumnya) dilepas dari
        # identitas dokumen supaya guard anti-posting-ganda di
        # auto_posting_jurnal tidak menolak jurnal baru. Dipanggil SEBELUM
        # jurnal_umum_id di-NULL-kan supaya helper tahu jurnal aktifnya. ===
        _detach_stale_journals(db, db_obj)
        db_obj.jurnal_umum_id = None
        db_obj.status = StatusTransaksi.DRAFT
    else:
        # === Update #083 — defensive: dokumen DRAFT yang masih menyisakan
        # jurnal lama ter-link (mis. sisa alur edit era #081) ikut dibersihkan
        # supaya penyelesaian/posting dokumen tidak mentok guard duplikat
        # yang sama. Tidak ada jurnal ter-link → tidak ada yang diubah. ===
        _detach_stale_journals(db, db_obj)

    # Ganti seluruh baris rincian (jumlah baris & akun boleh berubah;
    # akun sama boleh muncul lebih dari sekali — #081).
    db.query(PembayaranRincian).filter(
        PembayaranRincian.pembayaran_id == db_obj.id
    ).delete(synchronize_session=False)
    for akun_id, nilai, ket in rows:
        db.add(PembayaranRincian(
            pembayaran_id=db_obj.id,
            akun_perkiraan_id=akun_id,
            nilai=nilai,
            keterangan=ket,
        ))
    db_obj.total_nilai = total
    # === Update #081 — jejak alasan edit ===
    db_obj.alasan_edit = alasan_final
    db_obj.edited_by_id = user_id or db_obj.created_by
    db_obj.edited_at = datetime.now(timezone.utc)
    db.flush()

    # === Update #083 — expire relasi rincian SEBELUM dipakai refresh_totals
    # & post_pembayaran: baris lama dihapus dengan synchronize_session=False,
    # jadi koleksi in-memory db_obj.rincian MASIH memuat objek baris lama —
    # tanpa expire, total/jurnal baru bisa dihitung & diposting dari rincian
    # LAMA padahal barisnya sudah diganti (doc total ≠ jurnal). ===
    db.expire(db_obj, ["rincian"])

    from app.services.document_totals import refresh_totals
    refresh_totals(db_obj)

    if was_posted:
        # Posting ulang jurnal dari rincian baru (tanggal dokumen tetap).
        post_pembayaran(db, db_obj, user_id or db_obj.created_by, is_settlement=False)
    db.flush()
    db.refresh(db_obj)
    logger.info(
        f"PembayaranKas nominal edited: {db_obj.no_bukti} | total={total} | "
        f"alasan={alasan_final}"
    )
    return db_obj


# ==========================================
# PENERIMAAN KAS
# ==========================================

def get_penerimaan_list(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    status: Optional[str] = None,
    kas_bank_id: Optional[UUID] = None,
    tanggal_from: Optional[date] = None,
    tanggal_to: Optional[date] = None,
    jenis_transaksi: Optional[str] = None,
) -> Tuple[List[PenerimaanKas], int]:
    """Ambil daftar penerimaan kas dengan filter & pagination.

    Update #02 — filter ``jenis_transaksi``.
    """
    query = db.query(PenerimaanKas).options(
        joinedload(PenerimaanKas.kas_bank).joinedload(KasBankAkun.akun_perkiraan),
        joinedload(PenerimaanKas.creator),
        joinedload(PenerimaanKas.rincian).joinedload(PenerimaanRincian.akun_perkiraan),
        joinedload(PenerimaanKas.jurnal),
        # Update #01 — paritas dengan pembayaran: list Kas & Bank harus bisa
        # membedakan penerimaan settlement (pelunasan piutang) vs umum —
        # relasi pelanggan + alokasi di-eager-load.
        joinedload(PenerimaanKas.pelanggan),
        joinedload(PenerimaanKas.alokasi),
    )

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            PenerimaanKas.no_bukti.ilike(pattern)
            | PenerimaanKas.pemberi.ilike(pattern)
            | PenerimaanKas.no_nukti.ilike(pattern)
        )

    if status:
        query = query.filter(PenerimaanKas.status == status)
    if kas_bank_id:
        query = query.filter(PenerimaanKas.kas_bank_id == kas_bank_id)
    if tanggal_from:
        query = query.filter(PenerimaanKas.tanggal >= tanggal_from)
    if tanggal_to:
        query = query.filter(PenerimaanKas.tanggal <= tanggal_to)
    # === Update #02 — filter jenis transaksi ===
    if jenis_transaksi:
        query = query.filter(PenerimaanKas.jenis_transaksi == jenis_transaksi.strip().upper())

    total = query.count()
    data = query.order_by(PenerimaanKas.created_at.desc()).offset(skip).limit(limit).all()
    return data, total


def get_penerimaan_by_id(db: Session, penerimaan_id: UUID) -> Optional[PenerimaanKas]:
    """Ambil 1 penerimaan berdasarkan ID dengan rincian."""
    item = (
        db.query(PenerimaanKas)
        .options(
            joinedload(PenerimaanKas.kas_bank).joinedload(KasBankAkun.akun_perkiraan),
            joinedload(PenerimaanKas.creator),
            joinedload(PenerimaanKas.pelanggan),
            joinedload(PenerimaanKas.rincian).joinedload(PenerimaanRincian.akun_perkiraan),
            joinedload(PenerimaanKas.alokasi).joinedload(PaymentAllocation.sales_invoice),
            joinedload(PenerimaanKas.jurnal),
        )
        .filter(PenerimaanKas.id == penerimaan_id)
        .first()
    )
    return item


@atomic_accounting_write
def create_penerimaan(
    db: Session,
    no_nukti: Optional[str],  # Update #16 — boleh None (auto-isi = no_bukti)
    tanggal: datetime,
    kas_bank_id: UUID,
    rincian_data: list,
    no_cek: Optional[str] = None,
    pemberi: Optional[str] = None,
    catatan: Optional[str] = None,
    auto_post_jurnal: bool = False,
    created_by: UUID = None,
    is_settlement: bool = False,
    jenis_transaksi: Optional[str] = None,
) -> PenerimaanKas:
    """Buat PenerimaanKas baru beserta rincian + auto-post jurnal.

    Parameter:
        is_settlement: True kalau ini adalah pelunasan AR (punya allocation
            ke sales_invoice). Akan memakai RefModule.AR_SETTLEMENT
            (canonical) di jurnal + jenis_transaksi PELUNASAN_INVOICE.
        jenis_transaksi: Update #02 — jenis transaksi Kas & Bank
            (TRANSAKSI_LAINNYA default / PELUNASAN_INVOICE lewat alur
            settlement — lihat normalize_jenis_transaksi).
    """
    try:
        # Phase G: validate kas_bank ACTIVE
        from app.services.cash_bank_validation import validate_active_kas_bank
        kas_bank = validate_active_kas_bank(db, kas_bank_id, "Penerimaan Kas")

        # === Update #02 — resolusi jenis transaksi + rincian ===
        jenis = normalize_jenis_transaksi(jenis_transaksi, is_settlement)
        if not is_settlement:
            if not rincian_data:
                raise ValueError("Rincian akun lawan wajib diisi untuk Transaksi Lainnya")
            for r in rincian_data:
                _validate_akun_lawan_bukan_piutang_hutang(db, r.get("akun_perkiraan_id"))

        # Update ASAHI: pola penomoran seragam "REC ASI/YYYY/NNN" (reset tahunan).
        # Update #16 — prefix PER JENIS transaksi (paritas Accurate Desktop):
        #   PELUNASAN_INVOICE (terima pelunasan piutang/pelanggan) → "REC"
        #       (tetap, menunggu konfirmasi klien);
        #   lainnya (TRANSAKSI_LAINNYA = "Penerimaan Lain") → "PB"
        #       (voucher penerimaan, ala Accurate "Penerimaan lain").
        # Sequence terpisah per prefix + reset tahunan — dokumen lama
        # "REC ASI/..." tetap aman.
        _prefix_trm = _prefix_nomor_penerimaan(db, jenis)
        no_bukti = get_nomor_dokumen_tahunan(
            db, PenerimaanKas, prefix=_prefix_trm,
            no_column="no_bukti", tanggal=tanggal.date()
        )

        # Update #16 — no_nukti (no bukti fisik) kini opsional ala Accurate:
        # kosong → auto-isi = nomor dokumen sistem (no_bukti).
        no_nukti_final = (no_nukti or "").strip() or no_bukti

        total_nilai = sum(Decimal(str(r.get("nilai", 0))) for r in rincian_data)

        penerimaan = PenerimaanKas(
            no_bukti=no_bukti,
            tanggal=tanggal,
            kas_bank_id=kas_bank_id,
            no_nukti=no_nukti_final,
            no_cek=no_cek,
            pemberi=pemberi,
            catatan=catatan,
            total_nilai=total_nilai,
            auto_post_jurnal=auto_post_jurnal,
            status=StatusTransaksi.SELESAI if auto_post_jurnal else StatusTransaksi.DRAFT,
            created_by=created_by,
            jenis_transaksi=jenis,  # Update #02
        )
        db.add(penerimaan)
        db.flush()

        for r in rincian_data:
            detail = PenerimaanRincian(
                penerimaan_id=penerimaan.id,
                akun_perkiraan_id=r["akun_perkiraan_id"],
                nilai=Decimal(str(r["nilai"])),
                # Update #16 — keterangan per baris rincian (opsional)
                keterangan=(r.get("keterangan") or None),
            )
            db.add(detail)

        from app.services.document_totals import refresh_totals
        db.flush()
        refresh_totals(penerimaan)
        if auto_post_jurnal:
            post_penerimaan(db, penerimaan, created_by, is_settlement=is_settlement)

        db.commit()
        db.refresh(penerimaan)
        logger.info(f"PenerimaanKas created: {no_bukti} | total={total_nilai}")
        return penerimaan

    except Exception as e:
        db.rollback()
        logger.error(f"Error creating PenerimaanKas: {e}")
        raise


@atomic_accounting_write
def update_penerimaan(
    db: Session,
    db_obj: PenerimaanKas,
    tanggal: Optional[datetime] = None,
    kas_bank_id: Optional[UUID] = None,
    no_nukti: Optional[str] = None,
    no_cek: Optional[str] = None,
    pemberi: Optional[str] = None,
    catatan: Optional[str] = None,
    auto_post_jurnal: Optional[bool] = None,
    jenis_transaksi: Optional[str] = None,
) -> PenerimaanKas:
    """Update data penerimaan.

    Update #02 — ``jenis_transaksi`` immutable (guard).
    """
    require_unposted(db_obj)
    # === Update #02 — guard jenis transaksi immutable ===
    _guard_jenis_transaksi_immutable(db_obj, jenis_transaksi)
    if tanggal is not None:
        db_obj.tanggal = tanggal
    if kas_bank_id is not None:
        db_obj.kas_bank_id = kas_bank_id
    if no_nukti is not None:
        db_obj.no_nukti = no_nukti
    if no_cek is not None:
        db_obj.no_cek = no_cek
    if pemberi is not None:
        db_obj.pemberi = pemberi
    if catatan is not None:
        db_obj.catatan = catatan
    if auto_post_jurnal is not None:
        db_obj.auto_post_jurnal = auto_post_jurnal

    db.add(db_obj)
    from app.services.document_totals import refresh_totals
    refresh_totals(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


@atomic_accounting_write
def cancel_penerimaan(db: Session, db_obj: PenerimaanKas, user_id: Optional[UUID] = None) -> PenerimaanKas:
    """Batalkan penerimaan."""
    if db_obj.status == StatusTransaksi.BATAL:
        raise ValueError("Penerimaan sudah dibatalkan")
    if getattr(db_obj, "jurnal_umum_id", None):
        reverse_journal(db, db_obj.jurnal_umum_id, user_id or db_obj.created_by)
    db_obj.status = StatusTransaksi.BATAL
    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    logger.info(f"PenerimaanKas cancelled: {db_obj.no_bukti}")
    return db_obj


# ==========================================
# TRANSFER BANK
# ==========================================

def get_transfer_list(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    status: Optional[str] = None,
    tanggal_from: Optional[date] = None,
    tanggal_to: Optional[date] = None,
) -> Tuple[List[TransferBank], int]:
    """Ambil daftar transfer bank dengan filter & pagination."""
    query = db.query(TransferBank).options(
        joinedload(TransferBank.dari_kas_bank).joinedload(KasBankAkun.akun_perkiraan),
        joinedload(TransferBank.ke_kas_bank).joinedload(KasBankAkun.akun_perkiraan),
        joinedload(TransferBank.creator),
        joinedload(TransferBank.jurnal),
    )

    if search:
        pattern = f"%{search}%"
        query = query.filter(TransferBank.no_transfer.ilike(pattern))

    if status:
        query = query.filter(TransferBank.status == status)
    if tanggal_from:
        query = query.filter(TransferBank.tanggal >= tanggal_from)
    if tanggal_to:
        query = query.filter(TransferBank.tanggal <= tanggal_to)

    total = query.count()
    data = query.order_by(TransferBank.created_at.desc()).offset(skip).limit(limit).all()
    return data, total


def get_transfer_by_id(db: Session, transfer_id: UUID) -> Optional[TransferBank]:
    """Ambil 1 transfer berdasarkan ID."""
    return (
        db.query(TransferBank)
        .options(
            joinedload(TransferBank.dari_kas_bank).joinedload(KasBankAkun.akun_perkiraan),
            joinedload(TransferBank.ke_kas_bank).joinedload(KasBankAkun.akun_perkiraan),
            joinedload(TransferBank.creator),
            joinedload(TransferBank.jurnal),
        )
        .filter(TransferBank.id == transfer_id)
        .first()
    )


@atomic_accounting_write
def create_transfer(
    db: Session,
    tanggal: datetime,
    dari_kas_bank_id: UUID,
    ke_kas_bank_id: UUID,
    nilai_transfer: Decimal,
    biaya_transfer: Decimal = Decimal("0"),
    informasi: Optional[str] = None,
    # === Update #097 — PENERIMA (nama penerima dana; teks bebas opsional). ===
    penerima: Optional[str] = None,
    auto_post_jurnal: bool = False,
    created_by: UUID = None,
) -> TransferBank:
    """Buat TransferBank baru + auto-post jurnal.

    Phase G fix (Catatan Cash/Bank §3 item 3,4,10):
    - Integrate validate_active_kas_bank for both dari & ke
    - Integrate validate_transfer_banks_different
    - Integrate validate_transfer_amount
    """
    from app.services.cash_bank_validation import (
        validate_active_kas_bank,
        validate_transfer_banks_different,
        validate_transfer_amount,
    )

    try:
        # Phase G: validate banks different
        validate_transfer_banks_different(dari_kas_bank_id, ke_kas_bank_id, "Pindah Buku")

        # Phase G: validate both banks ACTIVE
        dari_kb = validate_active_kas_bank(db, dari_kas_bank_id, "Pindah Buku (asal)")
        ke_kb = validate_active_kas_bank(db, ke_kas_bank_id, "Pindah Buku (tujuan)")

        # Phase G: validate amount > 0 and fee >= 0
        validate_transfer_amount(nilai_transfer, biaya_transfer, "Pindah Buku")

        # Update ASAHI: pola penomoran seragam "TRF ASI/YYYY/NNN" (reset tahunan).
        # === Update ASAHI #019 — prefix & kode perusahaan via Preferensi ===
        # (doc_type TRANSFER_BANK; fallback "TRF" — perilaku lama bila belum diubah).
        no_transfer = get_nomor_dokumen_tahunan(
            db, TransferBank, prefix="TRF",
            no_column="no_transfer", tanggal=tanggal.date(),
            doc_type="TRANSFER_BANK",
        )

        transfer = TransferBank(
            no_transfer=no_transfer,
            tanggal=tanggal,
            dari_kas_bank_id=dari_kas_bank_id,
            ke_kas_bank_id=ke_kas_bank_id,
            nilai_transfer=nilai_transfer,
            biaya_transfer=biaya_transfer,
            informasi=informasi,
            # === Update #097 — penerima: trim; kosong → NULL. ===
            penerima=(penerima or "").strip() or None,
            auto_post_jurnal=auto_post_jurnal,
            status=StatusTransaksi.SELESAI if auto_post_jurnal else StatusTransaksi.DRAFT,
            created_by=created_by,
        )
        db.add(transfer)
        db.flush()

        # Auto-post jurnal
        from app.services.document_totals import refresh_totals
        db.flush()
        refresh_totals(transfer)
        if auto_post_jurnal:
            post_transfer(db, transfer, created_by)

        db.commit()
        db.refresh(transfer)
        logger.info(f"TransferBank created: {no_transfer} | nilai={nilai_transfer}")
        return transfer

    except Exception as e:
        db.rollback()
        logger.error(f"Error creating TransferBank: {e}")
        raise


@atomic_accounting_write
def update_transfer(
    db: Session,
    db_obj: TransferBank,
    tanggal: Optional[datetime] = None,
    dari_kas_bank_id: Optional[UUID] = None,
    ke_kas_bank_id: Optional[UUID] = None,
    nilai_transfer: Optional[Decimal] = None,
    biaya_transfer: Optional[Decimal] = None,
    informasi: Optional[str] = None,
    # === Update #097 — PENERIMA: None = tidak berubah; string (termasuk
    # kosong "") = SET nilai — "" di-strip → NULL (mengosongkan). ===
    penerima: Optional[str] = None,
    auto_post_jurnal: Optional[bool] = None,
) -> TransferBank:
    """Update data transfer."""
    require_unposted(db_obj)
    if tanggal is not None:
        db_obj.tanggal = tanggal
    if dari_kas_bank_id is not None:
        if dari_kas_bank_id == db_obj.ke_kas_bank_id:
            raise ValueError("Kas/Bank asal dan tujuan tidak boleh sama")
        db_obj.dari_kas_bank_id = dari_kas_bank_id
    if ke_kas_bank_id is not None:
        if ke_kas_bank_id == db_obj.dari_kas_bank_id:
            raise ValueError("Kas/Bank asal dan tujuan tidak boleh sama")
        db_obj.ke_kas_bank_id = ke_kas_bank_id
    if nilai_transfer is not None:
        db_obj.nilai_transfer = nilai_transfer
    if biaya_transfer is not None:
        db_obj.biaya_transfer = biaya_transfer
    if informasi is not None:
        db_obj.informasi = informasi
    if penerima is not None:
        db_obj.penerima = penerima.strip() or None
    if auto_post_jurnal is not None:
        db_obj.auto_post_jurnal = auto_post_jurnal

    db.add(db_obj)
    from app.services.document_totals import refresh_totals
    refresh_totals(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


@atomic_accounting_write
def cancel_transfer(db: Session, db_obj: TransferBank, user_id: Optional[UUID] = None) -> TransferBank:
    """Batalkan transfer."""
    if db_obj.status == StatusTransaksi.BATAL:
        raise ValueError("Transfer sudah dibatalkan")
    if getattr(db_obj, "jurnal_umum_id", None):
        reverse_journal(db, db_obj.jurnal_umum_id, user_id or db_obj.created_by)
    db_obj.status = StatusTransaksi.BATAL
    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    logger.info(f"TransferBank cancelled: {db_obj.no_transfer}")
    return db_obj

def post_pembayaran(db: Session, pembayaran, created_by, is_settlement: bool = False):
    """Post the existing document; caller owns commit/rollback and workflow checks.

    Parameter:
        is_settlement: True kalau pembayaran ini adalah pelunasan AP (punya
            allocation ke purchase_invoice). Akan memakai RefModule.AP_SETTLEMENT
            (canonical) supaya jurnal bisa dibedakan dari generic payment
            (expense / advance / dll). Default False (RefModule.PEMBAYARAN
            legacy) untuk backward compat.

    RefModule logic sesuai Master Roadmap §8 & §21:
        - Generic payment (expense, advance, dll) → RefModule.PEMBAYARAN (legacy)
        - AP settlement (pelunasan hutang ke supplier) → RefModule.AP_SETTLEMENT
    """
    from app.services.document_totals import validate_postable
    validate_postable(db, pembayaran)
    from app.services.settlement_service import validate_payment
    validate_payment(db, pembayaran)
    # === Update #02 — guard jenis transaksi saat posting (defense in depth) ===
    _guard_post_jenis_transaksi(db, pembayaran, rincian(pembayaran))
    tanggal = pembayaran.tanggal
    kas_bank = db.get(KasBankAkun, pembayaran.kas_bank_id)
    # === Update #17 — keterangan baris rincian (fitur #16) dialirkan ke
    # keterangan baris jurnal supaya buku besar mewarisi narasi per baris
    # (sebelumnya selalu None untuk baris rincian non-penalti). ===
    rincian_data = [
        {"akun_perkiraan_id": r.akun_perkiraan_id, "nilai": r.nilai,
         "keterangan": getattr(r, "keterangan", None)}
        for r in pembayaran.rincian
    ]
    no_bukti = pembayaran.no_bukti
    total_nilai = pembayaran.total_nilai
    # Update #5 — penalti pelunasan hutang: baris rincian akun penalti
    # otomatis menjadi Dr akun penalti (beban) di samping Dr akun kontrol
    # hutang per alokasi; Kas/Bank dikredit sebesar total (Σ alokasi + penalti)
    # sehingga total debit = total kredit tetap seimbang.
    penalti = Decimal(str(getattr(pembayaran, "penalti", 0) or 0))
    akun_penalti_id = getattr(pembayaran, "akun_penalti_id", None)
    # Update cetak "Bayar Pemasok" — Σ diskon pelunasan per faktur. Rincian
    # tetap Dr hutang sebesar Σ nilai PENUH, sedangkan Kas/Bank dikredit
    # total_nilai (Σ nilai − Σ diskon + penalti); selisihnya dikredit ke
    # akun Potongan Hutang (setting POTONGAN_HUTANG) supaya jurnal balance:
    #   Dr Hutang Σ nilai | Dr Penalti | Cr Kas total_nilai | Cr Potongan Σ diskon
    total_diskon = sum((Decimal(str(getattr(a, "diskon", 0) or 0)) for a in (pembayaran.alokasi or [])), Decimal("0"))
    if total_diskon > 0:
        akun_potongan_id = get_akun_id_or_raise(db, KEY_POTONGAN_HUTANG, "potongan hutang pelunasan")
    else:
        akun_potongan_id = None
    # Update #01 — PPh 23 ditahan dari pembayaran ke supplier (per faktur).
    # Kas keluar = total_nilai (net PPh 23); PPh 23 dikredit ke akun Hutang
    # PPh 23 (setting HUTANG_PPH23) supaya Dr hutang tetap sebesar nilai
    # penuh dan jurnal tetap balance.
    total_pph23 = sum((Decimal(str(getattr(a, "pph23", 0) or 0)) for a in (pembayaran.alokasi or [])), Decimal("0"))
    if total_pph23 > 0:
        akun_pph23_id = get_akun_id_or_raise(db, KEY_HUTANG_PPH23, "PPh 23 pelunasan hutang")
    else:
        akun_pph23_id = None
    entries = [
        # Kredit: Kas/Bank
        JurnalEntryItem(
            akun_perkiraan_id=kas_bank.akun_perkiraan_id,
            kredit=total_nilai,
            keterangan=f"Pembayaran {no_bukti}",
        ),
    ]
    # Kredit: Potongan Hutang (hanya bila ada diskon pelunasan)
    if akun_potongan_id is not None:
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=akun_potongan_id,
                kredit=total_diskon,
                keterangan=f"Potongan pelunasan {no_bukti}",
            )
        )
    # Kredit: Hutang PPh 23 (Update #01 — hanya bila ada PPh 23 ditahan)
    if akun_pph23_id is not None:
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=akun_pph23_id,
                kredit=total_pph23,
                keterangan=f"PPh 23 ditahan {no_bukti}",
            )
        )
    # Debit: Akun-akun dari rincian (grup akun kontrol alokasi + akun penalti)
    # Update #17 — keterangan baris jurnal: keterangan rincian (input user)
    # menang; fallback label penalti untuk baris akun penalti settlement.
    for r in rincian_data:
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=r["akun_perkiraan_id"],
                debit=Decimal(str(r["nilai"])),
                keterangan=(
                    r.get("keterangan")
                    or (f"Penalti pelunasan {no_bukti}"
                        if penalti > 0 and akun_penalti_id and r["akun_perkiraan_id"] == akun_penalti_id
                        else None)
                ),
            )
        )

    # RefModule: AP_SETTLEMENT kalau punya allocation, PEMBAYARAN kalau generic.
    ref_module = RefModule.AP_SETTLEMENT if is_settlement else RefModule.PEMBAYARAN
    keterangan = (
        f"Pelunasan Hutang (AP Settlement) {no_bukti}"
        if is_settlement
        else f"Pembayaran Kas {no_bukti}"
    )
    # === Update #02 — penanda jenis pada keterangan jurnal ===
    if penalti > 0:
        keterangan += f" (termasuk penalti {penalti})"
    if total_diskon > 0:
        keterangan += f" (termasuk diskon {total_diskon})"
    if total_pph23 > 0:
        keterangan += f" (termasuk PPh 23 ditahan {total_pph23})"

    jurnal = auto_posting_jurnal(
        db=db,
        ref_module=ref_module,
        ref_no=no_bukti,
        entries=entries,
        keterangan=keterangan,
        ref_id=pembayaran.id,
        tanggal=tanggal,
        created_by=created_by,
    )
    pembayaran.jurnal_umum_id = jurnal.id
    pembayaran.status = StatusTransaksi.SELESAI
    # === Update #052 — PO terkait invoice yang dialokasikan pembayaran ini
    # ikut disinkronkan (mirror #046 sisi SO): bila barang sudah diterima
    # penuh / nilai PO tertutup dan SEMUA invoice terhubung sudah LUNAS,
    # kolom status PO dinaikkan DIPROSES → SELESAI. Tanpa commit —
    # pemanggil/workflow yang memiliki transaksi. ===
    po_ids = set()
    for alloc in (pembayaran.alokasi or []):
        inv = getattr(alloc, "purchase_invoice", None)
        if inv is None:
            continue
        from app.services.pembelian_service import po_ids_of_invoice
        po_ids |= po_ids_of_invoice(db, inv)
    if po_ids:
        try:
            from app.services.pembelian_service import sync_po_completion
            sync_po_completion(db, po_ids)
        except Exception as sync_exc:  # noqa: BLE001 — jangan gagalkan posting
            from loguru import logger as _logger
            _logger.warning(
                f"Sync status PO pasca-posting pembayaran {no_bukti} dilewati: {sync_exc}"
            )
    return pembayaran


def post_penerimaan(db: Session, penerimaan, created_by, is_settlement: bool = False):
    """Post the existing document; caller owns commit/rollback and workflow checks.

    Parameter:
        is_settlement: True kalau penerimaan ini adalah pelunasan AR (punya
            allocation ke sales_invoice). Akan memakai RefModule.AR_SETTLEMENT
            (canonical) supaya jurnal bisa dibedakan dari generic receipt
            (other income / refund / dll). Default False (RefModule.PENERIMAAN
            legacy) untuk backward compat.

    RefModule logic sesuai Master Roadmap §8 & §15:
        - Generic receipt (other income, refund customer, dll) → RefModule.PENERIMAAN (legacy)
        - AR settlement (pelunasan piutang dari pelanggan) → RefModule.AR_SETTLEMENT
    """
    from app.services.document_totals import validate_postable
    validate_postable(db, penerimaan)
    from app.services.settlement_service import validate_payment
    validate_payment(db, penerimaan)
    # === Update #02 — guard jenis transaksi saat posting (defense in depth) ===
    _guard_post_jenis_transaksi(db, penerimaan, rincian(penerimaan))
    tanggal = penerimaan.tanggal
    kas_bank = db.get(KasBankAkun, penerimaan.kas_bank_id)
    # === Update #17 — keterangan baris rincian (fitur #16) dialirkan ke
    # keterangan baris jurnal (paritas dengan post_pembayaran). ===
    rincian_data = [
        {"akun_perkiraan_id": r.akun_perkiraan_id, "nilai": r.nilai,
         "keterangan": getattr(r, "keterangan", None)}
        for r in penerimaan.rincian
    ]
    no_bukti = penerimaan.no_bukti
    total_nilai = penerimaan.total_nilai
    # Update #5 — penalti pelunasan piutang: baris rincian akun penalti
    # otomatis menjadi Cr akun penalti (pendapatan) di samping Cr akun kontrol
    # piutang per alokasi; Kas/Bank didebit sebesar total (Σ alokasi + penalti)
    # sehingga total debit = total kredit tetap seimbang.
    penalti = Decimal(str(getattr(penerimaan, "penalti", 0) or 0))
    akun_penalti_id = getattr(penerimaan, "akun_penalti_id", None)
    entries = [
        # Debit: Kas/Bank
        JurnalEntryItem(
            akun_perkiraan_id=kas_bank.akun_perkiraan_id,
            debit=total_nilai,
            keterangan=f"Penerimaan {no_bukti}",
        ),
    ]
    # Update #01 — PPh 23 dipotong pelanggan saat pelunasan piutang (per
    # faktur): kas masuk = total_nilai (net PPh 23); PPh 23 didebit ke akun
    # PPh 23 Dibayar di Muka (setting PPH23_DIBAYAR_DIMUKA) supaya Cr
    # piutang tetap sebesar nilai penuh dan jurnal tetap balance.
    total_pph23 = sum((Decimal(str(getattr(a, "pph23", 0) or 0)) for a in (penerimaan.alokasi or [])), Decimal("0"))
    if total_pph23 > 0:
        akun_pph23_id = get_akun_id_or_raise(db, KEY_PPH23_DIBAYAR_DIMUKA, "PPh 23 potongan pelanggan")
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=akun_pph23_id,
                debit=total_pph23,
                keterangan=f"PPh 23 dipotong pelanggan {no_bukti}",
            )
        )
    # Kredit: Akun-akun dari rincian (grup akun kontrol alokasi + akun penalti)
    # Update #17 — keterangan baris jurnal: keterangan rincian (input user)
    # menang; fallback label penalti untuk baris akun penalti settlement.
    for r in rincian_data:
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=r["akun_perkiraan_id"],
                kredit=Decimal(str(r["nilai"])),
                keterangan=(
                    r.get("keterangan")
                    or (f"Penalti pelunasan {no_bukti}"
                        if penalti > 0 and akun_penalti_id and r["akun_perkiraan_id"] == akun_penalti_id
                        else None)
                ),
            )
        )

    # RefModule: AR_SETTLEMENT kalau punya allocation, PENERIMAAN kalau generic.
    ref_module = RefModule.AR_SETTLEMENT if is_settlement else RefModule.PENERIMAAN
    keterangan = (
        f"Pelunasan Piutang (AR Settlement) {no_bukti}"
        if is_settlement
        else f"Penerimaan Kas {no_bukti}"
    )
    # === Update #02 — penanda jenis pada keterangan jurnal ===
    if penalti > 0:
        keterangan += f" (termasuk penalti {penalti})"
    if total_pph23 > 0:
        keterangan += f" (termasuk PPh 23 dipotong pelanggan {total_pph23})"

    jurnal = auto_posting_jurnal(
        db=db,
        ref_module=ref_module,
        ref_no=no_bukti,
        entries=entries,
        keterangan=keterangan,
        ref_id=penerimaan.id,
        tanggal=tanggal,
        created_by=created_by,
    )
    penerimaan.jurnal_umum_id = jurnal.id
    penerimaan.status = StatusTransaksi.SELESAI
    # === Update #046 — SO ikut SELESAI saat tagihannya terpelunasi penuh:
    # penerimaan ini mengalokasikan pembayaran ke invoice-invoice atas SO —
    # bila seluruh nilai SO sudah ditagih & semua invoice-nya LUNAS, kolom
    # status SO dinaikkan DIPROSES → SELESAI (sinkronisasi dua arah; idempotent,
    # tanpa commit — pemanggil/workflow yang memiliki transaksi). ===
    so_ids = {
        alloc.sales_invoice.sales_order_id
        for alloc in (penerimaan.alokasi or [])
        if getattr(alloc, "sales_invoice_id", None) is not None
        and getattr(getattr(alloc, "sales_invoice", None), "sales_order_id", None) is not None
    }
    if so_ids:
        from app.services.penjualan_service import sync_so_completion
        sync_so_completion(db, so_ids)
    return penerimaan


def post_transfer(db: Session, transfer, created_by):
    """Post the existing document; caller owns commit/rollback and workflow checks."""
    from app.services.document_totals import validate_postable
    validate_postable(db, transfer)
    tanggal = transfer.tanggal
    dari_kb = db.get(KasBankAkun, transfer.dari_kas_bank_id)
    ke_kb = db.get(KasBankAkun, transfer.ke_kas_bank_id)
    no_transfer = transfer.no_transfer
    nilai_transfer = transfer.nilai_transfer
    biaya_transfer = transfer.biaya_transfer
    entries = [
        # Debit: Kas/Bank Tujuan
        JurnalEntryItem(
            akun_perkiraan_id=ke_kb.akun_perkiraan_id,
            debit=nilai_transfer,
            keterangan=f"Transfer ke {ke_kb.nama}",
        ),
        # Kredit: Kas/Bank Asal
        JurnalEntryItem(
            akun_perkiraan_id=dari_kb.akun_perkiraan_id,
            kredit=nilai_transfer,
            keterangan=f"Transfer dari {dari_kb.nama}",
        ),
    ]

    # Jika ada biaya transfer
    if biaya_transfer and biaya_transfer > 0:
        # D: Beban Transfer Bank (dari setting_akun) — K: Kas/Bank Asal (berkurang)
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=get_akun_id_or_raise(
                    db, KEY_BEBAN_TRANSFER_BANK, context=f"Transfer {no_transfer}"
                ),
                debit=biaya_transfer,
                keterangan=f"Biaya transfer {no_transfer}",
            )
        )
        entries.append(
            JurnalEntryItem(
                akun_perkiraan_id=dari_kb.akun_perkiraan_id,
                kredit=biaya_transfer,
                keterangan=f"Biaya transfer {no_transfer}",
            )
        )

    jurnal = auto_posting_jurnal(
        db=db,
        ref_module=RefModule.BANK_TRANSFER,
        ref_no=no_transfer,
        entries=entries,
        # === Update #072 — rename keterangan jurnal (label dokumen). ===
        keterangan=f"Pindah Buku {no_transfer}",
        ref_id=transfer.id,
        tanggal=tanggal,
        created_by=created_by,
    )
    transfer.jurnal_umum_id = jurnal.id
    transfer.status = StatusTransaksi.SELESAI
    return transfer
