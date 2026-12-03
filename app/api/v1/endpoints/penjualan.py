"""
Penjualan Endpoints.
SalesOrder, SalesInvoice, SalesRetur, PengirimanBarang.
"""

from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import case as sa_case, or_ as sa_or
from decimal import Decimal

from app.api.deps import get_current_db, get_current_user
from app.models.master.pengguna import Pengguna
from app.models.master.pelanggan import Pelanggan
from app.models.transaksi.penjualan.sales_order import SalesOrder, StatusPenjualan
from app.models.transaksi.penjualan.sales_invoice import SalesInvoice
from app.models.transaksi.penjualan.pengiriman_barang import PengirimanBarang
from app.models.detail.sales_invoice_detail import SalesInvoiceDetail
from app.models.detail.pengiriman_barang_detail import PengirimanBarangDetail
# === Update #077 — dipakai filter sisa live pada /sales-order/tersedia ===
from app.models.detail.sales_order_detail import SalesOrderDetail
# === Update #063 — model untuk endpoint "tersedia" retur & tukar faktur. ===
from app.models.detail.sales_retur_detail import SalesReturDetail
from app.models.transaksi.penjualan.sales_retur import SalesRetur
from app.models.transaksi.penjualan.tukar_faktur import TukarFaktur
from app.models.transaksi.jurnal import JurnalUmum, RefModule
from sqlalchemy import func as sa_func
from app.schemas.base import PaginatedResponse
from app.schemas.penjualan import (
    SalesOrderCreate, SalesOrderUpdate, SalesOrderResponse,
    SalesInvoiceCreate, SalesInvoiceUpdate, SalesInvoiceResponse,
    SalesReturCreate, SalesReturUpdate, SalesReturResponse,
    PengirimanBarangCreate, PengirimanBarangUpdate, PengirimanBarangResponse,
    SalesOrderSisaResponse,
    PengirimanSisaResponse,
    PenawaranCreate, PenawaranUpdate, PenawaranResponse,
    # === Update #087 — payload form revisi penawaran (simpan dulu baru terbit) ===
    PenawaranRevisiCreate,
    # === Update #031 — No Quotation + katalog item + termin SO ===
    PenawaranKatalogItemResponse,
    NomorQuotationPreviewResponse,
    SoTerminResponse,
    SoTerminOpenItem,
    # === Update #032 — dropdown penawaran utk form SO ===
    PenawaranUntukSoItem,
    TerimaPembayaranTerminRequest,
)
# Update #031 — response penerimaan termin SO (mirror kas_bank endpoint).
from app.schemas.kas_bank import PenerimaanKasResponse
from app.schemas.tukar_faktur import (
    TukarFakturCreate, TukarFakturUpdate, TukarFakturResponse,
)
from app.services import penjualan_service as svc
from app.services import penawaran_service
from app.services import tukar_faktur_service
from app.services import workflow_service
from app.services.cancel_document_service import cancel_document
from app.services.sales_validation import (
    get_qty_delivered_so_far,
    get_qty_invoiced_for_so_detail,
    get_qty_invoiced_so_far,
    get_qty_invoiced_effective_for_do_detail,
)
from app.schemas.workflow import HardDeleteRequest


def _service_kwargs(fn, data: dict) -> dict:
    """Saring field payload agar hanya parameter yang diterima service yang diteruskan.

    Mencegah HTTP 500 (TypeError) ketika schema menerima field yang tidak
    didukung signature service. Field tak didukung di-drop di sini —
    === Update #095: ``customer_po_*``/``currency`` pada PUT sales-order
    kini TIDAK lagi hilang diam-diam; keduanya ditangani eksplisit oleh
    endpoint ``update_sales_order`` setelah service update sukses. ===
    """
    import inspect
    params = inspect.signature(fn).parameters
    return {k: v for k, v in data.items() if k in params}

router = APIRouter()


# ==========================================
# SALES ORDER
# ==========================================

# === Update #031 — termin pembayaran SO (dideklarasikan SEBELUM route
# /sales-order/{so_id} supaya path literal tidak tertelan param UUID) ===


@router.get("/sales-order/termin-open", response_model=list[SoTerminOpenItem])
def get_sales_order_termin_open(
    search: str | None = Query(None, description="Cari no pesanan / nama pelanggan"),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """SO yang masih punya termin BELUM dibayar — pilihan di form Penerimaan.

    Satu SO bisa dipanggil berkali-kali untuk pembayaran (tiap penerimaan
    membayar SATU termin — Update #031).
    """
    try:
        return svc.get_open_termin_sos(db, search=search, limit=limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/sales-order/tersedia")
def get_sales_order_tersedia(
    untuk: str = Query("pengiriman", description="Tujuan tarik data: 'pengiriman' (sisa qty kirim) atau 'invoice' (sisa nilai tagih)"),
    search: str | None = Query(None, description="Cari no pesanan"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #047 — SO yang MASIH PUNYA SISA untuk narik data. ===

    Dipakai dropdown "Sales Order" di form Pengiriman (DO) dan Invoice
    Penjualan. Dokumen yang sudah TERPAKAI PENUH tidak ditawarkan lagi
    (permintaan user: "yang sudah terpakai sebelumnya jangan ditampilkan
    lagi — status harus akurat biar tidak terpanggil lagi"):

    - untuk=pengiriman : SO non-DIBATALKAN yang masih ada baris belum
      terkirim penuh. === Update #077 — kini dihitung LANGSUNG dari Σ qty
      pengiriman DIPROSES/SELESAI per baris SO (paritas endpoint /sisa &
      validasi over-delivery), bukan lagi mengandalkan kolom
      fulfillment_status: SO lama (kolom NULL) / SO ber-DO DIPROSES yang
      seluruh barisnya sudah terkirim kini benar-benar hilang dari
      dropdown (permintaan user: "yang sudah terpakai jangan tampil").
      CLOSED (penutupan manual) tetap disembunyikan. ===
    - untuk=invoice    : SO non-DIBATALKAN yang masih punya SISA NILAI
      tagih = grand_total − Σ nilai-tagih invoice non-batal > 0.005
      (nilai-tagih = dp_pelunasan bila > 0, selain itu sub_total —
      paritas _so_sisa_nilai #042). Set-based (satu query agregat).

    Response ringan {id, noPesanan, pelangganId, sisaNilai} — tanpa detail
    baris. Form tetap menarik sisa per baris lewat /sales-order/{id}/sisa.

    === Update #065 — sisaNilai (untuk=invoice): sisa tagihan NILAI SO yang
    masih bisa difakturkan = grand_total − Σ nilai-tagih invoice non-batal.
    Dipakai dropdown SO di form Invoice untuk menampilkan "sisa Rp …" per
    opsi — memperjelas permintaan user: SO boleh difakturkan BERKALI-KALI
    (sebagian); SO tetap tampil selama sisa nilai > 0 (belum lunas) dan
    hilang setelah nilainya tertagih penuh (visibility #047 tidak berubah,
    kini ditambah info sisanya). Field opsional — konsumen lama aman.
    Untuk mode pengiriman sisaNilai = null.

    === Update #068 — SO DRAFT tidak ditawarkan lagi (semua mode). === Update
    #094 — SO kini memang disimpan DRAFT dulu (draft-first) dan menunggu
    tombol "Finalisasi" (POST /sales-order/{id}/finalize) — selama belum
    final, datanya belum layak ditarik ke Pengiriman/Invoice (filter ini
    justru kini menjadi guard utama alur draft-first). SO yang sedang dipakai
    form edit tetap tampil lewat pola re-insert existing di FE. Paritas
    /pembelian/purchase-order/tersedia #068. ===
    """
    base = db.query(SalesOrder.id, SalesOrder.no_pesanan, SalesOrder.pelanggan_id, SalesOrder.grand_total).filter(
        SalesOrder.status.notin_([StatusPenjualan.DIBATALKAN, StatusPenjualan.DRAFT])
    )
    if search:
        base = base.filter(SalesOrder.no_pesanan.ilike(f"%{search}%"))

    if untuk == "invoice":
        # === Update #068 — nilai-tagih = (dp_pelunasan bila > 0, selain itu
        # sub_total) + total_biaya_tambahan — paritas _invoice_billed
        # (biaya tambahan SO kini ikut difakturkan sebagai baris biaya
        # invoice; tanpa ini SO ber-biaya tidak pernah "tertagih penuh"). ===
        billed_sq = (
            db.query(
                SalesInvoice.sales_order_id.label("so_id"),
                sa_func.coalesce(
                    sa_func.sum(
                        sa_case(
                            (SalesInvoice.dp_pelunasan > 0, SalesInvoice.dp_pelunasan),
                            else_=SalesInvoice.sub_total,
                        )
                        + sa_func.coalesce(SalesInvoice.total_biaya_tambahan, 0)
                    ),
                    0,
                ).label("billed"),
            )
            .filter(
                SalesInvoice.status != StatusPenjualan.DIBATALKAN,
                SalesInvoice.sales_order_id.isnot(None),
            )
            .group_by(SalesInvoice.sales_order_id)
            .subquery()
        )
        rows = (
            base.with_entities(
                SalesOrder.id,
                SalesOrder.no_pesanan,
                SalesOrder.pelanggan_id,
                SalesOrder.grand_total,
                sa_func.coalesce(billed_sq.c.billed, 0).label("billed"),
            )
            .outerjoin(billed_sq, billed_sq.c.so_id == SalesOrder.id)
            .filter(SalesOrder.grand_total - sa_func.coalesce(billed_sq.c.billed, 0) > Decimal("0.005"))
            .order_by(SalesOrder.created_at.desc())
            .limit(limit)
            .all()
        )
        # === Update #065 — sisa nilai per SO (float ≥ 0) untuk label dropdown:
        # SO tampil selama sisa > 0 (belum lunas); hilang setelah tertagih penuh. ===
        return [
            {
                "id": r.id,
                "noPesanan": r.no_pesanan,
                "pelangganId": r.pelanggan_id,
                "sisaNilai": float(max((r.grand_total or Decimal("0")) - (r.billed or Decimal("0")), Decimal("0"))),
            }
            for r in rows
        ]
    else:
        # pengiriman — masih ada baris yang belum terkirim penuh.
        # === Update #077 — sisa dihitung LANGSUNG dari pengiriman berstatus
        # DIPROSES/SELESAI (paritas /sales-order/{id}/sisa + validasi
        # over-delivery), bukan lagi mengandalkan kolom fulfillment_status
        # saja. Alasan: (1) SO lama yang kolomnya NULL selalu dianggap
        # "masih terbuka" sehingga SO yang sudah 100% terkirim tetap muncul
        # di dropdown form DO; (2) DO yang masih DIPROSES (finalisasi gagal)
        # mengurangi sisa kirim tetapi TIDAK menaikkan fulfillment_status
        # (perhitungan kolom hanya membaca DO SELESAI) — SO tampil padahal
        # semua barisnya sudah terkirim. Kini: SO tampil bila ADA baris
        # dengan qty − Σ terkirim > 0; CLOSED (penutupan manual) tetap
        # disembunyikan. Mirror pola set-based /pembelian/purchase-order/
        # tersedia #063. ===
        terkirim_sq = (
            db.query(
                PengirimanBarangDetail.sales_order_detail_id.label("sod_id"),
                sa_func.coalesce(sa_func.sum(PengirimanBarangDetail.qty), 0).label("terkirim"),
            )
            .join(PengirimanBarang, PengirimanBarangDetail.pengiriman_id == PengirimanBarang.id)
            .filter(PengirimanBarang.status.in_([StatusPenjualan.DIPROSES, StatusPenjualan.SELESAI]))
            .group_by(PengirimanBarangDetail.sales_order_detail_id)
            .subquery()
        )
        sisa_exists = (
            db.query(SalesOrderDetail.id)
            .outerjoin(terkirim_sq, terkirim_sq.c.sod_id == SalesOrderDetail.id)
            .filter(
                SalesOrderDetail.sales_order_id == SalesOrder.id,
                SalesOrderDetail.qty - sa_func.coalesce(terkirim_sq.c.terkirim, 0) > 0,
            )
            .exists()
        )
        rows = (
            base.filter(
                sa_or(
                    SalesOrder.fulfillment_status.is_(None),
                    SalesOrder.fulfillment_status != "CLOSED",
                ),
                sisa_exists,
            )
            .order_by(SalesOrder.created_at.desc())
            .limit(limit)
            .all()
        )

    # === Update #065 — mode pengiriman: tanpa info sisa nilai (null). ===
    return [
        {"id": r.id, "noPesanan": r.no_pesanan, "pelangganId": r.pelanggan_id, "sisaNilai": None}
        for r in rows
    ]


@router.get("/sales-order", response_model=PaginatedResponse[SalesOrderResponse])
def get_sales_order_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Cari berdasarkan no pesanan, keterangan"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status"),
    pelanggan_id: Optional[UUID] = Query(None, description="Filter pelanggan"),
    tanggal_from: Optional[date] = Query(None, description="Filter tanggal mulai"),
    tanggal_to: Optional[date] = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Sales Order dengan filter dan pagination."""
    data, total = svc.get_sales_order_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/sales-order", response_model=SalesOrderResponse, status_code=status.HTTP_201_CREATED)
def create_sales_order(
    data_in: SalesOrderCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Sales Order baru.

    === Update #094 — SO TIDAK LAGI AUTO-FINALISASI saat dibuat (mirror PO
    #076). SO berhenti di DRAFT; user memfinalisasi lewat tombol
    "Finalisasi" (POST /sales-order/{id}/finalize) setelah yakin. Selama
    DRAFT, SO bisa diedit berkali-kali dan tidak ditawarkan di dropdown
    Pengiriman/Invoice (guard #068). Pembayaran termin (baris nominal)
    opsional (fitur termin sendiri sudah dihapus #040). ===
    """
    try:
        details_data = [d.model_dump() for d in data_in.details]
        biaya_data = [b.model_dump() for b in data_in.biaya_tambahan]
        obj = svc.create_sales_order(
            db=db,
            tanggal=data_in.tanggal,
            pelanggan_id=data_in.pelanggan_id,
            details_data=details_data,
            biaya_data=biaya_data,
            syarat_bayar_id=data_in.syarat_bayar_id,
            # Update ASAHI (revisi SO): ekspedisi/penjual dihapus;
            # customer_code = singkatan customer → segmen nomor "SO ASI/TBI/2026/001".
            customer_code=data_in.customer_code,
            tanggal_pengiriman=data_in.tanggal_pengiriman,
            alamat_pengiriman=data_in.alamat_pengiriman,
            diskon_global=data_in.diskon_global,
            keterangan=data_in.keterangan,
            auto_post_jurnal=False,
            created_by=current_user.id,
            customer_po_number=data_in.customer_po_number,
            customer_po_date=data_in.customer_po_date,
            currency=data_in.currency,
            # === Update #042 — PPN dihapus dari SO (resolve/pass ppn dihapus;
            # pajak hanya dihitung di INVOICE). ===
            # === Update #031 — Pembayaran Termin (baris nominal) ===
            pembayaran_termin=list(data_in.pembayaran_termin or []),
            # === Update #032 — link penawaran sumber ("Pilih Penawaran" di
            # form SO; repeat order — satu penawaran boleh dipakai banyak SO) ===
            penawaran_id=data_in.penawaran_id,
            # === Update #086 — BEBERAPA penawaran sumber (merge 2 penawaran
            # → 1 SO): daftar lengkap sumber; status seluruh penawaran
            # dinaikkan & junction dibuat per sumber. ===
            penawaran_ids=list(data_in.penawaran_ids or []),
        )
        # === Update #094 — finalisasi otomatis (direct_complete #031/#071)
        # DIHAPUS: SO tersimpan sebagai DRAFT. Finalisasi = langkah eksplisit
        # user lewat POST /sales-order/{id}/finalize (mengikuti konfigurasi
        # persetujuan bila suatu saat diaktifkan). ===
        db.refresh(obj)
        return obj
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sales-order/{so_id}", response_model=SalesOrderResponse)
def get_sales_order_detail(
    so_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Sales Order."""
    item = svc.get_sales_order_by_id(db, so_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Order tidak ditemukan")
    return item


@router.get("/sales-order/{so_id}/sisa", response_model=SalesOrderSisaResponse)
def get_sales_order_sisa(
    so_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Sisa qty per baris Sales Order (fitur tarik data — Update #3).

    - qtyTerkirim = SUM qty pengiriman berstatus DIPROSES/SELESAI untuk baris
      SO tersebut (mirror sales_validation.get_qty_delivered_so_far).
    - qtyTerfaktur = QTY EFEKTIF invoice berstatus DIPROSES/SELESAI lewat dua
      jalur link: sales_order_detail_id langsung ATAU delivery_detail_id dari
      pengiriman baris SO tersebut (Update #042 — Σ sub_total/harga bila
      harga > 0, supaya invoice DP parsial tidak menghabiskan sisa qty).
    - sisaKirim = qtyPesanan - qtyTerkirim (min 0);
      sisaFaktur = qtyPesanan - qtyTerfaktur (min 0).
    - Update #032: baris ITEM BEBAS (barang_id None) ikut keluar dengan
      is_bebas=True — tidak bisa dikirim (UI pengiriman menyembunyikan)
      tapi bisa difakturkan (sisaFaktur dihitung normal via link detail).
    - Update #042: sisaNilai = sisa tagihan NILAI SO = max(0, grand_total −
      Σ nilai-tagih invoice non-DIBATALKAN; nilai-tagih = dp_pelunasan bila
      > 0 selain itu sub_total) — patokan DP/Pelunasan invoice berikutnya.
      Field dp per baris dihapus (DP/Pelunasan kini header invoice).
    """
    so = svc.get_sales_order_by_id(db, so_id)
    if not so:
        raise HTTPException(status_code=404, detail="Sales Order tidak ditemukan")

    details = []
    for d in so.details:
        qty_terkirim = get_qty_delivered_so_far(db, d.id)
        qty_terfaktur = get_qty_invoiced_for_so_detail(db, d.id)
        is_bebas = d.barang_id is None
        details.append({
            "sales_order_detail_id": d.id,
            "barang_id": d.barang_id,
            "item_nama": d.item_nama,
            "item_satuan": d.item_satuan,
            "is_bebas": is_bebas,
            "kode_barang": d.barang.kode if d.barang else None,
            # === Update #077 — nama baris PREFERENSI OVERRIDE item_nama
            # (nama item di SO boleh diedit saat menarik penawaran — bisa
            # beda dari nama master barang demi mengikuti penamaan PO
            # pelanggan); tanpa override → nama master. ===
            "nama_barang": (d.item_nama or (d.barang.nama if d.barang else None)),
            "satuan_id": d.satuan_id,
            "satuan_nama": (d.satuan.nama if d.satuan else d.item_satuan),
            "qty_pesanan": d.qty,
            "qty_terkirim": qty_terkirim,
            "qty_terfaktur": qty_terfaktur,
            "sisa_kirim": max(d.qty - qty_terkirim, 0),
            "sisa_faktur": max(d.qty - qty_terfaktur, 0),
            "harga": float(d.harga or 0),
            "diskon": float(d.diskon or 0),
        })

    # === Update #042 — sisa tagihan NILAI SO (J): default dp_pelunasan
    # invoice berikutnya & guard Σ nilai-tagih ≤ grand_total SO. ===
    sisa_nilai = svc._so_sisa_nilai(db, so_id)

    # === Update #068 — baris biaya tambahan SO ikut dikirim supaya form
    # Invoice bisa mem-prefill-nya (sebelumnya biaya SO TIDAK pernah ikut
    # difakturkan saat tarik data → Σ nilai-tagih invoice selalu kurang
    # sebesar total biaya → SO tidak pernah mencapai "tertagih penuh" dan
    # statusnya nyangkut di Diproses selamanya meski seluruh alur selesai).
    # Field opsional — konsumen lama aman. ===
    biaya_rows = [
        {"nama": b.nama, "nilai": float(b.jumlah or 0)}
        for b in (getattr(so, "biaya_tambahan", None) or [])
    ]

    return {
        "sales_order_id": so.id,
        "pelanggan_id": so.pelanggan_id,
        "syarat_bayar_id": so.syarat_bayar_id,
        "no_pesanan": so.no_pesanan,
        "alamat_pengiriman": so.alamat_pengiriman,
        "sisa_nilai": float(sisa_nilai),
        "details": details,
        # === Update #068 — biaya tambahan SO (prefill form Invoice). ===
        "biaya_tambahan": biaya_rows,
    }


@router.put("/sales-order/{so_id}", response_model=SalesOrderResponse)
def update_sales_order(
    so_id: UUID,
    data_in: SalesOrderUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update data Sales Order (header + opsional replace detail).

    === Update #077 — field ``details`` kini DIPROSES service (sebelumnya
    header-only dan details diabaikan diam-diam): mengganti seluruh baris
    barang bila belum ada DO/invoice yang menaut barisnya (mirror PUT
    purchase-order). ===

    === Update #095 — header Phase B (customer_po_number / customer_po_date /
    currency) kini benar-benar TERSIMPAN saat edit. Sebelumnya field ini
    diterima schema Pydantic tapi di-drop ``_service_kwargs`` karena signature
    ``svc.update_sales_order`` tidak memilikinya → perubahan No/Tgl PO
    pelanggan & mata uang "hilang" setelah simpan (response masih memuat
    nilai lama) → form FE memverifikasi round-trip dan memunculkan popup
    "server belum menyimpan perubahan pada: Customer PO Number".

    Ketiga field kini diterapkan endpoint SETELAH service update sukses —
    guard service (status dokumen, periode ditutup, dsb.) tetap jalan
    lebih dulu; bila service menolak, tidak ada yang berubah. Lalu commit +
    refresh supaya response memuat nilai baru (verifikasi FE lolos). ===
    """
    item = svc.get_sales_order_by_id(db, so_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Order tidak ditemukan")

    raw_update = data_in.model_dump(exclude_unset=True)
    update_data = _service_kwargs(svc.update_sales_order, raw_update)
    try:
        updated = svc.update_sales_order(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # === Update #095 — terapkan header Phase B yang di-drop _service_kwargs
    # (tidak ada di signature svc.update_sales_order). Hanya field yang
    # EKSPLISIT dikirim payload (exclude_unset) dan nilainya benar-benar
    # berbeda yang disentuh; string kosong/null dinormalkan ke NULL — mirror
    # perilaku create (FE mengirim null untuk isian kosong, bukan ""). ===
    phase_b_changes = {}
    if "customer_po_number" in raw_update:
        new_po = (raw_update["customer_po_number"] or "").strip() or None
        if (getattr(updated, "customer_po_number", None) or None) != new_po:
            phase_b_changes["customer_po_number"] = new_po
    if "customer_po_date" in raw_update:
        new_po_date = raw_update["customer_po_date"] or None
        if (getattr(updated, "customer_po_date", None) or None) != new_po_date:
            phase_b_changes["customer_po_date"] = new_po_date
    if "currency" in raw_update:
        new_currency = (raw_update["currency"] or "").strip() or None
        # Kolom currency non-NULL default 'IDR' — payload kosong/null
        # diabaikan (dropdown FE selalu punya nilai; mengosongkan mata
        # uang bukan operasi yang valid).
        if new_currency and (getattr(updated, "currency", None) or None) != new_currency:
            phase_b_changes["currency"] = new_currency
    if phase_b_changes:
        for field_name, field_value in phase_b_changes.items():
            setattr(updated, field_name, field_value)
        db.commit()
        db.refresh(updated)
    return updated


@router.post("/sales-order/{so_id}/finalize", response_model=SalesOrderResponse)
def finalize_sales_order(
    so_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #094 — Finalisasi Sales Order (DRAFT → final). ===

    SO kini berhenti di DRAFT saat dibuat/diedit (mirror PO #076 — keputusan
    user: "SO jangan langsung dibuat final, setelah disimpan draft dulu").
    Tombol "Finalisasi" di daftar SO memanggil endpoint ini:

    - Persetujuan Sales Order NON-AKTIF (default) → langsung final
      (DIPROSES) dalam satu panggilan.
    - Persetujuan AKTIF (Preferensi ▸ Persetujuan) → masuk antrean approval
      (PENDING) — menunggu approver.

    Bonus: SO DRAFT lama yang "nyangkut" (finalisasi saat create gagal
    sebelum #094 — tidak pernah bisa difinalisasi) kini bisa diselesaikan
    lewat tombol ini.

    Idempotent terhadap SO yang sudah final (tidak error).
    """
    item = svc.get_sales_order_by_id(db, so_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Order tidak ditemukan")
    if item.status in (StatusPenjualan.SELESAI, StatusPenjualan.DIBATALKAN):
        raise HTTPException(
            status_code=400,
            detail=f"Sales Order berstatus {item.status.value} tidak bisa difinalisasi",
        )
    try:
        workflow_service.direct_complete(db, current_user, 'sales_order', so_id)
        db.refresh(item)
        return item
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/sales-order/{so_id}/cancel")
def cancel_sales_order(
    so_id: UUID,
    payload: Optional[HardDeleteRequest] = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Sales Order (hard delete).

    Dokumen + rincian + dokumen terkait dihapus dari database;
    jejak lengkap tersimpan di log dokumen terhapus (modul Histori).
    """
    try:
        return cancel_document(
            db, 'sales_order', so_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==========================================
# Update #031 — TERMIN PEMBAYARAN SALES ORDER
# ==========================================

@router.get("/sales-order/{so_id}/termin", response_model=list[SoTerminResponse])
def get_sales_order_termin(
    so_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Daftar termin pembayaran SO (urut) + status bayar tiap baris."""
    so = svc.get_sales_order_by_id(db, so_id)
    if not so:
        raise HTTPException(status_code=404, detail="Sales Order tidak ditemukan")
    termins = svc.get_sales_order_termins(db, so_id)
    hasil = []
    for t in termins:
        hasil.append(
            {
                "id": t.id,
                "sales_order_id": t.sales_order_id,
                "urutan": t.urutan,
                "nominal": t.nominal,
                "penerimaan_kas_id": t.penerimaan_kas_id,
                "dibayar_pada": t.dibayar_pada,
                "no_bukti_penerimaan": t.penerimaan.no_bukti if t.penerimaan else None,
                "status_penerimaan": (
                    getattr(t.penerimaan.status, "value", t.penerimaan.status)
                    if t.penerimaan else None
                ),
            }
        )
    return hasil


@router.post(
    "/sales-order/{so_id}/terima-pembayaran",
    response_model=PenerimaanKasResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_sales_order_terima_pembayaran(
    so_id: UUID,
    data_in: TerimaPembayaranTerminRequest,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Terima pembayaran SATU termin SO (jenis Penerimaan TERMIN_SO) — #031.

    - Satu SO bisa dipanggil BERKALI-KALI (tiap penerimaan = satu termin).
    - Jurnal (saat diposting): D Kas/Bank, K akun lawan. Update #036 — akun
      lawan default kontekstual: SO belum difakturkan → Uang Muka Penjualan
      (Setting Akun UANG_MUKA_PENJUALAN; diterapkan otomatis ke Piutang saat
      invoice SO diposting); SO sudah punya invoice aktif → akun Piutang
      invoice (langsung melunasi + alokasi pembayaran invoice). Pilihan
      akun eksplisit tetap bisa diganti per transaksi.
    - Pembatalan penerimaan melepas termin otomatis (bisa dibayar ulang).
    """
    try:
        penerimaan, _termin = svc.terima_pembayaran_termin(
            db=db,
            so_id=so_id,
            termin_id=data_in.termin_id,
            kas_bank_id=data_in.kas_bank_id,
            tanggal=data_in.tanggal,
            created_by=current_user.id,
            akun_perkiraan_id=data_in.akun_perkiraan_id,
            no_nukti=data_in.no_nukti,
            catatan=data_in.catatan,
        )
        # === Update #071 — mengikuti konfigurasi persetujuan penerimaan_kas
        # (Preferensi ▸ Persetujuan): non-aktif → langsung final (posting
        # jurnal); aktif → menunggu approver — persetujuan lewat kolom
        # "Persetujuan" pada daftar Penerimaan modul Kas & Bank. ===
        workflow_service.direct_complete(db, current_user, 'penerimaan_kas', penerimaan.id)
        db.refresh(penerimaan)
        return penerimaan
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


# ==========================================
# SALES INVOICE
# ==========================================

@router.get("/sales-invoice", response_model=PaginatedResponse[SalesInvoiceResponse])
def get_sales_invoice_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Cari berdasarkan no invoice, keterangan"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status"),
    pelanggan_id: Optional[UUID] = Query(None, description="Filter pelanggan"),
    tanggal_from: Optional[date] = Query(None, description="Filter tanggal mulai"),
    tanggal_to: Optional[date] = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Sales Invoice dengan filter dan pagination."""
    data, total = svc.get_sales_invoice_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/sales-invoice", response_model=SalesInvoiceResponse, status_code=status.HTTP_201_CREATED)
def create_sales_invoice(
    data_in: SalesInvoiceCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Sales Invoice baru (auto-generate no invoice + auto-post jurnal)."""
    try:
        details_data = [d.model_dump() for d in data_in.details]
        biaya_data = [b.model_dump() for b in data_in.biaya_tambahan]
        obj = svc.create_sales_invoice(
            db=db,
            tanggal_jatuh_tempo=data_in.tanggal_jatuh_tempo,
            tanggal=data_in.tanggal,
            pelanggan_id=data_in.pelanggan_id,
            details_data=details_data,
            biaya_data=biaya_data,
            syarat_bayar_id=data_in.syarat_bayar_id,
            sales_order_id=data_in.sales_order_id,
            ekspedisi=data_in.ekspedisi,
            tanggal_pengiriman=data_in.tanggal_pengiriman,
            alamat_pengiriman=data_in.alamat_pengiriman,
            mata_uang=data_in.mata_uang,
            diskon_global=data_in.diskon_global,
            ppn=data_in.ppn,
            # === Update ASAHI — pilihan PPh23/PPN saat input SI ===
            ppn_applicable=data_in.ppn_applicable,
            pph23_applicable=data_in.pph23_applicable,
            pph23=data_in.pph23,
            keterangan=data_in.keterangan,
            auto_post_jurnal=False,  # Posting requires approved workflow.
            created_by=current_user.id,
            # === Update #042 — DP/Pelunasan header: nilai yang ditagih
            # invoice ini (None = auto-isi sisa tagihan SO bila ter-link). ===
            dp_pelunasan=data_in.dp_pelunasan,
        )
        # === Update #071 — finalisasi kini mengikuti konfigurasi persetujuan
        # (Preferensi ▸ Persetujuan). Jenis Penjualan/Pembelian belum
        # diekspos konfigurasinya → perilaku tetap seperti #043: langsung
        # final untuk semua user (direct_complete mengecek konfigurasi). ===
        workflow_service.direct_complete(db, current_user, 'sales_invoice', obj.id)
        db.refresh(obj)
        return obj
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sales-invoice/tersedia-retur")
def get_sales_invoice_tersedia_retur(
    search: Optional[str] = Query(None, description="Cari no invoice"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #063 — Sales Invoice yang MASIH PUNYA SISA RETUR. ===

    Dipakai dropdown "Invoice" di form Retur Penjualan. Sebelumnya dropdown
    menawarkan SEMUA invoice → invoice yang barisnya sudah diretur penuh tetap
    muncul (permintaan user: "yang sudah terpakai sebelumnya jangan
    ditampilkan lagi" — diterapkan ke semua modul yang alurnya menarik data).

    Definisi sisa retur per invoice (paritas sales_validation
    get_qty_returned_so_far + validate_returnable_qty):
      Σ qty retur detail (status retur DIPROSES/SELESAI, via link
      sales_invoice_detail_id) < Σ qty detail invoice.
    Invoice DIBATALKAN tidak ditawarkan (tidak bisa jadi sumber retur).

    Response ringan {id, noInvoice} — detail baris ditarik form lewat
    GET /sales-invoice/{id} (useSalesReturnSource).
    """
    qty_sq = (
        db.query(
            SalesInvoiceDetail.sales_invoice_id.label("inv_id"),
            sa_func.coalesce(sa_func.sum(SalesInvoiceDetail.qty), 0).label("qty_inv"),
        )
        .group_by(SalesInvoiceDetail.sales_invoice_id)
        .subquery()
    )
    diretur_det_sq = (
        db.query(
            SalesReturDetail.sales_invoice_detail_id.label("inv_detail_id"),
            sa_func.coalesce(sa_func.sum(SalesReturDetail.qty), 0).label("diretur"),
        )
        .join(SalesRetur, SalesRetur.id == SalesReturDetail.sales_retur_id)
        .filter(
            SalesReturDetail.sales_invoice_detail_id.isnot(None),
            SalesRetur.status.in_([StatusPenjualan.DIPROSES, StatusPenjualan.SELESAI]),
        )
        .group_by(SalesReturDetail.sales_invoice_detail_id)
        .subquery()
    )
    diretur_sq = (
        db.query(
            SalesInvoiceDetail.sales_invoice_id.label("inv_id"),
            sa_func.coalesce(
                sa_func.sum(sa_func.coalesce(diretur_det_sq.c.diretur, 0)), 0
            ).label("diretur_inv"),
        )
        .outerjoin(diretur_det_sq, diretur_det_sq.c.inv_detail_id == SalesInvoiceDetail.id)
        .group_by(SalesInvoiceDetail.sales_invoice_id)
        .subquery()
    )
    base = (
        db.query(SalesInvoice.id, SalesInvoice.no_invoice)
        .filter(SalesInvoice.status != StatusPenjualan.DIBATALKAN)
    )
    if search:
        base = base.filter(SalesInvoice.no_invoice.ilike(f"%{search}%"))
    rows = (
        base.outerjoin(qty_sq, qty_sq.c.inv_id == SalesInvoice.id)
        .outerjoin(diretur_sq, diretur_sq.c.inv_id == SalesInvoice.id)
        .filter(
            sa_func.coalesce(diretur_sq.c.diretur_inv, 0)
            < sa_func.coalesce(qty_sq.c.qty_inv, 0)
        )
        .order_by(SalesInvoice.created_at.desc())
        .limit(limit)
        .all()
    )
    return [{"id": str(r.id), "noInvoice": r.no_invoice} for r in rows]


@router.get("/sales-invoice/tersedia-tukar-faktur")
# Nama fungsi sengaja TIDAK memuat "tukar_faktur" — pemetaan RBAC
# (access_registry._ROUTER_PREFIXES) mencocokkan substring nama fungsi dan
# "tukar_faktur" dicek lebih dulu; harus tetap sales.sales_invoice.view
# (paritas dengan fetch daftar invoice lama yang dipakai form TF).
def get_sales_invoice_tersedia_tf(
    search: Optional[str] = Query(None, description="Cari no invoice"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #063 — Sales Invoice yang BELUM dipakai Tukar Faktur. ===

    Dipakai dropdown "Invoice" di form Buat Tukar Faktur. Sebelumnya dropdown
    menawarkan semua invoice non-DIBATALKAN → invoice yang sudah tercatat di
    Tukar Faktur lain tetap muncul dan berisiko membuat TF ganda (permintaan
    user: "yang sudah terpakai sebelumnya jangan ditampilkan lagi").

    Invoice disembunyikan bila sudah dirujuk Tukar Faktur mana pun (cancel TF
    = hard delete, sehingga TF terhapus otomatis tidak memblokir; status
    DIBATALKAN juga dikecualikan sebagai pengaman data lama).

    Response ringan {id, noInvoice, pelangganNama} — cukup untuk opsi
    dropdown (label + subtitle); preview detail tetap lewat
    GET /sales-invoice/{id}.
    """
    base = (
        db.query(SalesInvoice.id, SalesInvoice.no_invoice, Pelanggan.nama)
        .outerjoin(Pelanggan, Pelanggan.id == SalesInvoice.pelanggan_id)
        .filter(SalesInvoice.status != StatusPenjualan.DIBATALKAN)
    )
    if search:
        base = base.filter(SalesInvoice.no_invoice.ilike(f"%{search}%"))
    dipakai_tf_exists = (
        db.query(TukarFaktur.id)
        .filter(
            TukarFaktur.sales_invoice_id == SalesInvoice.id,
            TukarFaktur.status != "DIBATALKAN",
        )
        .exists()
    )
    rows = (
        base.filter(~dipakai_tf_exists)
        .order_by(SalesInvoice.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {"id": str(r.id), "noInvoice": r.no_invoice, "pelangganNama": r.nama}
        for r in rows
    ]


@router.get("/sales-invoice/{inv_id}", response_model=SalesInvoiceResponse)
def get_sales_invoice_detail(
    inv_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Sales Invoice."""
    item = svc.get_sales_invoice_by_id(db, inv_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Invoice tidak ditemukan")
    return item


@router.put("/sales-invoice/{inv_id}", response_model=SalesInvoiceResponse)
def update_sales_invoice(
    inv_id: UUID,
    data_in: SalesInvoiceUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update data Sales Invoice (header only)."""
    item = svc.get_sales_invoice_by_id(db, inv_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Invoice tidak ditemukan")

    update_data = data_in.model_dump(exclude_unset=True)
    try:
        return svc.update_sales_invoice(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/sales-invoice/{inv_id}/cancel")
def cancel_sales_invoice(
    inv_id: UUID,
    payload: Optional[HardDeleteRequest] = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Sales Invoice (hard delete).

    Dokumen + rincian + jurnal terkait dihapus dari database;
    jejak lengkap tersimpan di log dokumen terhapus (modul Histori).
    """
    try:
        return cancel_document(
            db, 'sales_invoice', inv_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==========================================
# SALES RETUR
# ==========================================

@router.get("/sales-retur", response_model=PaginatedResponse[SalesReturResponse])
def get_sales_retur_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Cari berdasarkan no retur, keterangan"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status"),
    pelanggan_id: Optional[UUID] = Query(None, description="Filter pelanggan"),
    tanggal_from: Optional[date] = Query(None, description="Filter tanggal mulai"),
    tanggal_to: Optional[date] = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Sales Retur dengan filter dan pagination."""
    data, total = svc.get_sales_retur_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/sales-retur", response_model=SalesReturResponse, status_code=status.HTTP_201_CREATED)
def create_sales_retur(
    data_in: SalesReturCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Sales Retur baru (auto-generate no retur + auto-post jurnal)."""
    try:
        details_data = [d.model_dump() for d in data_in.details]
        obj = svc.create_sales_retur(
            db=db,
            pengiriman_id=data_in.pengiriman_id,
            gudang_id=data_in.gudang_id,
            tanggal=data_in.tanggal,
            sales_invoice_id=data_in.sales_invoice_id,
            pelanggan_id=data_in.pelanggan_id,
            details_data=details_data,
            alamat_pengembalian=data_in.alamat_pengembalian,
            no_pengembalian=data_in.no_pengembalian,
            diskon_global=data_in.diskon_global,
            ppn=data_in.ppn,
            keterangan=data_in.keterangan,
            auto_post_jurnal=False,  # Posting requires approved workflow.
            created_by=current_user.id,
        )
        # === Update #071 — finalisasi kini mengikuti konfigurasi persetujuan
        # (Preferensi ▸ Persetujuan). Jenis Penjualan/Pembelian belum
        # diekspos konfigurasinya → perilaku tetap seperti #043: langsung
        # final untuk semua user (direct_complete mengecek konfigurasi). ===
        workflow_service.direct_complete(db, current_user, 'sales_retur', obj.id)
        db.refresh(obj)
        return obj
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/sales-retur/{retur_id}", response_model=SalesReturResponse)
def get_sales_retur_detail(
    retur_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Sales Retur."""
    item = svc.get_sales_retur_by_id(db, retur_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Retur tidak ditemukan")
    return item


@router.put("/sales-retur/{retur_id}", response_model=SalesReturResponse)
def update_sales_retur(
    retur_id: UUID,
    data_in: SalesReturUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update data Sales Retur (header only)."""
    item = svc.get_sales_retur_by_id(db, retur_id)
    if not item:
        raise HTTPException(status_code=404, detail="Sales Retur tidak ditemukan")

    update_data = data_in.model_dump(exclude_unset=True)
    try:
        return svc.update_sales_retur(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/sales-retur/{retur_id}/cancel")
def cancel_sales_retur(
    retur_id: UUID,
    payload: Optional[HardDeleteRequest] = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Sales Retur (hard delete).

    Dokumen + rincian + jurnal terkait dihapus dari database;
    jejak lengkap tersimpan di log dokumen terhapus (modul Histori).
    """
    try:
        return cancel_document(
            db, 'sales_retur', retur_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==========================================
# PENGIRIMAN BARANG
# ==========================================

@router.get("/pengiriman", response_model=PaginatedResponse[PengirimanBarangResponse])
def get_pengiriman_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Cari berdasarkan no surat jalan, keterangan"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status"),
    pelanggan_id: Optional[UUID] = Query(None, description="Filter pelanggan"),
    tanggal_from: Optional[date] = Query(None, description="Filter tanggal mulai"),
    tanggal_to: Optional[date] = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Pengiriman Barang dengan filter dan pagination."""
    data, total = svc.get_pengiriman_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/pengiriman", response_model=PengirimanBarangResponse, status_code=status.HTTP_201_CREATED)
def create_pengiriman(
    data_in: PengirimanBarangCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Pengiriman Barang baru (auto-generate no surat jalan)."""
    try:
        details_data = [d.model_dump() for d in data_in.details]
        obj = svc.create_pengiriman(
            db=db,
            gudang_id=data_in.gudang_id,
            tanggal=data_in.tanggal,
            sales_order_id=data_in.sales_order_id,
            pelanggan_id=data_in.pelanggan_id,
            details_data=details_data,
            ekspedisi=data_in.ekspedisi,
            alamat_pengiriman=data_in.alamat_pengiriman,
            keterangan=data_in.keterangan,
            created_by=current_user.id,
        )
        # === Update #071 — finalisasi kini mengikuti konfigurasi persetujuan
        # (Preferensi ▸ Persetujuan). Jenis Penjualan/Pembelian belum
        # diekspos konfigurasinya → perilaku tetap seperti #043: langsung
        # final untuk semua user (direct_complete mengecek konfigurasi). ===
        workflow_service.direct_complete(db, current_user, 'pengiriman_barang', obj.id)
        db.refresh(obj)
        return obj
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/pengiriman/tersedia")
def get_pengiriman_tersedia(
    search: str | None = Query(None, description="Cari no surat jalan"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #047 — DO yang masih punya SISA FAKTUR untuk narik data. ===

    Dipakai dropdown "No DO" di form Invoice Penjualan. DO yang semua
    barisnya sudah terfaktur penuh tidak ditawarkan lagi (paritas dengan
    /sales-order/tersedia untuk=pengiriman).

    Sisa per baris = qty − QTY EFEKTIF invoice ter-link via
    delivery_detail_id (sub_total/harga bila harga > 0 — Update #046),
    hanya invoice DIPROSES/SELESAI. Set-based (satu query agregat).

    Response ringan {id, noSuratJalan, pelangganId} — form tetap menarik
    sisa per baris lewat /pengiriman/{id}/sisa.
    """
    eff_sq = (
        db.query(
            SalesInvoiceDetail.delivery_detail_id.label("dd_id"),
            sa_func.sum(
                sa_case(
                    (SalesInvoiceDetail.harga > 0, SalesInvoiceDetail.sub_total / SalesInvoiceDetail.harga),
                    else_=SalesInvoiceDetail.qty,
                )
            ).label("eff"),
        )
        .join(SalesInvoice, SalesInvoice.id == SalesInvoiceDetail.sales_invoice_id)
        .filter(
            SalesInvoiceDetail.delivery_detail_id.isnot(None),
            SalesInvoice.status.in_([StatusPenjualan.DIPROSES, StatusPenjualan.SELESAI]),
        )
        .group_by(SalesInvoiceDetail.delivery_detail_id)
        .subquery()
    )
    query = (
        # created_at ikut di-select supaya DISTINCT + ORDER BY valid di
        # PostgreSQL (kolom order by harus ada di select list).
        db.query(
            PengirimanBarang.id,
            PengirimanBarang.no_surat_jalan,
            PengirimanBarang.pelanggan_id,
            PengirimanBarang.created_at,
        )
        .join(PengirimanBarangDetail, PengirimanBarangDetail.pengiriman_id == PengirimanBarang.id)
        .outerjoin(eff_sq, eff_sq.c.dd_id == PengirimanBarangDetail.id)
        .filter(
            PengirimanBarang.status.in_([StatusPenjualan.DIPROSES, StatusPenjualan.SELESAI]),
            PengirimanBarangDetail.qty - sa_func.coalesce(eff_sq.c.eff, 0) > 0,
        )
    )
    if search:
        query = query.filter(PengirimanBarang.no_surat_jalan.ilike(f"%{search}%"))
    rows = query.distinct().order_by(PengirimanBarang.created_at.desc()).limit(limit).all()
    return [
        {"id": r.id, "noSuratJalan": r.no_surat_jalan, "pelangganId": r.pelanggan_id}
        for r in rows
    ]


@router.get("/pengiriman/{pengiriman_id}", response_model=PengirimanBarangResponse)
def get_pengiriman_detail(
    pengiriman_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Pengiriman Barang."""
    item = svc.get_pengiriman_by_id(db, pengiriman_id)
    if not item:
        raise HTTPException(status_code=404, detail="Pengiriman Barang tidak ditemukan")
    return item


@router.get("/pengiriman/{pengiriman_id}/sisa", response_model=PengirimanSisaResponse)
def get_pengiriman_sisa(
    pengiriman_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Sisa qty per baris DO yang belum difakturkan (fitur tarik No DO — Update #004).

    Dipakai form Invoice Penjualan saat user memilih No DO (mirror pola tarik
    No SO lewat /sales-order/{id}/sisa):
    - qtyTerfaktur = QTY EFEKTIF invoice detail berstatus DIPROSES/SELESAI yang
      ter-link ke baris DO via delivery_detail_id.
      === Update #046 — kini memakai qty EFEKTIF (sub_total / harga) paritas
      dengan sisi SO (Update #042): invoice DP/Pelunasan parsial membawa qty
      penuh di baris sehingga raw qty membuat DO langsung "habis terfaktur"
      walau nilainya baru sebagian — invoice kedua atas SO tidak bisa menarik
      baris DO (item tidak keluar). Dengan qty efektif, sisa DO mencerminkan
      porsi nilai yang benar-benar belum ditagih. ===
    - sisaFaktur = qtyKirim - qtyTerfaktur (min 0); form hanya menarik baris
      dengan sisa > 0.
    - harga/diskon ditarik dari line SO asal bila baris DO ter-link
      (sales_order_detail_id); tanpa link → 0 (isi manual).
    """
    pb = svc.get_pengiriman_by_id(db, pengiriman_id)
    if not pb:
        raise HTTPException(status_code=404, detail="Pengiriman Barang tidak ditemukan")

    details = []
    for d in pb.details:
        qty_terfaktur = get_qty_invoiced_effective_for_do_detail(db, d.id)
        so_line = d.sales_order_detail
        details.append({
            "delivery_detail_id": d.id,
            "sales_order_detail_id": d.sales_order_detail_id,
            # === Update #041 — barang_id bisa None (baris DO ITEM BEBAS — SO
            # manufaktur/jasa/custom); nama/satuan fallback ke item bebas. ===
            "barang_id": d.barang_id,
            "item_nama": d.item_nama,
            "item_satuan": d.item_satuan,
            "kode_barang": d.barang.kode if d.barang else None,
            # === Update #077 — preferensi nama override item_nama (mirror
            # /sales-order/{id}/sisa): DO/invoice mengikuti nama pada SO. ===
            "nama_barang": (d.item_nama or (d.barang.nama if d.barang else None)),
            "satuan_id": d.satuan_id,
            "satuan_nama": d.satuan.nama if d.satuan else d.item_satuan,
            "qty_kirim": d.qty,
            "qty_terfaktur": qty_terfaktur,
            "sisa_faktur": max(d.qty - qty_terfaktur, 0),
            "harga": float(so_line.harga or 0) if so_line is not None else 0.0,
            "diskon": float(so_line.diskon or 0) if so_line is not None else 0.0,
            # === Update #042 — dp baris SO dihapus (nilai tagih kini header
            # dpPelunasan invoice; distribusi proporsional otomatis). ===
        })

    return {
        "pengiriman_id": pb.id,
        "no_surat_jalan": pb.no_surat_jalan,
        "tanggal": pb.tanggal,
        "sales_order_id": pb.sales_order_id,
        "no_pesanan": pb.sales_order.no_pesanan if pb.sales_order else None,
        "pelanggan_id": pb.pelanggan_id,
        "pelanggan_nama": pb.pelanggan.nama if pb.pelanggan else None,
        "alamat_pengiriman": pb.alamat_pengiriman,
        "gudang_id": pb.gudang_id,
        "details": details,
    }


@router.put("/pengiriman/{pengiriman_id}", response_model=PengirimanBarangResponse)
def update_pengiriman(
    pengiriman_id: UUID,
    data_in: PengirimanBarangUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update data Pengiriman Barang (header only).

    Catatan: service belum mendukung penggantian detail — field `details`
    pada schema diabaikan (bukan diteruskan sebagai details_data yang tidak
    dikenal service dan memicu HTTP 500).
    """
    item = svc.get_pengiriman_by_id(db, pengiriman_id)
    if not item:
        raise HTTPException(status_code=404, detail="Pengiriman Barang tidak ditemukan")

    update_data = _service_kwargs(svc.update_pengiriman, data_in.model_dump(exclude_unset=True))
    try:
        return svc.update_pengiriman(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/pengiriman/{pengiriman_id}/selesaikan", response_model=PengirimanBarangResponse)
def selesaikan_pengiriman(
    pengiriman_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #068 — "Selesaikan" Pengiriman Barang / DO (DIPROSES → SELESAI). ===

    Jalur pemulihan untuk DO yang tertinggal di status DIPROSES (mirror
    /pembelian/penerimaan/{id}/selesaikan #068). Latar: create_pengiriman
    COMMIT dokumen berstatus DIPROSES lebih dulu, baru workflow
    direct_complete menjalankan finish_pengiriman (kurangi stok + jurnal
    HPP). Bila finalisasi gagal (mis. stok tidak cukup, periode ditutup),
    dokumen DIPROSES tersisa — qty-nya sudah dihitung "terkirim" (dropdown
    SO tersedia menyembunyikan SO-nya) tapi DO-nya tidak pernah SELESAI,
    sehingga baris SO tidak pernah FULFILLED. Sebelum #068 satu-satunya
    jalan adalah Batal (hard delete) lalu buat ulang.
    """
    item = svc.get_pengiriman_by_id(db, pengiriman_id)
    if not item:
        raise HTTPException(status_code=404, detail="Pengiriman Barang tidak ditemukan")
    try:
        return svc.finish_pengiriman(db, item)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/pengiriman/{pengiriman_id}/cancel")
def cancel_pengiriman(
    pengiriman_id: UUID,
    payload: Optional[HardDeleteRequest] = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Pengiriman Barang (hard delete).

    Dokumen + rincian dihapus dari database (guard: stok sudah bergerak → tolak);
    jejak lengkap tersimpan di log dokumen terhapus (modul Histori).
    """
    try:
        return cancel_document(
            db, 'pengiriman_barang', pengiriman_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/pengiriman/{pengiriman_id}/reverse", response_model=PengirimanBarangResponse)
def reverse_pengiriman(
    pengiriman_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
    reason: Optional[str] = Query(None, description="Alasan reversal (optional)"),
):
    """Reverse Pengiriman Barang yang sudah di-finish (status SELESAI).

    Phase 4 — Master Roadmap §13: "Controlled reversal/return flow".

    Berbeda dengan cancel (yang hanya untuk status DRAFT/DIPROSES), reverse
    bisa untuk pengiriman yang sudah SELESAI — stok sudah berkurang & HPP
    journal sudah posted.

    Reverse akan:
    1. Reverse HPP journal (Dr Persediaan / Cr HPP — pembalik dari saat finish)
    2. Reverse stock movement (call reverse_stock_movement untuk setiap detail)
       - Restore exact layer FIFO/FEFO (re-create layer dengan cost asli)
       - Update StockBalance (qty + nilai)
       - Recalculate master barang.stok & harga_pokok
    3. Set status PengirimanBarang ke DIBATALKAN
    4. Catat reversal_of_id di setiap StokMutasi reversal (audit trail)

    Tidak bisa reverse kalau:
    - Sudah ada invoice yang memakai delivery ini (POSTED/DIPROSES)
      → batalkan/reverse invoice terlebih dahulu
    - Stok gudang sudah terpakai transaksi lain (mis. sudah terjual)
      → akan return error dengan detail stok yang kurang
    """
    from app.services.inventory_reversal_service import reverse_delivery

    try:
        result = reverse_delivery(
            db, pengiriman_id, current_user.id,
            reason=reason or "Reversal pengiriman"
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ==========================================
# INVOICE BELUM BAYAR (untuk Pembayaran Kas)
# ==========================================

@router.get("/invoice-belum-bayar/{pelanggan_id}")
def get_invoice_belum_bayar(
    pelanggan_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """List invoice penjualan yang belum dibayar penuh untuk suatu pelanggan.

    Digunakan di form Pembayaran Kas untuk cascade dropdown:
    Pilih Piutang -> Pilih Pelanggan -> muncul list invoice.

    Return list SalesInvoiceResponse sederhana dengan field tambahan `sisaTagihan`.
    """
    from app.models.transaksi.penjualan.sales_invoice import SalesInvoice
    from decimal import Decimal

    # Validasi pelanggan
    from app.models.master.pelanggan import Pelanggan
    pelanggan = db.query(Pelanggan).filter(Pelanggan.id == pelanggan_id).first()
    if not pelanggan:
        raise HTTPException(status_code=404, detail="Pelanggan tidak ditemukan")

    # Ambil semua invoice aktif (bukan BATAL) untuk pelanggan ini
    invoices = (
        db.query(SalesInvoice)
        .filter(
            SalesInvoice.pelanggan_id == pelanggan_id,
            SalesInvoice.status != StatusPenjualan.DIBATALKAN,
        )
        .order_by(SalesInvoice.tanggal.desc())
        .all()
    )

    result = []
    for inv in invoices:
        # Hitung total yang sudah dibayar dari jurnal penerimaan kas.
        # Catatan: RefModule PENERIMAAN (legacy) dan AR_SETTLEMENT (canonical)
        # keduanya harus di-include supaya data historis & transaksi baru
        # sama-sama terbaca di AR aging.
        total_bayar = Decimal("0")
        if inv.jurnal_umum_id:
            # Cari jurnal penerimaan yang merujuk invoice ini
            bayar_rows = (
                db.query(sa_func.coalesce(sa_func.sum(JurnalUmum.total_kredit), 0))
                .filter(
                    JurnalUmum.ref_module.in_([
                        RefModule.PENERIMAAN,      # legacy generic receipt
                        RefModule.AR_SETTLEMENT,    # canonical AR settlement
                    ]),
                    JurnalUmum.status == "POSTED",
                )
                .scalar()
            )
            # NOTE: Untuk tracking per-invoice yang lebih akurat, perlu
            # relasi langsung antara pembayaran dan invoice (Phase 4).
            # Untuk sekarang, sisaTagihan = grand_total.

        sisa = inv.grand_total - total_bayar
        result.append({
            "id": inv.id,
            "no_invoice": inv.no_invoice,
            "tanggal": inv.tanggal,
            "grand_total": inv.grand_total,
            "total_ppn": inv.total_ppn,
            "sisa_tagihan": inv.grand_total,  # grand_total karena tracking pembayaran per-invoice belum ada
            "status": inv.status.value if inv.status else "DRAFT",
        })

    return result


# ==========================================
# PENAWARAN (quotation — Update #3, revisi No Quotation #031)
# ==========================================

# === Update #031 — endpoint literal dideklarasikan SEBELUM /penawaran/{id}
# supaya path tidak tertelan param UUID. ===


@router.get("/penawaran/next-nomor", response_model=NomorQuotationPreviewResponse)
def get_penawaran_next_nomor(
    pelanggan_id: UUID = Query(..., description="Pelanggan — penentu singkatan & sequence"),
    bulan: int = Query(..., ge=1, le=12, description="Bulan nomor Quotation (1-12)"),
    tahun: int = Query(..., ge=2000, le=2100, description="Tahun nomor Quotation"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Preview No Quotation BERIKUTNYA (indikatif, tanpa create) — Update #031.

    Format: QUOT ASI/001/MJE/X/2026 — urut per pelanggan reset tahunan,
    singkatan dari master pelanggan, bulan romawi + tahun dari input user.
    Dipakai form Penawaran (pola "No. Dokumen" form Penerimaan #16); nomor
    final di-generate ulang saat create.
    """
    try:
        return {"nomor": penawaran_service.peek_nomor_penawaran(db, pelanggan_id, bulan, tahun)}
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/penawaran/katalog", response_model=list[PenawaranKatalogItemResponse])
def get_penawaran_katalog(
    search: str | None = Query(None, description="Cari nama item bebas"),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Katalog item BEBAS penawaran (Update #031) — item yang pernah diketik
    manual di penawaran (tidak masuk master data), urut paling sering dipakai.
    Dipakai form sebagai saran cepat untuk item berulang.
    """
    return penawaran_service.get_katalog_items(db, search=search, limit=limit)


# === Update #032 — dropdown penawaran utk form SO (dideklarasikan SEBELUM
# /penawaran/{penawaran_id} supaya path literal tidak tertelan param UUID). ===
@router.get("/penawaran/untuk-so", response_model=list[PenawaranUntukSoItem])
def get_penawaran_untuk_so(
    search: str | None = Query(None, description="Cari no penawaran / nama pelanggan"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Daftar penawaran yang bisa dipilih saat membuat Sales Order — #032.

    Hanya DRAFT / SELESAI yang dikembalikan service (DIREVISI &
    DIBATALKAN tidak ditawarkan).

    === Update #077 — penawaran yang SUDAH TERPAKAI tidak ditawarkan lagi
    (permintaan user: "saat membuat sales order dokumen penawaran yang
    sudah terpakai masih muncul — seharusnya tidak muncul"). Aturan baru
    menggantikan #047 ("masih tampil bila ada sisa nilai"): penawaran yang
    sudah punya SO aktif (non-DIBATALKAN) TIDAK muncul di dropdown form SO.
    Bila satu-satunya SO-nya dibatalkan, penawaran otomatis tampil kembali
    (tidak ada SO aktif yang memakainya). Tombol "Buat SO" di daftar
    penawaran tetap tersedia sebagai jalur repeat order yang eksplisit. ===
    """

    def _punya_so_aktif(p) -> bool:
        # SO aktif = status apa pun kecuali DIBATALKAN (DRAFT/DIPROSES/SELESAI
        # semua dianggap "memakai" penawaran — relationship sudah ter-load
        # via selectinload di service).
        # === Update #086 — junction-aware: memperhitungkan pemakaian via
        # merge penawaran (sumber non-primer) — pakai helper model yang
        # menggabungkan so_links + sales_orders (legacy FK). ===
        return any(
            getattr(so.status, "value", so.status) != "DIBATALKAN"
            for so in (p._so_pemakai_aktif or [])
        )

    return [
        {
            "id": p.id,
            "no_penawaran": p.no_penawaran,
            "revisi_ke": p.revisi_ke or 1,
            "status": p.status,
            "tanggal": p.tanggal,
            "pelanggan_id": p.pelanggan_id,
            "pelanggan_nama": p.pelanggan.nama if p.pelanggan else None,
            "grand_total": p.grand_total or 0,
            "digunakan_count": p.digunakan_count,
            # Update #039 — sisa penawaran utk subtitle dropdown (patokan
            # nilai SO berikutnya: DP bertahap dari penawaran yang sama).
            "sisa_penawaran": p.sisa_penawaran,
            "jumlah_item": len(p.details or []),
        }
        for p in penawaran_service.get_penawaran_untuk_so(db, search=search, limit=limit)
        # === Update #077 — hanya penawaran yang BELUM dipakai SO aktif ===
        if not _punya_so_aktif(p)
    ]


@router.get("/penawaran", response_model=PaginatedResponse[PenawaranResponse])
def get_penawaran_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: str | None = Query(None, description="Cari berdasarkan no penawaran, nama pelanggan"),
    status_filter: str | None = Query(None, alias="status", description="Filter status"),
    pelanggan_id: UUID | None = Query(None, description="Filter pelanggan"),
    tanggal_from: date | None = Query(None, description="Filter tanggal mulai"),
    tanggal_to: date | None = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Penawaran dengan filter dan pagination."""
    data, total = penawaran_service.get_penawaran_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/penawaran", response_model=PenawaranResponse, status_code=status.HTTP_201_CREATED)
def create_penawaran(
    data_in: PenawaranCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Penawaran baru (tanpa jurnal, tanpa workflow).

    === Update #086 — status langsung SELESAI (FINAL): bisa langsung
    direvisi / dibuatkan SO; perubahan isi lewat jalur Revisi. ===
    """
    try:
        details_data = [d.model_dump() for d in data_in.details]
        biaya_data = [b.model_dump() for b in data_in.biaya_tambahan]
        return penawaran_service.create_penawaran(
            db=db,
            tanggal=data_in.tanggal,
            pelanggan_id=data_in.pelanggan_id,
            details_data=details_data,
            biaya_data=biaya_data,
            syarat_bayar_id=data_in.syarat_bayar_id,
            alamat_pengiriman=data_in.alamat_pengiriman,
            keterangan=data_in.keterangan,
            # Update ASAHI #003 — dibawa ke SO saat konversi
            customer_po_number=data_in.customer_po_number,
            customer_code=data_in.customer_code,
            mata_uang=data_in.mata_uang,
            diskon_global=data_in.diskon_global,
            # === Update #066 — flag pajak penawaran diteruskan (mirror PO). ===
            ppn=data_in.ppn,
            ppn_applicable=data_in.ppn_applicable,
            pph23=data_in.pph23,
            pph23_applicable=data_in.pph23_applicable,
            berlaku_hingga=data_in.berlaku_hingga,
            created_by=current_user.id,
            # === Update #031 — No Quotation: user hanya input bulan & tahun ===
            bulan=data_in.bulan,
            tahun=data_in.tahun,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/penawaran/{penawaran_id}", response_model=PenawaranResponse)
def get_penawaran_detail(
    penawaran_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Penawaran."""
    item = penawaran_service.get_penawaran_by_id(db, penawaran_id)
    if not item:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    return item


@router.put("/penawaran/{penawaran_id}", response_model=PenawaranResponse)
def update_penawaran(
    penawaran_id: UUID,
    data_in: PenawaranUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update Penawaran (hanya status DRAFT; header + replace details + biaya)."""
    item = penawaran_service.get_penawaran_by_id(db, penawaran_id)
    if not item:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")

    update_data = _service_kwargs(penawaran_service.update_penawaran, data_in.model_dump(exclude_unset=True))
    try:
        return penawaran_service.update_penawaran(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/penawaran/{penawaran_id}/cancel")
def cancel_penawaran(
    penawaran_id: UUID,
    payload: HardDeleteRequest | None = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Penawaran (hard delete).

    Dokumen + rincian + biaya tambahan dihapus dari database;
    jejak lengkap tersimpan di log dokumen terhapus (modul Histori).
    """
    try:
        return cancel_document(
            db, 'penawaran', penawaran_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


# === Update #032 — REVISI PENAWARAN: dokumen baru nomor sama (Rev. N). ===
# === Update #087 — ALUR BARU "SIMPAN DULU BARU TERBIT": endpoint menerima
# PAYLOAD FORM REVISI (body optional). Frontend membuka form revisi
# ter-prefill dari dokumen asal (tanpa memanggil API apa pun) — dokumen
# revisi + penguncian dokumen asal (DIREVISI) hanya terjadi saat payload
# dikirim di sini (klik Simpan di form revisi). ===
@router.post("/penawaran/{penawaran_id}/revisi", response_model=PenawaranResponse, status_code=status.HTTP_201_CREATED)
def revisi_penawaran(
    penawaran_id: UUID,
    data_in: PenawaranRevisiCreate | None = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat dokumen REVISI penawaran — Update #032 (revisi #086/#087).

    - Guard: hanya penawaran berstatus SELESAI (final). DRAFT (legacy
      pra-#086) cukup diedit langsung; DIREVISI/DIBATALKAN ditolak.
    - BODY OPSIONAL (Update #087):
      * DENGAN payload → isi revisi dari FORM revisi (tanggal, termin,
        alamat, keterangan, item & nama item, harga, diskon nominal,
        biaya tambahan, diskon global, kartu pajak PPN/PPh23 — semua bisa
        diubah; pelanggan & No Quotation terkunci). Totals dihitung ulang.
      * TANPA payload (legacy) → revisi salin-utuh dari dokumen asal.
    - Dokumen BARU dibuat: No Quotation SAMA + penanda revisi
      (revisi_ke+1; tampil "Rev. N" dengan N = revisi_ke − 1 → revisi
      PERTAMA tampil "Rev. 1" — Update #087), status === Update #086 —
      SELESAI (final, mirror create) ===.
    - Dokumen asal berubah jadi DIREVISI (terkunci — tidak bisa dipakai
      buat SO / diedit; jejak harga lama utuh untuk audit).
    """
    try:
        return penawaran_service.create_revisi(
            db, penawaran_id, current_user,
            tanggal=data_in.tanggal if data_in else None,
            berlaku_hingga=data_in.berlaku_hingga if data_in else None,
            syarat_bayar_id=data_in.syarat_bayar_id if data_in else None,
            alamat_pengiriman=data_in.alamat_pengiriman if data_in else None,
            keterangan=data_in.keterangan if data_in else None,
            mata_uang=data_in.mata_uang if data_in else None,
            diskon_global=data_in.diskon_global if data_in else None,
            ppn=data_in.ppn if data_in else None,
            ppn_applicable=data_in.ppn_applicable if data_in else None,
            pph23=data_in.pph23 if data_in else None,
            pph23_applicable=data_in.pph23_applicable if data_in else None,
            details_data=[d.model_dump() for d in data_in.details] if (data_in and data_in.details is not None) else None,
            biaya_data=[b.model_dump() for b in data_in.biaya_tambahan] if (data_in and data_in.biaya_tambahan is not None) else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.post("/penawaran/{penawaran_id}/to-sales-order")
def convert_penawaran_to_sales_order(
    penawaran_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Konversi Penawaran menjadi Sales Order (Update #3, revisi #032).

    - Guard: penawaran berstatus DRAFT/DIPROSES/**SELESAI** — Update #032
      REPEAT ORDER: SELESAI tetap bisa dikonversi LAGI (SO baru tiap kali;
      penawaran tidak "hangus"). DIREVISI/DIBATALKAN → 400.
    - Item BEBAS diteruskan ke SO sebagai item bebas (tanpa membuat master
      barang — Update #032; perilaku #031 yang auto-create DIHAPUS).
    - === Update #094 — SO hasil konversi kini berhenti di DRAFT (tidak lagi
      langsung difinalisasi; paritas jalur form). Finalisasi lewat POST
      /sales-order/{id}/finalize. SO tetap di-link ke penawaran
      (penawaran_id) dan penawaran tetap dinaikkan ke SELESAI. ===
    - Return: {"salesOrderId": str, "noPesanan": str}.
    """
    try:
        so = penawaran_service.convert_to_so(db, penawaran_id, current_user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"salesOrderId": str(so.id), "noPesanan": so.no_pesanan}


# ==========================================
# TUKAR FAKTUR (proof of receipt — Update #4)
# ==========================================

@router.get("/tukar-faktur", response_model=PaginatedResponse[TukarFakturResponse])
def get_tukar_faktur_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: str | None = Query(None, description="Cari berdasarkan no tukar faktur, nama pelanggan"),
    status_filter: str | None = Query(None, alias="status", description="Filter status"),
    pelanggan_id: UUID | None = Query(None, description="Filter pelanggan"),
    tanggal_from: date | None = Query(None, description="Filter tanggal mulai"),
    tanggal_to: date | None = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Tukar Faktur dengan filter dan pagination."""
    data, total = tukar_faktur_service.get_tukar_faktur_list(
        db, skip=skip, limit=limit, search=search,
        status=status_filter, pelanggan_id=pelanggan_id,
        tanggal_from=tanggal_from, tanggal_to=tanggal_to,
    )
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/tukar-faktur", response_model=TukarFakturResponse, status_code=status.HTTP_201_CREATED)
def create_tukar_faktur(
    data_in: TukarFakturCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Tukar Faktur baru dari Sales Invoice.

    Tanpa jurnal, tanpa stok, tanpa workflow (tidak ada direct_complete) —
    status DRAFT; snapshot header + copy detail diambil dari invoice.
    """
    try:
        return tukar_faktur_service.create_tukar_faktur(
            db=db,
            tanggal=data_in.tanggal,
            sales_invoice_id=data_in.sales_invoice_id,
            keterangan=data_in.keterangan,
            created_by=current_user.id,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/tukar-faktur/{tf_id}", response_model=TukarFakturResponse)
def get_tukar_faktur_detail(
    tf_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Tukar Faktur."""
    item = tukar_faktur_service.get_tukar_faktur_by_id(db, tf_id)
    if not item:
        raise HTTPException(status_code=404, detail="Tukar Faktur tidak ditemukan")
    return item


@router.put("/tukar-faktur/{tf_id}", response_model=TukarFakturResponse)
def update_tukar_faktur(
    tf_id: UUID,
    data_in: TukarFakturUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update Tukar Faktur (hanya status DRAFT; header-only tanggal/keterangan)."""
    item = tukar_faktur_service.get_tukar_faktur_by_id(db, tf_id)
    if not item:
        raise HTTPException(status_code=404, detail="Tukar Faktur tidak ditemukan")

    update_data = _service_kwargs(
        tukar_faktur_service.update_tukar_faktur, data_in.model_dump(exclude_unset=True)
    )
    try:
        return tukar_faktur_service.update_tukar_faktur(db, db_obj=item, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/tukar-faktur/{tf_id}/selesaikan")
def selesaikan_tukar_faktur(
    tf_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Tandai Tukar Faktur SELESAI (manual, tanpa workflow).

    Guard: hanya DRAFT (panggil kedua kali → 400).
    Return: {"id": str, "noTukarFaktur": str}.
    """
    item = tukar_faktur_service.get_tukar_faktur_by_id(db, tf_id)
    if not item:
        raise HTTPException(status_code=404, detail="Tukar Faktur tidak ditemukan")
    try:
        tf = tukar_faktur_service.selesaikan_tukar_faktur(db, db_obj=item)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"id": str(tf.id), "noTukarFaktur": tf.no_tukar_faktur}


@router.post("/tukar-faktur/{tf_id}/cancel")
def cancel_tukar_faktur(
    tf_id: UUID,
    payload: HardDeleteRequest | None = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Hapus permanen Tukar Faktur (hard delete).

    Dokumen + rincian dihapus dari database (tanpa jurnal/stok — tidak ada
    efek samping); jejak lengkap tersimpan di log dokumen terhapus (Histori).
    """
    try:
        return cancel_document(
            db, 'tukar_faktur', tf_id, current_user,
            reason=payload.reason if payload else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
