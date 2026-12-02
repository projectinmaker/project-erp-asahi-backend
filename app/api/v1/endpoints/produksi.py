"""Produksi Endpoints — Request Order Part (form pre-PO dari Engineering).

Update ASAHI #003: endpoint approve diganti /buat (workflow tanpa
persetujuan — lihat buat_request_order_part)."""

from datetime import datetime
from typing import Optional, Dict, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_db, get_current_user
from app.models.master.pengguna import Pengguna
from app.schemas.base import PaginatedResponse
from app.schemas.produksi import (
    RequestOrderPartCreate,
    RequestOrderPartUpdate,
    RequestOrderPartResponse,
    RequestOrderPartListResponse,
    RequestOrderPartOptionsResponse,
    # === Update #076 — parse import item form ROP ===
    RequestOrderPartItemParseResult,
)
from app.services import produksi_service as svc

router = APIRouter()


# ==========================================
# REQUEST ORDER PART
# ==========================================

# PENTING: endpoint /opsi harus dideklarasikan SEBELUM /{rop_id} agar
# path "opsi" tidak tertangkap sebagai UUID (pencocokan route berurutan).
@router.get("/request-order-part/opsi", response_model=RequestOrderPartOptionsResponse)
def get_request_order_part_opsi(
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Dropdown form ROP — SO aktif + supplier aktif dalam 1 response (#018).

    Dipetakan ke permission production.request_order_part.view oleh
    access_registry (router produksi → simple map, GET → .view). Dengan ini
    role Staf Engineering (yang hanya berpermission produksi) tetap bisa
    mengisi form: pilih SO (customer terisi otomatis) & supplier per baris.
    """
    return svc.get_request_order_part_options(db)


@router.get("/request-order-part", response_model=PaginatedResponse[RequestOrderPartListResponse])
def get_request_order_part_list(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    search: Optional[str] = Query(None, description="Cari no ROP, project, model, no SO, nama customer"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status (DRAFT/PROSES/SELESAI — SELESAI mengikutkan legacy DIBUAT)"),
    sales_order_id: Optional[UUID] = Query(None, description="Filter per Sales Order"),
    tanggal_from: Optional[datetime] = Query(None, description="Filter tanggal mulai"),
    tanggal_to: Optional[datetime] = Query(None, description="Filter tanggal sampai"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil daftar Request Order Part dengan filter dan pagination."""
    try:
        data, total = svc.get_request_order_part_list(
            db, skip=skip, limit=limit, search=search,
            status=status_filter, sales_order_id=sales_order_id,
            tanggal_from=tanggal_from, tanggal_to=tanggal_to,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"data": data, "total": total, "skip": skip, "limit": limit}


@router.post("/request-order-part", response_model=RequestOrderPartResponse, status_code=status.HTTP_201_CREATED)
def create_request_order_part(
    data_in: RequestOrderPartCreate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Buat Request Order Part baru (auto-generate no "ROP ASI/YYYY/NNN").

    Customer ditarik otomatis dari Sales Order yang dipilih.
    """
    try:
        return svc.create_request_order_part(
            db=db,
            tanggal=data_in.tanggal,
            project_name=data_in.project_name,
            sales_order_id=data_in.sales_order_id,
            items=[i.model_dump() for i in data_in.items],
            created_by=current_user.id,
            model=data_in.model,
            catatan=data_in.catatan,
            dibuat_oleh=data_in.dibuat_oleh,
            diperiksa_oleh=data_in.diperiksa_oleh,
            diketahui_oleh=data_in.diketahui_oleh,
            disetujui_oleh=data_in.disetujui_oleh,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/request-order-part/import-template")
def request_order_part_import_template(
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #076 — template Excel import item form ROP. ===

    Kolom: ID PART (wajib), DESCRIPTION (wajib), MATERIAL (opsional),
    QTY (wajib). Pencocokan kolom berdasar NAMA header — urutan bebas.
    """
    from app.services.excel_service import (
        workbook_from_rows, add_instructions_sheet, workbook_to_stream,
    )
    from fastapi.responses import StreamingResponse
    wb = workbook_from_rows(
        ["ID PART", "DESCRIPTION", "MATERIAL", "QTY"],
        [],
        sheet="Data",
    )
    add_instructions_sheet(wb, [
        ["Kolom", "Wajib", "Tipe Data", "Keterangan"],
        ["ID PART", "Ya", "Teks", "Kode part (mis. dari drawing/BOM)"],
        ["DESCRIPTION", "Ya", "Teks", "Deskripsi part"],
        ["MATERIAL", "Tidak", "Teks", "Spesifikasi material"],
        ["QTY", "Ya", "Angka", "Jumlah yang diminta"],
    ])
    return StreamingResponse(
        workbook_to_stream(wb),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="template-import-item-rop.xlsx"'},
    )


@router.post("/request-order-part/import-parse", response_model=RequestOrderPartItemParseResult)
def parse_request_order_part_import(
    file: UploadFile = File(..., description="File Excel .xlsx (kolom: ID Part, Description, Material, QTY)"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #076 — parse file import item ROP → baris form ROP. ===

    Parsing server-side (openpyxl) — baris valid dikembalikan sebagai rows
    untuk DITAMBAHKAN ke tabel item form (tanpa persist; form tetap
    disimpan user lewat tombol Simpan). Error per baris tidak membatalkan
    baris lain.
    """
    from app.utils.excel_import import load_import_sheet, get_col, cell_str, cell_decimal
    content = file.file.read()
    header_map, rows = load_import_sheet(content)
    required = {"id part": "ID PART", "description": "DESCRIPTION", "qty": "QTY"}
    missing = [label for key, label in required.items() if key not in header_map]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Kolom wajib tidak ditemukan: {', '.join(missing)} — gunakan template import",
        )

    result_rows = []
    errors = []
    for idx, raw in enumerate(rows, start=2):
        id_part = cell_str(get_col(raw, header_map, "id part"))
        description = cell_str(get_col(raw, header_map, "description"))
        material = cell_str(get_col(raw, header_map, "material"))
        if not id_part and not description and not material:
            continue  # baris kosong sepenuhnya — dilewati
        label = f"Baris {idx}"
        try:
            if not id_part:
                raise ValueError("Kolom ID PART wajib diisi")
            if not description:
                raise ValueError("Kolom DESCRIPTION wajib diisi")
            qty = cell_decimal(get_col(raw, header_map, "qty"))
            if qty is None or qty <= 0:
                raise ValueError("Kolom QTY wajib diisi (> 0)")
            result_rows.append({
                "id_part": id_part,
                "description": description,
                "material": material,
                "qty": qty,
            })
        except ValueError as exc:
            errors.append({"baris": idx, "pesan": f"{label}: {exc}"})

    return {
        "total_baris": len(rows),
        "sukses": len(result_rows),
        "gagal": len(errors),
        "errors": errors,
        "rows": result_rows,
    }


@router.get("/request-order-part/export")
def export_request_order_part(
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status (DRAFT/PROSES/SELESAI — SELESAI mengikutkan legacy DIBUAT)"),
    sales_order_id: Optional[UUID] = Query(None, description="Filter per Sales Order"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #076 — export daftar ROP tersimpan ke Excel. ===

    Satu baris per ITEM ROP (flat, semua data terbawa — kolom export TIDAK
    perlu sama dengan kolom import): No ROP, Tanggal, Project, Model,
    No SO, Pelanggan, No, ID Part, Description, Material, Qty, QS,
    Keterangan Order, Keterangan Stok, Status, Tanda Tangan (4 kolom),
    Dibuat Oleh (user), Waktu Dibuat.

    Update #085: No ROP menampilkan revisi ("... Rev.N" bila pernah diedit
    pasca-terbit); nilai status baru PROSES/SELESAI (legacy DIBUAT
    dinormalisasi SELESAI); filter "SELESAI" mengikutkan DIBUAT.
    """
    from app.services.excel_service import workbook_from_rows, workbook_to_stream
    from fastapi.responses import StreamingResponse
    from app.models.transaksi.produksi.request_order_part import (
        RequestOrderPart, RequestOrderPartItem, StatusRequestOrderPart,
    )

    q = db.query(RequestOrderPartItem).join(
        RequestOrderPartItem.request_order_part
    )
    if status_filter:
        status_u = (status_filter or "").upper()
        try:
            # === Update #085 — SELESAI mengikutkan legacy DIBUAT ===
            if status_u == "SELESAI":
                q = q.filter(RequestOrderPart.status.in_([
                    StatusRequestOrderPart.SELESAI,
                    StatusRequestOrderPart.DIBUAT,
                ]))
            else:
                q = q.filter(RequestOrderPart.status == StatusRequestOrderPart(status_u))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Status tidak valid: {status_filter}")
    if sales_order_id:
        q = q.filter(RequestOrderPart.sales_order_id == sales_order_id)
    items = q.order_by(RequestOrderPartItem.no).all()

    # === Update #085 — helper tampilan nomor + revisi ===
    from app.services.produksi_service import format_no_rop_display

    data_rows = []
    for it in items:
        rop = it.request_order_part
        so = rop.sales_order
        pelanggan = rop.pelanggan
        creator = rop.creator
        _status_raw = getattr(rop.status, "value", rop.status)
        data_rows.append([
            format_no_rop_display(rop),
            rop.tanggal.strftime("%d/%m/%Y") if rop.tanggal else None,
            rop.project_name,
            rop.model,
            so.no_pesanan if so else None,
            f"{pelanggan.kode} - {pelanggan.nama}" if pelanggan else None,
            it.no,
            it.id_part,
            it.description,
            it.material,
            float(it.qty or 0),
            it.qs,
            it.keterangan_order,
            it.keterangan_stok,
            # === Update #085 — status tampilan: legacy DIBUAT → SELESAI ===
            "SELESAI" if _status_raw == "DIBUAT" else _status_raw,
            rop.dibuat_oleh,
            rop.diperiksa_oleh,
            rop.diketahui_oleh,
            rop.disetujui_oleh,
            creator.nama_lengkap if creator else None,
            rop.created_at.strftime("%d/%m/%Y %H:%M") if rop.created_at else None,
        ])

    wb = workbook_from_rows(
        [
            "NO ROP", "TANGGAL", "PROJECT", "MODEL", "NO SO", "PELANGGAN",
            "NO", "ID PART", "DESCRIPTION", "MATERIAL", "QTY", "QS",
            "KETERANGAN ORDER", "KETERANGAN STOK", "STATUS",
            "DIBUAT (TTD)", "DIPERIKSA (TTD)", "DIKETAHUI (TTD)", "DISETUJUI (TTD)",
            "DIBUAT OLEH (USER)", "WAKTU DIBUAT",
        ],
        data_rows,
        sheet="ROP",
        decimal_columns={10},
    )
    from datetime import datetime as _dt
    stamp = _dt.now().strftime("%Y%m%d-%H%M")
    return StreamingResponse(
        workbook_to_stream(wb),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="daftar-rop-{stamp}.xlsx"'},
    )


@router.get("/request-order-part/export-rows")
def export_request_order_part_rows(
    status_filter: Optional[str] = Query(None, alias="status", description="Filter status (DRAFT/PROSES/SELESAI — SELESAI mengikutkan legacy DIBUAT)"),
    sales_order_id: Optional[UUID] = Query(None, description="Filter per Sales Order"),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """=== Update #085 — baris JSON daftar ROP untuk export PDF. ===

    Mirror pola export-rows Pesanan Pembelian (#080): frontend memanggil
    endpoint ini (mengikuti filter aktif — sama seperti tombol export
    Excel), merender tabel ringkas off-screen, lalu generatePDF A4
    LANDSCAPE (jsPDF). Satu baris = satu ROP: No SO, No ROP (+Rev),
    Tanggal, Project, Model, Customer, Total Item, Dibelanjakan PO
    ("x/y"), Status (legacy DIBUAT dinormalisasi SELESAI).
    """
    try:
        return svc.get_request_order_part_export_rows(
            db, status=status_filter, sales_order_id=sales_order_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/request-order-part/{rop_id}", response_model=RequestOrderPartResponse)
def get_request_order_part(
    rop_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Ambil detail 1 Request Order Part (lengkap dengan items)."""
    item = svc.get_request_order_part_by_id(db, rop_id)
    if not item:
        raise HTTPException(status_code=404, detail="Request Order Part tidak ditemukan")
    return item


@router.put("/request-order-part/{rop_id}", response_model=RequestOrderPartResponse)
def update_request_order_part(
    rop_id: UUID,
    data_in: RequestOrderPartUpdate,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Update Request Order Part — status DRAFT atau PROSES (update #085;
    SELESAI/legacy DIBUAT terkunci read-only).

    Semua user dengan akses modul Produksi (permission edit) boleh edit.
    Tiap simpan edit saat PROSES menaikkan revisi dokumen
    ("ROP ASI/2026/001" → "... Rev.1" → "... Rev.2", nomor dasar tetap).
    """
    item = svc.get_request_order_part_by_id(db, rop_id)
    if not item:
        raise HTTPException(status_code=404, detail="Request Order Part tidak ditemukan")

    update_data = data_in.model_dump(exclude_unset=True)
    items = update_data.pop("items", None)
    try:
        return svc.update_request_order_part(db, db_obj=item, items=items, **update_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/request-order-part/{rop_id}/buat", response_model=RequestOrderPartResponse)
def buat_request_order_part(
    rop_id: UUID,
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """"Buat ROP" (terbitkan): DRAFT → PROSES (update #085 — bukan final).

    ROP otomatis menjadi SELESAI saat SEMUA item sudah dibelanjakan PO
    aktif (status PO != DIBATALKAN — termasuk draft) atau stok gudang
    mencukupi. Selama PROSES dokumen masih bisa diedit (rev naik tiap
    simpan). ROP lama berstatus DIBUAT dianggap SELESAI.
    """
    item = svc.get_request_order_part_by_id(db, rop_id)
    if not item:
        raise HTTPException(status_code=404, detail="Request Order Part tidak ditemukan")
    try:
        return svc.buat_request_order_part(db, db_obj=item)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/request-order-part/{rop_id}/cancel")
def cancel_request_order_part(
    rop_id: UUID,
    payload: Optional[Dict[str, Any]] = Body(None),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Batalkan Request Order Part — non-destruktif bila sudah diposting.

    DRAFT/belum ber-jurnal → hard delete (snapshot ke log dokumen terhapus,
    modul Histori). Sudah diposting → jurnal pembalik + status BATAL/
    DIBATALKAN; dokumen dan jurnal asli dipertahankan untuk audit.
    """
    item = svc.get_request_order_part_by_id(db, rop_id)
    if not item:
        raise HTTPException(status_code=404, detail="Request Order Part tidak ditemukan")
    reason = (payload or {}).get("reason")
    try:
        return svc.cancel_request_order_part(db, db_obj=item, user=current_user, reason=reason)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
