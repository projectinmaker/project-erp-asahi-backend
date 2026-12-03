"""penawaran_service.py

Service layer untuk modul Penawaran (quotation) — Update #3, revisi #031/#032.

Blueprint = SalesOrder (header + detail + TransaksiBiaya), TANPA jurnal dan
TANPA workflow:
- create_penawaran: validasi pelanggan, sub_total per baris =
  harga * qty * (100 - diskon%) / 100, totals via document_totals.refresh_totals
  (order_docs — pola identik create_sales_order).
- Update #031 — penomoran "No Quotation":
    QUOT ASI/001/MJE/X/2026
    └prefix┘└kode┘└seq┘└singkatan pelanggan (LOCK dari master)┘└bulan romawi┘└tahun┘
  Nomor urut PER PELANGGAN, RESET PER TAHUN; user hanya memilih bulan & tahun
  (preview di form via peek_nomor_penawaran; nomor final ditetapkan saat simpan).
- Update #031 — item BARIS BEBAS: baris detail boleh berupa item yang diketik
  manual (belum ada di master barang — item penawaran "belum ada di gudang").
  Item bebas TIDAK dibuatkan di master data; tersimpan di tabel katalog
  penawaran (penawaran_katalog_item) supaya item berulang tinggal dipilih lagi.
- Update #032 — item bebas diteruskan ke SO SEBAGAI ITEM BEBAS (nama + satuan
  + harga manual; TIDAK dibuatkan di master barang, tidak menyentuh gudang —
  perilaku lama #031 yang auto-create master barang DIHAPUS). Item bebas
  tidak bisa dikirim (pengiriman hanya barang master) tapi bisa difakturkan.
- update_penawaran: hanya status DRAFT; full update header + replace details + biaya.
  Pelanggan tidak bisa diganti (bagian dari identitas nomor Quotation) —
  buat penawaran baru untuk pelanggan berbeda.
- convert_to_so: konversi jadi Sales Order (create_sales_order; === Update
  #094 — SO hasil konversi berhenti di DRAFT, tidak lagi langsung final;
  finalisasi lewat POST /sales-order/{id}/finalize ===), lalu penawaran
  menjadi SELESAI.
- Update #032 — REPEAT ORDER + REVISI:
  * Penawaran SELESAI tetap bisa dipakai lagi membuat SO baru (repeat order);
    penawaran tidak "hangus". Counter pemakaian = jumlah SO yang menaut
    penawaran_id (model property digunakan_count).
  * create_revisi: penawaran SELESAI direvisi → dokumen BARU berstatus
    SELESAI (final — #086), no_penawaran SAMA, revisi_ke+1 (tampil "Rev. N";
    label N = revisi_ke − 1 — #087: revisi PERTAMA tampil "Rev. 1");
    dokumen asal jadi DIREVISI (terkunci — tidak bisa dipakai/diedit;
    jejak harga lama utuh).
    DRAFT cukup diedit langsung (tanpa dokumen baru — keputusan user #032).
  * Update #087 — ALUR REVISI "SIMPAN DULU BARU TERBIT": form revisi
    ter-prefill dari dokumen asal di FRONTEND (semua field bisa diubah,
    termasuk kartu pajak PPN/PPh23 & nama item); dokumen revisi BARU hanya
    tercipta saat payload dikirim (klik Simpan) — POST tanpa payload
    (legacy) tetap didukung = revisi salin-utuh.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from loguru import logger
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.detail.penawaran_detail import PenawaranDetail
from app.models.master.pelanggan import Pelanggan
from app.models.master.penawaran_katalog import PenawaranKatalogItem
from app.models.transaksi.penjualan.penawaran import Penawaran
from app.models.transaksi.penjualan.sales_order import SalesOrder
from app.models.transaksi.penjualan.sales_order_penawaran import SalesOrderPenawaran
from app.models.transaksi.transaksi_biaya import TransaksiBiaya
from app.services.accounting_control import atomic_accounting_write, accounting_lock
from app.services.decimal_utils import safe_decimal, safe_int
from app.utils.nomor_dokumen import (
    ROMAN_MONTHS,
    get_kode_perusahaan,
    resolve_prefix,
    roman_month,
)


def _hitung_sub_total_line(harga: Decimal, qty: int, diskon: Decimal) -> Decimal:
    """=== Update #086 — sub_total per baris = harga * qty − diskon NOMINAL
    (semula: harga * qty * (100 − diskon%) / 100). Mirror SO. ==="""
    return harga * qty - (diskon or Decimal("0"))


def _normalize_details(details_data: list) -> None:
    """Isi sub_total tiap baris dari harga/qty/diskon (mutasi dict in-place)."""
    for d in details_data:
        d["sub_total"] = _hitung_sub_total_line(
            safe_decimal(d.get("harga")),
            # === Update #093 — qty DESIMAL: safe_int → safe_decimal. ===
            safe_decimal(d.get("qty")),
            safe_decimal(d.get("diskon")),
        )


def _validate_bulan_tahun(bulan: int | None, tahun: int | None, tanggal: datetime) -> tuple[int, int]:
    """Update #031 — resolusi bulan/tahun nomor Quotation.

    Default (bila tidak dikirim): mengikuti tanggal dokumen. Validasi bulan
    1-12 dan tahun masuk akal (2000-2100) — user hanya boleh mengisi itu saja;
    nomor urut & singkatan otomatis dari sistem/master.
    """
    b = int(bulan) if bulan is not None else tanggal.month
    t = int(tahun) if tahun is not None else tanggal.year
    if b < 1 or b > 12:
        raise ValueError("Bulan Quotation harus angka 1-12")
    if t < 2000 or t > 2100:
        raise ValueError("Tahun Quotation harus antara 2000-2100")
    return b, t


def _parse_quotation_seq(no: str, prefix: str, kode: str, tahun: int) -> int | None:
    """Parse nomor urut dari nomor Quotation berformat ketat.

    Format: "{PREFIX} {KODE}/{seq:03d}/{singkatan}/{bulan romawi}/{tahun}".
    Parse KETAT (5 segmen + segmen bulan harus romawi valid + segmen akhir =
    tahun) supaya dokumen lama "PEN ASI/2026/001" (3 segmen) atau nomor
    menyimpang TIDAK ikut terhitung dalam sequence.
    """
    if not no:
        return None
    parts = no.split("/")
    if len(parts) != 5:
        return None
    if parts[0] != f"{prefix} {kode}":
        return None
    if parts[3] not in ROMAN_MONTHS:
        return None
    if parts[4] != str(tahun):
        return None
    seq = parts[1]
    return int(seq) if seq.isdigit() else None


def _generate_no_quotation(
    db: Session, pelanggan: Pelanggan, bulan: int, tahun: int
) -> str:
    """Generate No Quotation berikutnya — urut PER PELANGGAN, reset per tahun.

    - Prefix dari Preferensi (doc_type PENAWARAN, default "QUOT" — Update #031).
    - Kode perusahaan dari Preferensi (default "ASI").
    - Segmen singkatan = snapshot pelanggan.singkatan (terkunci dari master;
      kosong → "-").
    - Sequence dihitung dari nomor Quotation pelanggan yang sama pada tahun
      tersebut — pattern LIKE longgar lalu parse ketat (lihat _parse_quotation_seq)
      supaya nomor lama format "PEN ASI/YYYY/NNN" tidak mengganggu.
    """
    accounting_lock(db)
    prefix = resolve_prefix(db, "PENAWARAN", "QUOT")
    kode = get_kode_perusahaan(db)
    singkatan = (getattr(pelanggan, "singkatan", None) or "").strip() or "-"

    pattern = f"{prefix} {kode}/%/{tahun}"
    rows = (
        db.query(Penawaran.no_penawaran)
        .filter(Penawaran.pelanggan_id == pelanggan.id, Penawaran.no_penawaran.like(pattern))
        .all()
    )
    last_seq = 0
    for (no,) in rows:
        seq = _parse_quotation_seq(no, prefix, kode, tahun)
        if seq is not None:
            last_seq = max(last_seq, seq)

    return f"{prefix} {kode}/{last_seq + 1:03d}/{singkatan}/{roman_month(bulan)}/{tahun}"


def peek_nomor_penawaran(db: Session, pelanggan_id: UUID, bulan: int, tahun: int) -> str:
    """Preview nomor Quotation BERIKUTNYA (indikatif, tanpa create) — Update #031.

    Dipakai form Penawaran untuk menampilkan nomor yang akan dipakai sebelum
    submit (pola "No. Dokumen" form Penerimaan #16). Nomor final di-generate
    ulang saat create.
    """
    pelanggan = db.query(Pelanggan).filter(Pelanggan.id == pelanggan_id).first()
    if not pelanggan:
        raise ValueError(f"Pelanggan dengan ID {pelanggan_id} tidak ditemukan")
    bulan, tahun = _validate_bulan_tahun(bulan, tahun, datetime.now(UTC))
    return _generate_no_quotation(db, pelanggan, bulan, tahun)


# ═══════════════════════════════════════════════════════════════════════════
# Update #031 — katalog item penawaran (item bebas, TIDAK masuk master data)
# ═══════════════════════════════════════════════════════════════════════════


def _upsert_katalog(db: Session, nama: str, satuan: str | None, harga: Decimal) -> PenawaranKatalogItem:
    """Upsert item katalog penawaran by nama (case-insensitive setelah strip).

    Baris baru → dipakai_count=1; sudah ada → satuan/harga diperbarui ke
    nilai terakhir + dipakai_count naik. Dipanggil saat penawaran disimpan
    (create maupun update) untuk setiap baris item bebas.
    """
    nama_norm = (nama or "").strip()
    row = (
        db.query(PenawaranKatalogItem)
        .filter(func.lower(func.trim(PenawaranKatalogItem.nama)) == nama_norm.lower())
        .first()
    )
    if row is not None:
        if satuan:
            row.satuan_nama = satuan
        row.harga = harga or Decimal("0")
        row.dipakai_count = (row.dipakai_count or 0) + 1
        return row
    row = PenawaranKatalogItem(
        nama=nama_norm,
        satuan_nama=(satuan or None),
        harga=harga or Decimal("0"),
        dipakai_count=1,
    )
    db.add(row)
    db.flush()
    return row


def get_katalog_items(db: Session, search: str | None = None, limit: int = 50) -> list[PenawaranKatalogItem]:
    """Daftar item katalog penawaran (paling sering dipakai duluan).

    Dipakai form Penawaran sebagai saran item bebas — item berulang tinggal
    dipilih lagi (nama/satuan/harga terakhir terisi otomatis).
    """
    query = db.query(PenawaranKatalogItem)
    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(PenawaranKatalogItem.nama.ilike(pattern))
    return (
        query.order_by(PenawaranKatalogItem.dipakai_count.desc(), PenawaranKatalogItem.nama.asc())
        .limit(max(1, min(limit, 200)))
        .all()
    )


def _normalize_free_item(d: dict) -> None:
    """Normalisasi baris item bebas (mutasi dict in-place) — Update #031.

    Baris bebas = barang_id kosong + item_nama terisi. Wajib ada nama;
    satuan/harga opsional (harga default 0). Normalisasi strip.
    """
    item_nama = (d.get("item_nama") or "").strip()
    if not item_nama:
        raise ValueError("Baris item bebas wajib memiliki nama item")
    d["item_nama"] = item_nama
    d["item_satuan"] = (d.get("item_satuan") or "").strip() or None
    d["katalog_id"] = d.get("katalog_id") or None


# ═══════════════════════════════════════════════════════════════════════════
# CRUD Penawaran
# ═══════════════════════════════════════════════════════════════════════════


def get_penawaran_list(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: str | None = None,
    status: str | None = None,
    pelanggan_id: UUID | None = None,
    tanggal_from: date | None = None,
    tanggal_to: date | None = None,
) -> tuple[list[Penawaran], int]:
    """Ambil daftar penawaran dengan filter & pagination (mirror list SO).

    Update #032: selectinload sales_orders (counter "dipakai N× SO" di
    response tanpa N+1 query).
    Update #086: tambah selectinload so_links (junction — SO pemakai dari
    merge penawaran ikut terhitung di counter/sisa).
    """
    query = db.query(Penawaran).options(
        joinedload(Penawaran.pelanggan),
        joinedload(Penawaran.syarat_bayar),
        joinedload(Penawaran.creator),
        joinedload(Penawaran.details).joinedload(PenawaranDetail.barang),
        joinedload(Penawaran.details).joinedload(PenawaranDetail.satuan),
        joinedload(Penawaran.biaya_tambahan),
        # Update #032 — repeat order counter
        selectinload(Penawaran.sales_orders),
        # Update #086 — junction so_links (SO pemakai hasil merge penawaran)
        selectinload(Penawaran.so_links).joinedload(SalesOrderPenawaran.sales_order),
    )

    if search:
        pattern = f"%{search}%"
        query = query.outerjoin(Pelanggan, Pelanggan.id == Penawaran.pelanggan_id).filter(
            Penawaran.no_penawaran.ilike(pattern)
            | Pelanggan.nama.ilike(pattern)
        )
    if status:
        query = query.filter(Penawaran.status == status)
    if pelanggan_id:
        query = query.filter(Penawaran.pelanggan_id == pelanggan_id)
    if tanggal_from:
        query = query.filter(Penawaran.tanggal >= tanggal_from)
    if tanggal_to:
        query = query.filter(Penawaran.tanggal <= tanggal_to)

    total = query.count()
    data = query.order_by(Penawaran.created_at.desc()).offset(skip).limit(limit).all()
    return data, total


def get_penawaran_by_id(db: Session, penawaran_id: UUID) -> Penawaran | None:
    """Ambil 1 penawaran berdasarkan ID dengan detail + biaya (mirror get SO)."""
    return (
        db.query(Penawaran)
        .options(
            joinedload(Penawaran.pelanggan),
            joinedload(Penawaran.syarat_bayar),
            joinedload(Penawaran.creator),
            joinedload(Penawaran.details).joinedload(PenawaranDetail.barang),
            joinedload(Penawaran.details).joinedload(PenawaranDetail.satuan),
            joinedload(Penawaran.biaya_tambahan),
            # Update #032 — repeat order counter
            selectinload(Penawaran.sales_orders),
            # Update #086 — junction so_links (SO pemakai hasil merge penawaran)
            selectinload(Penawaran.so_links).joinedload(SalesOrderPenawaran.sales_order),
        )
        .filter(Penawaran.id == penawaran_id)
        .first()
    )


@atomic_accounting_write
def create_penawaran(
    db: Session,
    tanggal: datetime,
    pelanggan_id: UUID,
    details_data: list,
    biaya_data: list | None = None,
    syarat_bayar_id: UUID | None = None,
    alamat_pengiriman: str | None = None,
    keterangan: str | None = None,
    mata_uang: str = "IDR",
    diskon_global: Decimal | None = Decimal("0"),
    # === Update #066 — PPN & PPh23 opsional (mirror Purchase Order): flag
    # dari checkbox form; totals dihitung refresh_totals (totalPpn menambah,
    # totalPph23 memotong grand total). ===
    ppn: Decimal | None = None,
    ppn_applicable: bool | None = None,
    pph23: Decimal | None = None,
    pph23_applicable: bool | None = None,
    berlaku_hingga: date | None = None,
    customer_po_number: str | None = None,
    customer_code: str | None = None,
    created_by: UUID | None = None,
    # === Update #031 — No Quotation (user hanya input bulan & tahun) ===
    bulan: int | None = None,
    tahun: int | None = None,
) -> Penawaran:
    """Buat Penawaran baru beserta detail + biaya tambahan.

    - No Quotation otomatis "QUOT ASI/001/MJE/X/2026" (urut per pelanggan,
      reset tahunan; bulan/tahun dari input user, default tanggal dokumen).
    - Singkatan customer TERKUNCI dari master pelanggan (payload customer_code
      diabaikan — field di form read-only).
    - sub_total per baris = harga * qty − diskon nominal (Update #086)
    - Totals header via refresh_totals (pola identik create_sales_order).
    - Baris boleh item master (barang_id) ATAU item bebas (item_nama —
      tersimpan ke katalog penawaran, tidak menyentuh master data).
    - === Update #086 — TANPA jurnal/workflow; status langsung SELESAI
      (FINAL): bisa langsung direvisi / dibuatkan SO; perubahan isi lewat
      tombol Revisi. ===
    """
    try:
        biaya_data = biaya_data or []

        # Validasi pelanggan (mirror create_sales_order)
        pelanggan = db.query(Pelanggan).filter(Pelanggan.id == pelanggan_id).first()
        if not pelanggan:
            raise ValueError(f"Pelanggan dengan ID {pelanggan_id} tidak ditemukan")

        # Update #031 — singkatan LOCK dari master (payload diabaikan);
        # No. PO customer field dihapus dari form (param tetap diterima untuk
        # backward compat payload lama).
        customer_code = (getattr(pelanggan, "singkatan", None) or "").strip() or None
        customer_po_number = (customer_po_number or "").strip() or None

        # Update #031 — validasi & resolusi bulan/tahun nomor Quotation
        bulan_final, tahun_final = _validate_bulan_tahun(bulan, tahun, tanggal)

        # sub_total per baris + normalisasi baris (master / bebas)
        _normalize_details(details_data)
        for d in details_data:
            if not d.get("barang_id"):
                _normalize_free_item(d)

        # Generate No Quotation (urut per pelanggan, reset tahunan)
        no_penawaran = _generate_no_quotation(db, pelanggan, bulan_final, tahun_final)

        # Buat header
        penawaran = Penawaran(
            no_penawaran=no_penawaran,
            tanggal=tanggal,
            berlaku_hingga=berlaku_hingga,
            pelanggan_id=pelanggan_id,
            syarat_bayar_id=syarat_bayar_id,
            alamat_pengiriman=alamat_pengiriman,
            keterangan=keterangan,
            customer_po_number=customer_po_number,
            customer_code=customer_code,
            mata_uang=mata_uang,
            diskon_global=diskon_global,
            # === Update #066 — flag pajak (None → default kolom: PPN 11%
            # aktif, PPh23 nonaktif; frontend selalu mengirim nilai eksplisit
            # sesuai checkbox). ===
            ppn=ppn,
            ppn_applicable=ppn_applicable,
            pph23=pph23,
            pph23_applicable=pph23_applicable,
            # === Update #086 — langsung FINAL (SELESAI), bukan DRAFT: dokumen
            # dianggap selesai saat disusun; revisi lewat tombol Revisi. ===
            status="SELESAI",
            created_by=created_by,
        )
        db.add(penawaran)
        db.flush()

        # Buat detail (master / bebas) + upsert katalog utk item bebas
        for d in details_data:
            katalog_id = None
            if not d.get("barang_id"):
                katalog = _upsert_katalog(db, d["item_nama"], d.get("item_satuan"), safe_decimal(d.get("harga")))
                katalog_id = katalog.id
            db.add(PenawaranDetail(
                penawaran_id=penawaran.id,
                barang_id=d.get("barang_id") or None,
                katalog_id=katalog_id,
                item_nama=d.get("item_nama"),
                item_satuan=d.get("item_satuan"),
                satuan_id=d.get("satuan_id"),
                # === Update #093 — qty DESIMAL: safe_int → safe_decimal. ===
                qty=safe_decimal(d.get("qty")),
                harga=safe_decimal(d.get("harga")),
                diskon=safe_decimal(d.get("diskon")),
                sub_total=safe_decimal(d.get("sub_total")),
                keterangan=d.get("keterangan"),
            ))

        # Buat biaya tambahan
        for b in biaya_data:
            db.add(TransaksiBiaya(
                nama=b["nama"],
                jumlah=safe_decimal(b.get("jumlah")),
                penawaran_id=penawaran.id,
            ))

        # Totals — mirror alur create_sales_order (order_docs di refresh_totals)
        from app.services.document_totals import refresh_totals
        db.flush()
        refresh_totals(penawaran)

        db.commit()
        db.refresh(penawaran)
        logger.info(f"Penawaran created: {no_penawaran} | grand_total={penawaran.grand_total}")
        return penawaran

    except Exception as e:
        db.rollback()
        logger.error(f"Error creating Penawaran: {e}")
        raise


def _normalize_customer_code(customer_code: str | None) -> str | None:
    """Normalisasi + validasi singkatan customer (mirror create_sales_order):
    strip; tanpa karakter '/'; maksimal 20 karakter."""
    code = (customer_code or "").strip() or None
    if code:
        if "/" in code:
            raise ValueError("Singkatan customer tidak boleh mengandung karakter '/'")
        if len(code) > 20:
            raise ValueError("Singkatan customer maksimal 20 karakter")
    return code


@atomic_accounting_write
def update_penawaran(
    db: Session,
    db_obj: Penawaran,
    tanggal: datetime | None = None,
    berlaku_hingga: date | None = None,
    pelanggan_id: UUID | None = None,
    syarat_bayar_id: UUID | None = None,
    alamat_pengiriman: str | None = None,
    keterangan: str | None = None,
    customer_po_number: str | None = None,
    customer_code: str | None = None,
    mata_uang: str | None = None,
    diskon_global: Decimal | None = None,
    # === Update #066 — flag pajak bisa diubah saat edit (mirror PO). ===
    ppn: Decimal | None = None,
    ppn_applicable: bool | None = None,
    pph23: Decimal | None = None,
    pph23_applicable: bool | None = None,
    details: list | None = None,
    biaya_tambahan: list | None = None,
) -> Penawaran:
    """Update penawaran — hanya status DRAFT (DRAFT diedit langsung — #032).

    Full update: field header + (opsional) replace seluruh baris detail dan
    biaya tambahan (pola mirror update_penerimaan). Totals dihitung ulang
    via refresh_totals.

    Update #031:
    - No Quotation IMMUTABLE setelah create (bulan/tahun tidak diupdate).
    - Pelanggan TIDAK bisa diganti — singkatan adalah segmen nomor Quotation;
      ganti pelanggan = buat penawaran baru.
    - Singkatan customer_code dari payload diabaikan (terkunci master).
    """
    if db_obj.status != "DRAFT":
        raise ValueError(f"Penawaran dengan status {db_obj.status} tidak bisa diupdate")

    # Update #031 — pelanggan terkunci (segmen nomor Quotation)
    if pelanggan_id is not None and pelanggan_id != db_obj.pelanggan_id:
        raise ValueError(
            "Pelanggan tidak bisa diganti pada penawaran yang sudah dibuat — "
            "singkatan pelanggan adalah bagian dari No Quotation. Batalkan "
            "penawaran ini dan buat penawaran baru untuk pelanggan tersebut."
        )

    # Update ASAHI #003 — No. PO customer + singkatan (bisa di-clear dengan "")
    customer_code = _normalize_customer_code(customer_code)
    if customer_po_number is not None:
        db_obj.customer_po_number = (customer_po_number or "").strip() or None

    if tanggal is not None:
        db_obj.tanggal = tanggal
    if berlaku_hingga is not None:
        db_obj.berlaku_hingga = berlaku_hingga
    if syarat_bayar_id is not None:
        db_obj.syarat_bayar_id = syarat_bayar_id
    if alamat_pengiriman is not None:
        db_obj.alamat_pengiriman = alamat_pengiriman
    if keterangan is not None:
        db_obj.keterangan = keterangan
    if mata_uang is not None:
        db_obj.mata_uang = mata_uang
    if diskon_global is not None:
        db_obj.diskon_global = diskon_global
    # === Update #066 — flag pajak bisa diubah saat edit (mirror PO);
    # None = tidak berubah. ===
    if ppn is not None:
        db_obj.ppn = ppn
    if ppn_applicable is not None:
        db_obj.ppn_applicable = ppn_applicable
    if pph23 is not None:
        db_obj.pph23 = pph23
    if pph23_applicable is not None:
        db_obj.pph23_applicable = pph23_applicable

    # Replace detail (bila dikirim) — master / bebas + upsert katalog
    if details is not None:
        _normalize_details(details)
        for d in details:
            if not d.get("barang_id"):
                _normalize_free_item(d)
        db_obj.details.clear()
        db.flush()
        for d in details:
            katalog_id = None
            if not d.get("barang_id"):
                katalog = _upsert_katalog(db, d["item_nama"], d.get("item_satuan"), safe_decimal(d.get("harga")))
                katalog_id = katalog.id
            db_obj.details.append(PenawaranDetail(
                barang_id=d.get("barang_id") or None,
                katalog_id=katalog_id,
                item_nama=d.get("item_nama"),
                item_satuan=d.get("item_satuan"),
                satuan_id=d.get("satuan_id"),
                # === Update #093 — qty DESIMAL: safe_int → safe_decimal. ===
                qty=safe_decimal(d.get("qty")),
                harga=safe_decimal(d.get("harga")),
                diskon=safe_decimal(d.get("diskon")),
                sub_total=safe_decimal(d.get("sub_total")),
                keterangan=d.get("keterangan"),
            ))
        db.flush()

    # Replace biaya tambahan (bila dikirim)
    if biaya_tambahan is not None:
        db_obj.biaya_tambahan.clear()
        db.flush()
        for b in biaya_tambahan:
            db_obj.biaya_tambahan.append(TransaksiBiaya(
                nama=b["nama"],
                jumlah=safe_decimal(b.get("jumlah")),
            ))
        db.flush()

    # Hitung ulang totals (mirror update SO/invoice)
    from app.services.document_totals import refresh_totals
    refresh_totals(db_obj)

    db.add(db_obj)
    db.commit()
    db.refresh(db_obj)
    return db_obj


@atomic_accounting_write
def convert_to_so(db: Session, penawaran_id: UUID, user):
    """Konversi Penawaran menjadi Sales Order (Update #3, revisi #031/#032).

    - Guard: hanya penawaran berstatus DRAFT / DIPROSES / SELESAI.
      Update #032 — REPEAT ORDER: penawaran SELESAI tetap bisa dikonversi
      LAGI (SO baru dengan nomor SO sendiri); penawaran tidak "hangus".
      DIREVISI (sudah digantikan revisi lebih baru) dan DIBATALKAN ditolak.
    - === Update #094 — SO dibuat lewat create_sales_order dan BERHENTI DI
      DRAFT (paritas jalur form; finalisasi otomatis direct_complete #031
      dihapus). User memfinalisasi lewat POST /sales-order/{id}/finalize
      (tombol "Finalisasi" di daftar SO). ===
    - Copy: tanggal = now, pelanggan, syarat_bayar, alamat_pengiriman,
      keterangan = "Dari Penawaran {no}" (+ keterangan lama), diskon_global,
      details (harga/qty/diskon/satuan), biaya_tambahan.
      Update #042 — PPN tidak lagi dibawa (SO & penawaran tanpa PPN; pajak
      dihitung di invoice).
    - Update #032 — item BEBAS diteruskan ke SO SEBAGAI ITEM BEBAS
      (barang_id=None + item_nama/item_satuan — TIDAK dibuatkan di master
      barang; tidak menyentuh gudang. Bisa difakturkan, tidak bisa dikirim).
    - SO di-link ke penawaran sumber (penawaran_id) untuk counter repeat
      order; status penawaran DRAFT → SELESAI saat PERTAMA dipakai (SELESAI
      tetap SELESAI pada pemakaian berikutnya).

    Update #033 — FRONTEND kini memakai JALUR FORM untuk "Buat SO" dari
    daftar penawaran (form SO terisi otomatis dari penawaran → user mengatur
    Pembayaran Termin beberapa kali bayar SEBELUM menyimpan; sebelumnya tombol
    ini memanggil endpoint langsung → SO final tanpa termin, "sekali bayar
    grand total"). Endpoint to-sales-order TETAP tersedia (kompatibilitas API
    — hasil sama; termin tetap tidak bisa diatur lewat endpoint ini). Kenaikan
    status penawaran kini juga ditangani di create_sales_order (jalur form).
    """
    # === Update #094 — import workflow_service tidak diperlukan lagi di sini
    # (finalisasi SO kini lewat endpoint /sales-order/{id}/finalize). ===
    from app.services import penjualan_service

    penawaran = get_penawaran_by_id(db, penawaran_id)
    if penawaran is None:
        raise ValueError(f"Penawaran dengan ID {penawaran_id} tidak ditemukan")
    if penawaran.status not in ("DRAFT", "DIPROSES", "SELESAI"):
        raise ValueError(
            f"Penawaran dengan status {penawaran.status} tidak bisa dipakai "
            f"membuat Sales Order"
            + (
                " — sudah digantikan revisi lebih baru"
                if penawaran.status == "DIREVISI"
                else ""
            )
        )
    if not penawaran.details:
        raise ValueError("Penawaran tidak memiliki baris detail")

    keterangan = f"Dari Penawaran {penawaran.no_penawaran}"
    # === Update #087 — label "Rev. N" = revisi_ke − 1 (revisi pertama tampil
    # "Rev. 1"); dokumen asal (revisi_ke=1) tanpa label. ===
    if penawaran.revisi_ke and penawaran.revisi_ke > 1:
        keterangan += f" Rev. {penawaran.revisi_ke - 1}"
    if penawaran.keterangan:
        keterangan = f"{keterangan} — {penawaran.keterangan}"

    details_data = []
    for d in penawaran.details:
        # Update #032 — item bebas diteruskan APA ADANYA (tanpa master barang):
        # barang_id None + item_nama/item_satuan dari baris penawaran.
        details_data.append(
            {
                "barang_id": d.barang_id,
                "item_nama": d.item_nama,
                "item_satuan": d.item_satuan,
                "satuan_id": d.satuan_id,
                "qty": d.qty,
                "harga": d.harga,
                "diskon": d.diskon if d.diskon is not None else Decimal("0"),
                "sub_total": d.sub_total,
            }
        )
    biaya_data = [
        {"nama": b.nama, "jumlah": b.jumlah}
        for b in penawaran.biaya_tambahan
    ]

    so = penjualan_service.create_sales_order(
        db=db,
        tanggal=datetime.now(UTC),
        pelanggan_id=penawaran.pelanggan_id,
        details_data=details_data,
        biaya_data=biaya_data,
        syarat_bayar_id=penawaran.syarat_bayar_id,
        alamat_pengiriman=penawaran.alamat_pengiriman,
        keterangan=keterangan,
        diskon_global=penawaran.diskon_global,
        # Update ASAHI #003 — No. PO customer + singkatan dibawa ke SO
        # (Update #031: singkatan tetap snapshot master saat penawaran dibuat;
        # form penawaran tidak lagi punya field No. PO — nilai umumnya kosong).
        customer_po_number=penawaran.customer_po_number,
        customer_code=penawaran.customer_code,
        created_by=getattr(user, "id", None) or penawaran.created_by,
        currency=penawaran.mata_uang,
        # Update #032 — link sumber (repeat order counter + integrasi list).
        penawaran_id=penawaran.id,
    )

    # === Update #094 — finalisasi otomatis SO (direct_complete #031/#071)
    # DIHAPUS: SO hasil konversi berhenti di DRAFT, sama seperti jalur form.
    # User memfinalisasi lewat POST /sales-order/{id}/finalize (tombol
    # "Finalisasi" di daftar SO) bila sudah yakin. ===

    # Update #032 — status: DRAFT → SELESAI saat PERTAMA dipakai; SELESAI
    # tetap SELESAI (repeat order — pemakaian berikutnya tidak mengubah apa pun).
    if penawaran.status in ("DRAFT", "DIPROSES"):
        penawaran.status = "SELESAI"
        db.add(penawaran)
    db.commit()
    db.refresh(so)
    logger.info(
        f"Penawaran {penawaran.no_penawaran}"
        # === Update #087 — label tampilan "Rev. N" = revisi_ke − 1. ===
        + (f" Rev. {penawaran.revisi_ke - 1}" if (penawaran.revisi_ke or 1) > 1 else "")
        + f" converted to SalesOrder {so.no_pesanan} (DRAFT — menunggu finalisasi #094)"
    )
    return so


# ═══════════════════════════════════════════════════════════════════════════
# Update #032 — REVISI PENAWARAN + DROPDOWN UNTUK FORM SO
# ═══════════════════════════════════════════════════════════════════════════


@atomic_accounting_write
def create_revisi(
    db: Session,
    penawaran_id: UUID,
    user,
    # === Update #087 — PAYLOAD FORM REVISI (alur "simpan dulu baru terbit"):
    # frontend membuka form revisi ter-prefill dari dokumen asal (TANPA
    # memanggil API), user mengubah apa saja (tanggal, termin, item & nama
    # item, harga, diskon nominal, biaya, kartu pajak PPN/PPh23, diskon
    # global), lalu klik Simpan → payload dikirim ke endpoint ini → dokumen
    # revisi BARU terbit + dokumen asal terkunci (DIREVISI). Semua param
    # None = salin utuh dari dokumen asal (backward compatible pemanggilan
    # lama tanpa body). ===
    tanggal: datetime | None = None,
    berlaku_hingga: date | None = None,
    syarat_bayar_id: UUID | None = None,
    alamat_pengiriman: str | None = None,
    keterangan: str | None = None,
    mata_uang: str | None = None,
    diskon_global: Decimal | None = None,
    ppn: Decimal | None = None,
    ppn_applicable: bool | None = None,
    pph23: Decimal | None = None,
    pph23_applicable: bool | None = None,
    details_data: list | None = None,
    biaya_data: list | None = None,
) -> Penawaran:
    """Buat dokumen REVISI penawaran — Update #032/#086, alur #087.

    Penawaran SELESAI (final) direvisi menjadi dokumen BARU:
    - no_penawaran SAMA (nomor tidak berubah — revisi_ke+1; tampil
      "Rev. N" dengan N = revisi_ke − 1 → revisi PERTAMA tampil
      "Rev. 1" — Update #087).
    - Semua header + detail (barang master & item bebas) + biaya tambahan
      diambil dari PAYLOAD (form revisi #087 — prefill dokumen asal, user
      bebas mengubah; kartu pajak PPN/PPh23 & diskon nominal ikut payload)
      atau — bila payload kosong — disalin utuh dari dokumen asal (legacy).
      Status hasil === Update #086 — SELESAI (final) sama seperti penawaran
      baru, langsung bisa direvisi lagi / dibuatkan SO === (pelanggan &
      No Quotation tetap terkunci — bagian dari nomor).
    - Totals SELALU dihitung ulang via document_totals.refresh_totals
      (payload bisa mengubah diskon/pajak; jalur salin-utuh menghasilkan
      nilai yang sama).
    - Dokumen ASAL berubah jadi DIREVISI: terkunci (tidak bisa dipakai buat
      SO / diedit / direvisi lagi) — jejak harga lama tetap utuh untuk audit.
    - SO-SO yang sudah dibuat dari dokumen asal TIDAK berubah (mereka memakai
      snapshot data saat konversi; link penawaran_id tetap menunjuk asal).

    Guard: hanya status SELESAI. DRAFT (legacy pra-#086) cukup diedit
    langsung; DIREVISI/DIBATALKAN tidak bisa direvisi.
    """
    penawaran = get_penawaran_by_id(db, penawaran_id)
    if penawaran is None:
        raise ValueError(f"Penawaran dengan ID {penawaran_id} tidak ditemukan")
    if penawaran.status != "SELESAI":
        raise ValueError(
            f"Penawaran dengan status {penawaran.status} tidak bisa direvisi"
            + (
                " — dokumen DRAFT cukup diedit langsung (tombol Edit)"
                if penawaran.status == "DRAFT"
                else " — hanya penawaran berstatus SELESAI yang bisa direvisi"
            )
        )

    revisi_ke = (penawaran.revisi_ke or 1) + 1
    # Update #087 — payload detail terisi → gunakan; kosong → salin-utuh asal.
    use_payload = details_data is not None or biaya_data is not None

    baru = Penawaran(
        no_penawaran=penawaran.no_penawaran,
        revisi_ke=revisi_ke,
        # === Update #087 — tanggal revisi: dari payload form; tanpa payload
        # dokumen revisi terbit HARI INI (bukan tanggal asal — revisi adalah
        # penerbitan ulang penawaran). ===
        tanggal=tanggal if tanggal is not None else datetime.now(UTC),
        berlaku_hingga=berlaku_hingga if berlaku_hingga is not None else penawaran.berlaku_hingga,
        pelanggan_id=penawaran.pelanggan_id,
        syarat_bayar_id=syarat_bayar_id if syarat_bayar_id is not None else penawaran.syarat_bayar_id,
        alamat_pengiriman=alamat_pengiriman if alamat_pengiriman is not None else penawaran.alamat_pengiriman,
        keterangan=keterangan if keterangan is not None else penawaran.keterangan,
        customer_po_number=penawaran.customer_po_number,
        customer_code=penawaran.customer_code,
        mata_uang=(mata_uang or penawaran.mata_uang or "IDR"),
        # === Update #087 — payload form revisi: None = salin nilai asal
        # (kartu pajak PPN/PPh23 prefill sesuai dokumen asal — checkbox di
        # form revisi aktif, bisa diubah bebas sebelum Simpan). ===
        diskon_global=diskon_global if diskon_global is not None else penawaran.diskon_global,
        ppn=ppn if ppn is not None else penawaran.ppn,
        ppn_applicable=ppn_applicable if ppn_applicable is not None else penawaran.ppn_applicable,
        pph23=pph23 if pph23 is not None else penawaran.pph23,
        pph23_applicable=pph23_applicable if pph23_applicable is not None else penawaran.pph23_applicable,
        # === Update #086 — hasil revisi juga langsung FINAL (mirror create). ===
        status="SELESAI",
        created_by=getattr(user, "id", None) or penawaran.created_by,
    )
    db.add(baru)
    db.flush()

    if use_payload:
        # === Update #087 — baris dari FORM revisi (normalisasi + upsert
        # katalog utk item bebas — mirror create_penawaran). ===
        details_data = details_data or []
        biaya_data = biaya_data or []
        _normalize_details(details_data)
        for d in details_data:
            if not d.get("barang_id"):
                _normalize_free_item(d)
        for d in details_data:
            katalog_id = None
            if not d.get("barang_id"):
                katalog = _upsert_katalog(db, d["item_nama"], d.get("item_satuan"), safe_decimal(d.get("harga")))
                katalog_id = katalog.id
            db.add(PenawaranDetail(
                penawaran_id=baru.id,
                barang_id=d.get("barang_id") or None,
                katalog_id=katalog_id,
                item_nama=d.get("item_nama"),
                item_satuan=d.get("item_satuan"),
                satuan_id=d.get("satuan_id"),
                # === Update #093 — qty DESIMAL: safe_int → safe_decimal. ===
                qty=safe_decimal(d.get("qty")),
                harga=safe_decimal(d.get("harga")),
                diskon=safe_decimal(d.get("diskon")),
                sub_total=safe_decimal(d.get("sub_total")),
                keterangan=d.get("keterangan"),
            ))
        for b in biaya_data:
            db.add(TransaksiBiaya(
                nama=b["nama"],
                jumlah=safe_decimal(b.get("jumlah")),
                penawaran_id=baru.id,
            ))
    else:
        # Salin baris detail (barang master & item bebas apa adanya — link
        # katalog tetap dibawa supaya saran katalog tetap relevan).
        for d in penawaran.details:
            db.add(PenawaranDetail(
                penawaran_id=baru.id,
                barang_id=d.barang_id,
                katalog_id=d.katalog_id,
                item_nama=d.item_nama,
                item_satuan=d.item_satuan,
                satuan_id=d.satuan_id,
                qty=d.qty,
                harga=d.harga,
                diskon=d.diskon,
                sub_total=d.sub_total,
                keterangan=d.keterangan,
            ))

        # Salin biaya tambahan
        for b in penawaran.biaya_tambahan:
            db.add(TransaksiBiaya(
                penawaran_id=baru.id,
                nama=b.nama,
                jumlah=b.jumlah,
            ))

    # Dokumen asal terkunci sebagai DIREVISI
    penawaran.status = "DIREVISI"
    db.add(penawaran)

    # === Update #087 — totals SELALU dihitung ulang (payload revisi bisa
    # mengubah diskon/pajak/item; jalur salin-utuh menghasilkan nilai sama). ===
    from app.services.document_totals import refresh_totals
    db.flush()
    refresh_totals(baru)

    db.commit()
    db.refresh(baru)
    logger.info(
        # === Update #087 — label tampilan "Rev. N" = revisi_ke − 1. ===
        f"Penawaran {penawaran.no_penawaran} direvisi → Rev. {revisi_ke - 1} "
        f"(dokumen lama {penawaran.id} → DIREVISI)"
    )
    return baru


def get_penawaran_untuk_so(
    db: Session,
    search: str | None = None,
    limit: int = 200,
) -> list[Penawaran]:
    """Daftar penawaran yang bisa dipilih di form Sales Order — Update #032.

    Hanya status DRAFT / SELESAI (SELESAI tetap ditawarkan — repeat order).
    DIREVISI & DIBATALKAN tidak muncul. Diurutkan terbaru dulu.
    Update #086: muat so_links (junction) supaya filter "sudah terpakai"
    (#077) memperhitungkan pemakaian via merge penawaran.
    """
    query = (
        db.query(Penawaran)
        .options(
            joinedload(Penawaran.pelanggan),
            selectinload(Penawaran.sales_orders),
            # Update #086 — junction so_links (SO pemakai hasil merge)
            selectinload(Penawaran.so_links).joinedload(SalesOrderPenawaran.sales_order),
            selectinload(Penawaran.details),
        )
        .filter(Penawaran.status.in_(("DRAFT", "SELESAI")))
    )
    if search:
        pattern = f"%{search.strip()}%"
        query = (
            query.outerjoin(Pelanggan, Pelanggan.id == Penawaran.pelanggan_id)
            .filter(Penawaran.no_penawaran.ilike(pattern) | Pelanggan.nama.ilike(pattern))
        )
    return query.order_by(Penawaran.created_at.desc()).limit(max(1, min(limit, 500))).all()
