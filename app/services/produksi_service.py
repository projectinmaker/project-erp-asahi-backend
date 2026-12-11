"""Service modul Produksi — Request Order Part (pre-PO dari Engineering).

Dokumen ringan non-finansial (tidak posting jurnal / tidak menggerakkan stok).
Workflow (update ASAHI #003; #085):
    form diisi → Simpan Draft (DRAFT) / "Buat ROP" → PROSES (MASIH BISA
    DIEDIT — tiap simpan edit menaikkan kolom rev, tampil "Rev.N") →
    SELESAI OTOMATIS saat SEMUA item sudah dibelanjakan PO aktif
    (status PO != DIBATALKAN — termasuk draft; Opsi A #085) atau stok gudang
    mencukupi. DIBUAT = legacy pra-#085 — dianggap SELESAI (tanpa migrasi
    data). Cancel/Hapus = hard delete + snapshot ke deleted_document_log
    (konvensi ERP Asahi).

Update #085 juga:
- auto-link master barang via ID PART (kolom picker master DIHAPUS dari
  form; baris dengan ID PART yang cocok kode barang master ter-link
  otomatis → stok gudang tetap terbaca di modul Pembelian → Detail ROP);
- kolom hitungan "x/y item dibelanjakan PO" untuk daftar/dashboard
  (tampil untuk semua status);
- supplier per baris item dikirim ulang oleh form (kolom supplier
  dikembalikan — pernah dihapus di #066).
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, List, Tuple, Any, Dict
from uuid import UUID

from loguru import logger
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.models.master.barang import Barang  # Hotfix #038: class-bound utk joinedload satuan
from app.models.master.pelanggan import Pelanggan
from app.models.master.supplier import Supplier
# === Update #094 — + StatusPenjualan (filter SO DRAFT di opsi ROP). ===
from app.models.transaksi.penjualan.sales_order import SalesOrder, StatusPenjualan
from app.models.transaksi.produksi.request_order_part import (
    RequestOrderPart, RequestOrderPartItem, StatusRequestOrderPart,
)
from app.models.transaksi.deleted_document_log import DeletedDocumentLog
from app.services.accounting_control import atomic_accounting_write
from app.utils.nomor_dokumen import get_nomor_dokumen_tahunan


# ==========================================
# HELPER
# ==========================================
def _status_value(obj) -> str:
    return getattr(getattr(obj, "status", None), "value", getattr(obj, "status", "")) or ""


def format_no_rop_display(rop) -> str:
    """Nomor ROP tampilan #085: dasar + " Rev.N" (rev > 0), contoh
    "ROP ASI/2026/001 Rev.2". Rev 0 → tanpa suffix (belum pernah diedit)."""
    base = getattr(rop, "no_rop", "") or ""
    try:
        rev = int(getattr(rop, "rev", 0) or 0)
    except (TypeError, ValueError):
        rev = 0
    return f"{base} Rev.{rev}" if rev > 0 else base


def _resolve_so_pelanggan(db: Session, sales_order_id: UUID) -> SalesOrder:
    """Pastikan SO ada dan punya pelanggan (customer ROP ditarik dari SO)."""
    so = db.query(SalesOrder).filter(SalesOrder.id == sales_order_id).first()
    if not so:
        raise ValueError("Sales Order tidak ditemukan")
    if not so.pelanggan_id:
        raise ValueError("Sales Order tidak memiliki pelanggan (customer tidak bisa ditarik)")
    return so


def _autolink_barang_by_id_part(db: Session, items: List[Dict[str, Any]]) -> None:
    """=== Update #085 — auto-link master barang via ID PART (Opsi A). ===

    Kolom picker MASTER BARANG dihapus dari form ROP; baris tetap ter-link
    ke master barang otomatis bila ID PART yang diinput cocok dengan KODE
    barang master (pencocokan case-insensitive, prioritas barang AKTIF).
    Baris tanpa kecocokan → tetap item bebas (barang_id NULL — stok
    dianggap 0; barang masternya bisa di-auto-create nanti saat PO dibuat,
    perilaku #037 yang tidak berubah). Link eksplisit (payload API lama
    yang masih mengirim barang_id) tetap menang — tidak ditimpa.
    """
    kodes = set()
    for it in items or []:
        if it.get("barang_id"):
            continue  # link eksplisit tetap dipakai
        kode = (it.get("id_part") or "").strip().upper()
        if kode:
            kodes.add(kode)
    if not kodes:
        return
    rows = (
        db.query(Barang.id, Barang.kode, Barang.status)
        .filter(func.upper(Barang.kode).in_(kodes))
        .all()
    )
    by_kode: Dict[str, Any] = {}
    for r in rows:
        k = (r.kode or "").strip().upper()
        if not k:
            continue
        prev = by_kode.get(k)
        # kode master umumnya unik — bila duplikat, prioritas AKTIF lalu first
        if prev is None or (r.status == "AKTIF" and prev[1] != "AKTIF"):
            by_kode[k] = (r.id, r.status)
    if not by_kode:
        return
    for it in items:
        if it.get("barang_id"):
            continue
        kode = (it.get("id_part") or "").strip().upper()
        if kode and kode in by_kode:
            it["barang_id"] = by_kode[kode][0]


def _validate_items(db: Session, items: Optional[List[Dict[str, Any]]]) -> None:
    """Validasi ringan daftar item sebelum disimpan.

    Update #037: ``barang_id`` (opsional) harus merujuk barang master yang
    ada — baris ber-link membaca stok gudang secara akurat di modul
    Pembelian → Detail ROP. (#085: barang_id kini mayoritas hasil auto-link
    ID PART — tetap divalidasi.)
    """
    if items is None:
        return
    barang_ids = set()
    for idx, it in enumerate(items, start=1):
        qty = it.get("qty")
        if qty is not None and Decimal(str(qty)) < 0:
            raise ValueError(f"Qty baris {idx} tidak boleh negatif")
        qs = it.get("qs")
        if qs is not None and len(str(qs)) > 100:
            raise ValueError(f"QS baris {idx} maksimal 100 karakter")
        bid = it.get("barang_id")
        if bid:
            barang_ids.add(bid)
    if barang_ids:
        found = {
            row.id
            for row in db.query(Barang.id).filter(Barang.id.in_(barang_ids)).all()
        }
        missing = barang_ids - found
        if missing:
            raise ValueError("Barang master yang dipilih pada baris part tidak ditemukan")


def _merge_items(db: Session, rop: RequestOrderPart, items: List[Dict[str, Any]]) -> None:
    """=== Update #099 — PATCH baris item per-baris (pengganti replace-total
    saat ROP diedit; dipakai update_request_order_part). ===

    Payload baris yang membawa `id` baris item yang sudah ada → baris itu
    DI-UPDATE di tempat — ID baris dipertahankan sehingga link PO detail
    (rop_item_id) dan hitungan "dibelanjakan" modul Pembelian → Detail ROP
    tetap utuh saat ROP PROSES (diterbitkan) diedit setelah sebagian item
    dibelanjakan (case user: 100 item, 95 dibelanjakan, 5 menggantung).
    Baris tanpa `id` (atau id tak dikenal/dipakai ganda) = baris BARU.

    Baris lama yang TIDAK dikirim lagi:
    - belum dibelanjakan PO aktif → dihapus;
    - sudah dibelanjakan PO aktif → DITOLAK dengan pesan jelas (baris itu
      harus tetap ada selama PO penautnya aktif).

    Urutan `no` di-renumber sesuai urutan payload (mulai 1). Auto-link
    master barang via ID PART tetap jalan (#085) untuk semua baris.
    """
    _autolink_barang_by_id_part(db, items)
    _validate_items(db, items)

    existing = {it.id: it for it in rop.items}
    bought = _bought_qty_map(db, list(existing.keys())) if existing else {}

    incoming_ids = set()
    for it in items:
        rid = it.get("id")
        if rid is not None:
            incoming_ids.add(rid)

    # 1) Guard: baris lama yang hilang dari payload namun sudah dibelanjakan.
    blocked = [
        (old, bought.get(item_id, Decimal("0")))
        for item_id, old in existing.items()
        if item_id not in incoming_ids and bought.get(item_id, Decimal("0")) > 0
    ]
    if blocked:
        detil = "; ".join(
            f"no.{old.no} (ID PART '{old.id_part or '-'}', terbelanja {qty})"
            for old, qty in blocked[:3]
        )
        if len(blocked) > 3:
            detil += f"; …dan {len(blocked) - 3} baris lainnya"
        raise ValueError(
            "Baris berikut sudah dibelanjakan PO aktif sehingga tidak bisa "
            f"dihapus dari ROP: {detil}. Batalkan/hapus PO penautnya dulu, "
            "atau biarkan barisnya tetap ada."
        )

    # 2) Hapus baris lama yang tidak dibelanjakan (tidak ada di payload).
    for item_id, old in list(existing.items()):
        if item_id not in incoming_ids:
            rop.items.remove(old)
    db.flush()

    # 3) Update di tempat / tambah baris baru — urut sesuai payload.
    final_rows: List[RequestOrderPartItem] = []
    used_ids = set()
    for it in items:
        rid = it.get("id")
        obj = None
        if rid is not None and rid not in used_ids:
            obj = existing.get(rid)
            if obj is not None:
                used_ids.add(rid)
        if obj is None:
            obj = RequestOrderPartItem(no=0)
            rop.items.append(obj)
        obj.barang_id = (it.get("barang_id") or None)
        obj.id_part = (it.get("id_part") or None)
        obj.description = (it.get("description") or None)
        obj.material = (it.get("material") or None)
        obj.qty = Decimal(str(it.get("qty") or 0))
        obj.qs = (it.get("qs") or None)
        obj.supplier_id = it.get("supplier_id")
        obj.keterangan_order = (it.get("keterangan_order") or None)
        obj.keterangan_stok = (it.get("keterangan_stok") or None)
        final_rows.append(obj)
    db.flush()

    # 4) Renumber sesuai urutan payload (mulai 1).
    for idx, obj in enumerate(final_rows, start=1):
        obj.no = idx


def _attach_dibeli_qty(db: Session, rop: RequestOrderPart) -> None:
    """=== Update #099 — info per-baris untuk response API: qty yang sudah
    dibelanjakan PO aktif menaut baris tersebut (atribut transient
    `dibeli_qty`, mengikuti pola transient total_item/item_dibelanjakan
    #085). Dipakai form FE menandai baris yang sudah dibelanjakan — baris
    itu tidak boleh dihapus saat edit ROP PROSES. ==="""
    items = list(getattr(rop, "items", []) or [])
    if not items:
        return
    bought = _bought_qty_map(db, [it.id for it in items])
    for it in items:
        it.dibeli_qty = bought.get(it.id, Decimal("0"))


def _serialize_item(item: RequestOrderPartItem) -> Dict[str, Any]:
    # Update #037 — info master barang (stok gudang akurat) ikut terserialisasi
    # untuk form/view ROP; baris tanpa link → barang None (stok dianggap 0).
    barang = getattr(item, "barang", None)
    return {
        "no": item.no,
        "barang_id": str(item.barang_id) if item.barang_id else None,
        "barang": (
            {
                "id": str(barang.id),
                "kode": barang.kode,
                "nama": barang.nama,
                "stok": int(barang.stok or 0),
                "satuan_nama": (barang.satuan.nama if getattr(barang, "satuan", None) else None),
            }
            if barang
            else None
        ),
        "id_part": item.id_part,
        "description": item.description,
        "material": item.material,
        "qty": str(item.qty) if item.qty is not None else None,
        "qs": item.qs,
        "supplier_id": str(item.supplier_id) if item.supplier_id else None,
        "keterangan_order": item.keterangan_order,
        "keterangan_stok": item.keterangan_stok,
    }


def _build_snapshot(rop: RequestOrderPart) -> Dict[str, Any]:
    """Snapshot JSON untuk deleted_document_log (jejak audit hard delete)."""
    return {
        "no_rop": rop.no_rop,
        "rev": int(getattr(rop, "rev", 0) or 0),
        "tanggal": rop.tanggal.isoformat() if rop.tanggal else None,
        "project_name": rop.project_name,
        "model": rop.model,
        "sales_order_id": str(rop.sales_order_id),
        "pelanggan_id": str(rop.pelanggan_id),
        "catatan": rop.catatan,
        "dibuat_oleh": rop.dibuat_oleh,
        "diperiksa_oleh": rop.diperiksa_oleh,
        "diketahui_oleh": rop.diketahui_oleh,
        "disetujui_oleh": rop.disetujui_oleh,
        "status": _status_value(rop),
        "created_by": str(rop.created_by),
        "items": [_serialize_item(i) for i in rop.items],
    }


# ==========================================
# === Update #085 — HITUNGAN DIBELANJAKAN PO & AUTO-SELESAI ===
# ==========================================
def _bought_qty_map(db: Session, item_ids: List[UUID]) -> Dict[UUID, Decimal]:
    """=== Update #099 — {item_id: qty dibelanjakan PO aktif} ===

    Σ qty baris PO yang menaut item ROP (rop_item_id), PO berstatus BUKAN
    DIBATALKAN (semua PO non-BATAL dihitung termasuk DRAFT — kriteria SAMA
    dengan _rop_coverage_map #085). Item tanpa link → 0.
    Dipakai _rop_coverage_map (refactor #099, perilaku tak berubah),
    _merge_items (guard hapus baris yang sudah dibelanjakan) dan
    _attach_dibeli_qty (info per-baris untuk form FE).
    """
    from app.models.transaksi.pembelian.purchase_order import PurchaseOrder
    from app.models.detail.purchase_order_detail import PurchaseOrderDetail
    from app.models.transaksi.penjualan.sales_order import StatusPenjualan

    if not item_ids:
        return {}
    rows = (
        db.query(
            PurchaseOrderDetail.rop_item_id,
            func.sum(PurchaseOrderDetail.qty),
        )
        .join(PurchaseOrder, PurchaseOrderDetail.purchase_order_id == PurchaseOrder.id)
        .filter(
            PurchaseOrderDetail.rop_item_id.in_(item_ids),
            PurchaseOrder.status != StatusPenjualan.DIBATALKAN,
        )
        .group_by(PurchaseOrderDetail.rop_item_id)
        .all()
    )
    return {r.rop_item_id: Decimal(str(r[1] or 0)) for r in rows if r.rop_item_id}


def _rop_coverage_map(db: Session, rop_ids: List[UUID]) -> Dict[UUID, Tuple[int, int]]:
    """{rop_id: (total_item, item_dibelanjakan)} — kriteria SAMA dengan
    daftar belanja modul Pembelian → Detail ROP (#037):

    item dihitung DIBELANJAKAN bila seluruh kekurangannya (qty diminta −
    stok gudang master barang) sudah tertutup qty baris PO AKTIF (status
    != DIBATALKAN — SEMUA PO non-BATAL ikut dihitung termasuk DRAFT;
    Opsi A #085) ATAU stok gudang mencukupi (tidak perlu belanja).

    Derived (tidak ada kolom status tersimpan): PO dibatalkan / barisnya
    dihapus otomatis mengembalikan item ke "belum dibelanjakan".
    (#099 — query Σ dibelanjakan dipindah ke _bought_qty_map, perilaku sama.)
    """
    if not rop_ids:
        return {}
    rows = (
        db.query(
            RequestOrderPartItem.id,
            RequestOrderPartItem.request_order_part_id,
            RequestOrderPartItem.qty,
            Barang.stok,
        )
        .outerjoin(Barang, RequestOrderPartItem.barang_id == Barang.id)
        .filter(RequestOrderPartItem.request_order_part_id.in_(rop_ids))
        .all()
    )
    if not rows:
        return {}
    item_ids = [r.id for r in rows]
    bought = _bought_qty_map(db, item_ids)
    result: Dict[UUID, List[int]] = {}
    for r in rows:
        agg = result.setdefault(r.request_order_part_id, [0, 0])
        agg[0] += 1
        qty = Decimal(str(r.qty or 0))
        stok = int(r.stok or 0)
        kekurangan = (qty - stok) if (qty > stok) else Decimal("0")
        sudah = Decimal(str(bought.get(r.id, 0) or 0))
        if kekurangan <= 0 or (kekurangan - sudah) <= 0:
            agg[1] += 1
    return {k: (v[0], v[1]) for k, v in result.items()}


def sync_rop_status_from_po_changes(db: Session, rop_item_ids: List[Optional[UUID]]) -> None:
    """=== Update #085 — sinkron status ROP setelah baris PO berubah. ===

    Dipanggil dari pembelian_service (create/update/cancel PO — termasuk PO
    draft hasil Detail ROP) dan hard_delete_service (PO dihapus permanen),
    serta setelah item ROP difinalisasi/diganti. Aturan:

    - SEMUA item dibelanjakan (total > 0 dan x == y) → status SELESAI
      (termasuk upgrade legacy DIBUAT → SELESAI);
    - belum lengkap & status SELESAI → kembali PROSES (mis. PO pembelanjakan
      dibatalkan/dihapus);
    - PROSES belum lengkap → tetap; DIBUAT legacy belum lengkap → tetap
      (dianggap selesai di tampilan — tidak diubah, data lama tidak reset);
    - DRAFT tidak pernah disentuh.

    Aman dipanggil berulang (idempotent); item yang sudah terhapus (ROP
    diedit — baris PO lama di-SET NULL) otomatis ter-filter.
    """
    ids = [i for i in (rop_item_ids or []) if i]
    if not ids:
        return
    pairs = (
        db.query(RequestOrderPartItem.id, RequestOrderPartItem.request_order_part_id)
        .filter(RequestOrderPartItem.id.in_(ids))
        .all()
    )
    rop_ids = {p.request_order_part_id for p in pairs}
    if not rop_ids:
        return
    rops = db.query(RequestOrderPart).filter(RequestOrderPart.id.in_(rop_ids)).all()
    coverage = _rop_coverage_map(db, list(rop_ids))
    changed = False
    for rop in rops:
        status = _status_value(rop)
        if status == "DRAFT":
            continue
        total, done = coverage.get(rop.id, (0, 0))
        lengkap = total > 0 and done >= total
        if lengkap and status in ("PROSES", "DIBUAT"):
            rop.status = StatusRequestOrderPart.SELESAI
            changed = True
            logger.info(
                f"[#085] ROP {rop.no_rop} → SELESAI otomatis "
                f"({done}/{total} item dibelanjakan PO)"
            )
        elif not lengkap and status == "SELESAI":
            rop.status = StatusRequestOrderPart.PROSES
            changed = True
            logger.info(
                f"[#085] ROP {rop.no_rop} → PROSES kembali "
                f"(dibelanjakan {done}/{total} — cakupan PO berkurang)"
            )
    if changed:
        db.commit()


# ==========================================
# QUERY
# ==========================================
def get_request_order_part_list(
    db: Session,
    skip: int = 0,
    limit: int = 100,
    search: Optional[str] = None,
    status: Optional[str] = None,
    sales_order_id: Optional[UUID] = None,
    tanggal_from: Optional[datetime] = None,
    tanggal_to: Optional[datetime] = None,
) -> Tuple[List[RequestOrderPart], int]:
    query = (
        db.query(RequestOrderPart)
        .join(SalesOrder, RequestOrderPart.sales_order_id == SalesOrder.id)
        .join(Pelanggan, RequestOrderPart.pelanggan_id == Pelanggan.id)
        .options(
            joinedload(RequestOrderPart.sales_order),
            joinedload(RequestOrderPart.pelanggan),
            joinedload(RequestOrderPart.creator),
        )
    )
    if search:
        like = f"%{search}%"
        query = query.filter(
            or_(
                RequestOrderPart.no_rop.ilike(like),
                RequestOrderPart.project_name.ilike(like),
                RequestOrderPart.model.ilike(like),
                SalesOrder.no_pesanan.ilike(like),
                Pelanggan.nama.ilike(like),
            )
        )
    if status:
        # === Update #085 — filter status; "SELESAI" mengikutkan legacy
        # DIBUAT (dianggap selesai, tanpa migrasi data). ===
        status_u = (status or "").upper()
        if status_u == "SELESAI":
            query = query.filter(
                RequestOrderPart.status.in_([
                    StatusRequestOrderPart.SELESAI,
                    StatusRequestOrderPart.DIBUAT,
                ])
            )
        else:
            query = query.filter(RequestOrderPart.status == StatusRequestOrderPart(status_u))
    if sales_order_id:
        query = query.filter(RequestOrderPart.sales_order_id == sales_order_id)
    if tanggal_from:
        query = query.filter(RequestOrderPart.tanggal >= tanggal_from)
    if tanggal_to:
        query = query.filter(RequestOrderPart.tanggal <= tanggal_to)

    total = query.distinct().count()
    rows = (
        query.order_by(RequestOrderPart.tanggal.desc(), RequestOrderPart.created_at.desc())
        .offset(skip).limit(limit).all()
    )

    # === Update #085 — total_item + item_dibelanjakan ("x/y item") dalam
    # satu hit coverage (tampil untuk semua status; hindari N+1). ===
    if rows:
        coverage = _rop_coverage_map(db, [r.id for r in rows])
        for r in rows:
            total_item, dibelanjakan = coverage.get(r.id, (0, 0))
            r.total_item = total_item            # attr transien untuk response
            r.item_dibelanjakan = dibelanjakan    # attr transien untuk response
    return rows, total


def get_request_order_part_by_id(db: Session, rop_id: UUID) -> Optional[RequestOrderPart]:
    item = (
        db.query(RequestOrderPart)
        .options(
            # Update #037 — ikut load master barang (+satuan) per baris supaya
            # info stok gudang terserialisasi tanpa N+1.
            joinedload(RequestOrderPart.items).joinedload(RequestOrderPartItem.supplier),
            # Hotfix #038 — SQLAlchemy 2.x menolak string pada joinedload;
            # wajib class-bound attribute (Barang.satuan).
            joinedload(RequestOrderPart.items)
            .joinedload(RequestOrderPartItem.barang)
            .joinedload(Barang.satuan),
            joinedload(RequestOrderPart.sales_order),
            joinedload(RequestOrderPart.pelanggan),
            joinedload(RequestOrderPart.creator),
        )
        .filter(RequestOrderPart.id == rop_id)
        .first()
    )
    # === Update #085 — hitungan "x/y item dibelanjakan PO" ikut di detail
    # (dipakai form view/edit menampilkan progres belanja).
    # === Update #099 — plus info per-baris `dibeli_qty` (qty dibelanjakan
    # PO aktif menaut baris itu — dipakai form mengunci baris dari hapus). ===
    if item:
        total_item, dibelanjakan = _rop_coverage_map(db, [item.id]).get(item.id, (0, 0))
        item.total_item = total_item
        item.item_dibelanjakan = dibelanjakan
        _attach_dibeli_qty(db, item)
    return item


def get_request_order_part_options(db: Session, limit_so: int = 200, limit_barang: int = 500) -> Dict[str, Any]:
    """Dropdown form ROP dalam satu endpoint (update ASAHI #018).

    Role Staf Engineering kini HANYA membawa permission produksi — form ROP
    tetap membutuhkan daftar SO aktif (customer ditarik otomatis dari SO) dan
    supplier aktif (kolom SUPPLIER per baris part — dikembalikan di #085).
    Endpoint ini menggantikan dua panggilan lama (GET /penjualan/sales-order
    + /master/supplier-dropdown) sehingga modul produksi mandiri tanpa
    membuka akses modul lain.

    Update #037: + daftar barang master AKTIF — dipakai picker master per
    baris part (kolom picker DIHAPUS dari form di #085; data tetap
    dikirim demi kompatibilitas API — tidak dimuat form baru).

    === Update #094 — SO DRAFT tidak lagi ditawarkan (paritas
    /penjualan/sales-order/tersedia #068): SO kini berhenti di DRAFT saat
    disimpan (draft-first) dan baru "layak ditarik" modul lain setelah
    difinalisasi (tombol Finalisasi di daftar SO). ROP mewakili permintaan
    part untuk pesanan yang SUDAH dikonfirmasi — pilih SO final. ROP lama
    yang menaut SO tertentu tetap utuh (hanya pilihan baru yang difilter). ===
    """
    sos = (
        db.query(SalesOrder)
        .options(joinedload(SalesOrder.pelanggan))
        .filter(
            SalesOrder.status.notin_(
                [StatusPenjualan.DIBATALKAN, StatusPenjualan.DRAFT]
            )
        )
        .order_by(SalesOrder.tanggal.desc())
        .limit(limit_so)
        .all()
    )
    suppliers = (
        db.query(Supplier)
        .filter(Supplier.status == "AKTIF")
        .order_by(Supplier.nama)
        .all()
    )
    barangs = (
        db.query(Barang)
        .filter(Barang.status == "AKTIF")
        .order_by(Barang.kode)
        .limit(limit_barang)
        .all()
    )
    return {
        "sales_orders": [
            {
                "id": str(so.id),
                "no_pesanan": so.no_pesanan,
                "customer_po_number": so.customer_po_number,
                "tanggal": so.tanggal,
                "status": getattr(so.status, "value", so.status) if so.status else None,
                "pelanggan": (
                    {"id": str(so.pelanggan.id), "kode": so.pelanggan.kode, "nama": so.pelanggan.nama}
                    if so.pelanggan
                    else None
                ),
            }
            for so in sos
        ],
        "suppliers": [
            {"id": str(s.id), "kode": s.kode, "nama": s.nama} for s in suppliers
        ],
        "barangs": [
            {
                "id": str(b.id),
                "kode": b.kode,
                "nama": b.nama,
                "stok": int(b.stok or 0),
                "satuan_id": str(b.satuan_id) if b.satuan_id else None,
                "harga_pokok": str(b.harga_pokok or 0),
            }
            for b in barangs
        ],
    }


def get_request_order_part_export_rows(
    db: Session,
    status: Optional[str] = None,
    sales_order_id: Optional[UUID] = None,
) -> List[Dict[str, Any]]:
    """=== Update #085 — baris JSON daftar ROP untuk export PDF (mirror
    pola export-rows Pesanan Pembelian #080: FE merender tabel off-screen →
    generatePDF A4 landscape). Mengikuti filter aktif (status/SO) seperti
    export Excel. Satu baris = satu ROP (ringkasan, termasuk kolom
    Dibelanjakan PO "x/y" + Rev + status tampilan). ===
    """
    rows, _total = get_request_order_part_list(
        db, skip=0, limit=1_000_000, status=status, sales_order_id=sales_order_id,
    )
    out: List[Dict[str, Any]] = []
    for r in rows:
        so = r.sales_order
        pel = r.pelanggan
        status_val = _status_value(r)
        out.append({
            "no_so": (so.no_pesanan if so else None),
            "no_rop": format_no_rop_display(r),
            "tanggal": r.tanggal.strftime("%d/%m/%Y") if r.tanggal else None,
            "project_name": r.project_name,
            "model": r.model,
            "customer": (f"{pel.kode} - {pel.nama}" if pel else None),
            "total_item": int(getattr(r, "total_item", 0) or 0),
            "item_dibelanjakan": int(getattr(r, "item_dibelanjakan", 0) or 0),
            # DIBUAT (legacy) dinormalisasi jadi SELESAI di output export.
            "status": ("SELESAI" if status_val == "DIBUAT" else status_val),
            "rev": int(getattr(r, "rev", 0) or 0),
        })
    return out


# ==========================================
# WRITE
# ==========================================
@atomic_accounting_write
def create_request_order_part(
    db: Session,
    tanggal: datetime,
    project_name: str,
    sales_order_id: UUID,
    items: List[Dict[str, Any]],
    created_by: UUID,
    model: Optional[str] = None,
    catatan: Optional[str] = None,
    dibuat_oleh: Optional[str] = None,
    diperiksa_oleh: Optional[str] = None,
    diketahui_oleh: Optional[str] = None,
    disetujui_oleh: Optional[str] = None,
) -> RequestOrderPart:
    """Buat ROP baru — no_rop otomatis "ROP ASI/YYYY/NNN" (sequence tahunan).

    Customer (pelanggan_id) ditarik dari Sales Order yang dipilih.
    Update #085 — auto-link master barang via ID PART per baris.
    """
    if not project_name or not project_name.strip():
        raise ValueError("Project Name wajib diisi")
    so = _resolve_so_pelanggan(db, sales_order_id)
    _autolink_barang_by_id_part(db, items)
    _validate_items(db, items)
    if not items:
        raise ValueError("Minimal 1 baris part diperlukan")

    # === Update ASAHI #019 — prefix & kode perusahaan via Preferensi ===
    # (doc_type REQUEST_ORDER_PART; fallback "ROP" — perilaku lama bila belum diubah).
    no_rop = get_nomor_dokumen_tahunan(
        db, RequestOrderPart, prefix="ROP", no_column="no_rop", tanggal=tanggal,
        doc_type="REQUEST_ORDER_PART",
    )

    rop = RequestOrderPart(
        no_rop=no_rop,
        rev=0,
        tanggal=tanggal,
        project_name=project_name.strip(),
        model=(model or None),
        sales_order_id=so.id,
        pelanggan_id=so.pelanggan_id,
        catatan=catatan,
        dibuat_oleh=dibuat_oleh,
        diperiksa_oleh=diperiksa_oleh,
        diketahui_oleh=diketahui_oleh,
        disetujui_oleh=disetujui_oleh,
        status=StatusRequestOrderPart.DRAFT,
        created_by=created_by,
    )
    db.add(rop)
    db.flush()
    for idx, it in enumerate(items, start=1):
        rop.items.append(RequestOrderPartItem(
            no=idx,
            # Update #037 — link opsional ke master barang (stok akurat);
            # #085 — hasil auto-link ID PART (bila cocok master).
            barang_id=(it.get("barang_id") or None),
            id_part=(it.get("id_part") or None),
            description=(it.get("description") or None),
            material=(it.get("material") or None),
            qty=Decimal(str(it.get("qty") or 0)),
            qs=(it.get("qs") or None),
            supplier_id=it.get("supplier_id"),
            keterangan_order=(it.get("keterangan_order") or None),
            keterangan_stok=(it.get("keterangan_stok") or None),
        ))
    db.commit()
    db.refresh(rop)
    logger.info(f"ROP dibuat: {no_rop} (project={project_name}, SO={so.no_pesanan})")
    # === Update #099 — response konsisten menyertakan dibeli_qty per baris
    # (ROP baru selalu 0 — barisnya belum bisa dibelanjakan PO). ===
    _attach_dibeli_qty(db, rop)
    return rop


@atomic_accounting_write
def update_request_order_part(
    db: Session,
    db_obj: RequestOrderPart,
    tanggal: Optional[datetime] = None,
    project_name: Optional[str] = None,
    model: Optional[str] = None,
    sales_order_id: Optional[UUID] = None,
    catatan: Optional[str] = None,
    dibuat_oleh: Optional[str] = None,
    diperiksa_oleh: Optional[str] = None,
    diketahui_oleh: Optional[str] = None,
    disetujui_oleh: Optional[str] = None,
    items: Optional[List[Dict[str, Any]]] = None,
    **kwargs,
) -> RequestOrderPart:
    """Update ROP — DRAFT dan PROSES (update #085; SELESAI/DIBUAT terkunci).

    Semua user yang mengakses modul Produksi boleh edit (permission
    production.request_order_part.edit — dipetakan endpoint PUT).

    Tiap simpan edit SAAT STATUS PROSES menaikkan rev (nomor dasar tetap;
    tampil "ROP ASI/2026/001 Rev.1" → "Rev.2" dst. Belum pernah diedit =
    tanpa Rev). Edit saat DRAFT tidak menaikkan rev (dokumen belum terbit).

    Bila sales_order_id diganti, pelanggan_id ditarik ulang dari SO baru.
    Field signature (dibuat_oleh dst.) dikirim eksplisit agar bisa di-clear
    dengan null (pola exclude_unset di endpoint meneruskan hanya yang berubah).

    === Update #099 — `items` kini PATCH PER-BARIS (bukan replace-total):
    baris payload ber-id baris item yang sudah ada → di-update DI TEMPAT
    (link PO rop_item_id terjaga — aman untuk ROP PROSES yang sebagian
    itemnya sudah dibelanjakan PO); baris tanpa id → DITAMBAH; baris lama
    yang hilang → dihapus HANYA bila belum dibelanjakan PO aktif (sudah
    dibelanjakan → ditolak dengan pesan). Nomor urut renumber sesuai
    payload. Cakupan dihitung ulang setelahnya. ===
    """
    current = _status_value(db_obj)
    if current not in ("DRAFT", "PROSES"):
        raise ValueError(
            "ROP sudah selesai/final — terkunci dan tidak bisa diedit "
            "(hanya DRAFT dan PROSES yang bisa diubah)"
        )
    if project_name is not None and not project_name.strip():
        raise ValueError("Project Name tidak boleh kosong")

    # === Update #085 — capture item lama SEBELUM merge (baris PO yang
    # menaut item lama perlu di-sync setelah item berubah).
    # === Update #099 — merge PATCH: baris ber-id tetap ada (ID sama),
    # baris yang dihapus hilang dari daftar ini. ===
    old_item_ids: List[UUID] = [it.id for it in db_obj.items]

    if tanggal is not None:
        db_obj.tanggal = tanggal
    if project_name is not None:
        db_obj.project_name = project_name.strip()
    if model is not None:
        db_obj.model = model or None
    if sales_order_id is not None:
        so = _resolve_so_pelanggan(db, sales_order_id)
        db_obj.sales_order_id = so.id
        db_obj.pelanggan_id = so.pelanggan_id
    if catatan is not None:
        db_obj.catatan = catatan
    if dibuat_oleh is not None:
        db_obj.dibuat_oleh = dibuat_oleh or None
    if diperiksa_oleh is not None:
        db_obj.diperiksa_oleh = diperiksa_oleh or None
    if diketahui_oleh is not None:
        db_obj.diketahui_oleh = diketahui_oleh or None
    if disetujui_oleh is not None:
        db_obj.disetujui_oleh = disetujui_oleh or None

    if items is not None:
        if not items:
            raise ValueError("Minimal 1 baris part diperlukan")
        # === Update #099 — PATCH per-baris (link PO rop_item_id terjaga);
        # semula replace-total yang memutus link PO item lama. ===
        _merge_items(db, db_obj, items)

    # === Update #085 — tiap simpan edit pasca-terbit (PROSES) menaikkan
    # revisi: "ROP ASI/2026/001" → "... Rev.1" → "... Rev.2" dst. ===
    if current == "PROSES":
        try:
            db_obj.rev = int(getattr(db_obj, "rev", 0) or 0) + 1
        except (TypeError, ValueError):
            db_obj.rev = 1

    db.commit()
    db.refresh(db_obj)

    # === Update #085/#099 — item berubah (patch per-baris) → hitung ulang
    # cakupan PO (bisa naik ke SELESAI bila semua item sudah terbalut /
    # stok cukup; bisa turun kembali ke PROSES bila cakupan berkurang). ===
    if items is not None:
        try:
            sync_rop_status_from_po_changes(
                db, old_item_ids + [it.id for it in db_obj.items]
            )
        except Exception as exc:  # pragma: no cover — jangan gagalkan edit
            db.rollback()
            logger.warning(f"[#085] Gagal sinkron status ROP setelah edit: {exc}")

    # === Update #099 — sertakan info per-baris dibeli_qty (qty dibelanjakan
    # PO aktif) di response — dipakai form menandai baris yang terkunci. ===
    _attach_dibeli_qty(db, db_obj)
    return db_obj


@atomic_accounting_write
def buat_request_order_part(db: Session, db_obj: RequestOrderPart) -> RequestOrderPart:
    """'Buat ROP' (terbitkan): DRAFT → PROSES (update #085).

    Bukan final: dokumen masih bisa diedit (tiap edit menaikkan Rev);
    ROP otomatis jadi SELESAI saat SEMUA item sudah dibelanjakan PO aktif
    (atau stok gudang mencukupi) — lihat sync_rop_status_from_po_changes.
    """
    current = _status_value(db_obj)
    if current != "DRAFT":
        raise ValueError("Hanya ROP berstatus DRAFT yang bisa dibuat (diterbitkan)")
    db_obj.status = StatusRequestOrderPart.PROSES
    db.commit()
    db.refresh(db_obj)
    # Cek langsung: bila semua item ternyata sudah terbalut PO / stok cukup
    # (mis. ROP lama difinalisasi ulang), langsung SELESAI.
    try:
        sync_rop_status_from_po_changes(db, [it.id for it in db_obj.items])
        db.refresh(db_obj)
    except Exception as exc:  # pragma: no cover
        db.rollback()
        logger.warning(f"[#085] Gagal sinkron status ROP saat terbitkan: {exc}")
    logger.info(
        f"ROP diterbitkan (PROSES): {db_obj.no_rop} — status={_status_value(db_obj)}"
    )
    # === Update #099 — sertakan dibeli_qty per baris di response. ===
    _attach_dibeli_qty(db, db_obj)
    return db_obj


def cancel_request_order_part(
    db: Session,
    db_obj: RequestOrderPart,
    user,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Hapus permanen ROP + baris item (hard delete).

    Jejak lengkap disimpan ke deleted_document_log (modul Histori) —
    konvensi cancel dokumen ERP Asahi. Baris PO yang menaut item ROP ini
    di-SET NULL (FK ondelete) — PO tetap utuh, hanya kehilangan jejak ROP;
    status ROP lain tidak perlu di-sync (dokumen ini hilang).

    CATATAN: sengaja TANPA @atomic_accounting_write — fungsi ini mengembalikan
    dict (bukan ORM) sehingga blok idempotency decorator (result.__tablename__)
    akan crash; pola yang sama dipakai hard_delete_service (lock + commit
    manual di sini).
    """
    from sqlalchemy.exc import IntegrityError

    from app.services.accounting_control import accounting_lock
    from app.services.penutupan_periode_service import validate_periode_not_closed

    # Lock baris dokumen (pola hard_delete_service)
    rop = (
        db.query(RequestOrderPart)
        .filter(RequestOrderPart.id == db_obj.id)
        .populate_existing().with_for_update().first()
    )
    if rop is None:
        raise ValueError("Request Order Part tidak ditemukan")

    accounting_lock(db)
    validate_periode_not_closed(db, rop.tanggal, context="penghapusan dokumen")

    number = rop.no_rop
    status = _status_value(rop)
    snapshot = _build_snapshot(rop)

    log = DeletedDocumentLog(
        document_type="request_order_part",
        document_id=rop.id,
        document_number=number,
        document_date=rop.tanggal,
        document_status=status,
        total_amount=None,
        snapshot=snapshot,
        deleted_by=getattr(user, "id", None),
        reason=reason,
    )
    try:
        db.delete(rop)  # items ikut terhapus (cascade delete-orphan)
        db.add(log)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ValueError("Dokumen direferensikan dokumen lain, tidak dapat dihapus")

    logger.info(
        f"Hard delete request_order_part {number} ({rop.id}) oleh "
        f"{getattr(user, 'id', None)} — histori disimpan di deleted_document_log"
    )
    return {
        "success": True,
        "documentType": "request_order_part",
        "documentId": str(rop.id),
        "documentNumber": number,
        "deletedAt": datetime.now(timezone.utc).isoformat(),
        "message": f"Dokumen {number} dihapus permanen. Histori tersimpan di log dokumen terhapus.",
    }
