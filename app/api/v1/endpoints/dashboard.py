from datetime import datetime

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_db, get_current_user
from app.models.master.pengguna import Pengguna
from app.schemas.dashboard import DashboardSummaryResponse
from app.services import laporan_service
from app.services import dashboard_service
from app.services.access_service import effective_permissions
from app.services.reporting_ledger import day_start, day_end, month_bounds

router = APIRouter()

# ── Update ASAHI #018 — pemetaan section dashboard → permission code ──────
# Section hanya dihitung & dikirim bila user berhak melihatnya, sehingga
# tampilan dashboard berbeda per role (dashboard per role). Pemetaan ini
# selaras dengan permission endpoint sumber datanya:
#   - laba rugi/neraca/margin/beban  : paritas laporan keuangan (reports.financial.view)
#   - cashflow                       : paritas laporan kas & bank (reports.cashbank.view)
#   - tren penjualan & invoice JT    : data invoice penjualan (sales.sales_invoice.view)
#   - nilai persediaan & stok menipis: data stok (inventory.stock.view)
#   - accounting health              : laporan rekonsiliasi (reports.reconciliation_report.view)
#   - produksi (#018)                : production.request_order_part.view
#   - pembelian (#018)               : purchase.purchase_order.view
#   - aktivitas terbaru              : semua role (dashboard.operational.view sudah
#                                      digate router ini)
SECTION_PERMISSIONS = {
    'laba_rugi': 'reports.financial.view',
    'beban_biaya': 'reports.financial.view',
    'balance_sheet_kpi': 'reports.financial.view',
    'margin': 'reports.financial.view',
    'cashflow': 'reports.cashbank.view',
    'tren_penjualan': 'sales.sales_invoice.view',
    'faktur_jatuh_tempo': 'sales.sales_invoice.view',
    'inventory_value': 'inventory.stock.view',
    'low_stock': 'inventory.stock.view',
    'accounting_health': 'reports.reconciliation_report.view',
    'produksi': 'production.request_order_part.view',
    'pembelian': 'purchase.purchase_order.view',
}


@router.get("/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    tanggal: str = Query(..., description="Tanggal referensi (YYYY-MM-DD). Bulan & tahun diambil dari sini."),
    dari: str | None = Query(
        None,
        description=(
            "=== Update #078 — awal rentang periode dashboard (YYYY-MM-DD). "
            "Harus diisi bersama `sampai`. Bila keduanya ada, widget periode "
            "(laba/rugi, cashflow, beban biaya, margin) mengikuti rentang ini "
            "— bukan lagi bulan kalender `tanggal`; widget as-of (invoice jatuh "
            "tempo, aktivitas terbaru, KPI neraca, nilai persediaan) dan tren "
            "penjualan berpatokan ke akhir rentang. Tanpa `dari`/`sampai`, "
            "perilaku lama (bulan kalender `tanggal`) tetap dipakai. ==="
        ),
    ),
    sampai: str | None = Query(
        None,
        description="=== Update #078 — akhir rentang periode dashboard (YYYY-MM-DD). ===",
    ),
    db: Session = Depends(get_current_db),
    current_user: Pengguna = Depends(get_current_user),
):
    """Dashboard summary — widget per permission (#018), 13 section opsional.

    Sebelum #018: 11 widget identik untuk semua role. Kini setiap section
    hanya dihitung & dikirim bila user memiliki permission terkait
    (SECTION_PERMISSIONS di atas) — role berbeda melihat dashboard berbeda:
    Staf Engineering → widget Produksi + Aktivitas; Staf Pembelian →
    Pembelian + Stok + Aktivitas; Staf Keuangan → keuangan lengkap tanpa
    otorisasi; Manajer Keuangan → semua widget.

    Widgets:
    1. Laba Rugi (P&L from GL)
    2. Cashflow (Cash Movement)
    3. Beban Biaya (Expense breakdown)
    4. Tren Penjualan (Invoice Turnover — NOT GL Revenue)
    5. Faktur Jatuh Tempo (Remaining outstanding + overdue flag)
    6. Aktivitas Terbaru (Recent posted journals)
    7. Inventory Value (SUM StockBalance.nilai) — Phase 10
    8. Low Stock (count + items) — Phase 10
    9. Accounting Health (summary from 11 reconciliation checks) — Phase 10
    10. Balance Sheet KPI + Margin — Phase I
    11. Produksi (ROP: total, draft, dibuat, terbaru) — #018
    12. Pembelian (PO: total per status, nilai open, terbaru) — #018
    """
    try:
        dt = datetime.strptime(tanggal, "%Y-%m-%d")
        if dt.year < 2:
            raise ValueError('Tanggal referensi tidak mendukung tren enam bulan')
    except ValueError:
        raise HTTPException(status_code=400, detail="Format tanggal harus YYYY-MM-DD")

    bulan = dt.month
    tahun = dt.year

    # ══════════════════════════════════════════════════════════════════
    # === Update #078 — FILTER RENTANG TANGGAL (dari–sampai) ===
    # Masalah: seluruh widget dashboard sebelumnya dipatok ke bulan kalender
    # tanggal referensi (month_bounds), sehingga transaksi yang berada di
    # tanggal/bulan lain TIDAK pernah terbaca — pendapatan laba/rugi,
    # penerimaan cashflow, dan beban tampil 0 meski transaksi ada.
    # Solusi: endpoint menerima rentang eksplisit `dari`–`sampai` (pola yang
    # sama dengan laporan /laporan/laba-rugi) — dipakai widget periode;
    # widget as-of memakai akhir rentang sebagai titik potong. Frontend juga
    # menambah preset cepat: bulan ini / 7 / 30 / 90 hari terakhir.
    # Kompatibilitas: tanpa `dari`/`sampai` → month_bounds(bulan, tahun)
    # seperti sebelumnya (konsumen lama tidak berubah).
    # ══════════════════════════════════════════════════════════════════
    try:
        if dari or sampai:
            if not (dari and sampai):
                raise ValueError('Parameter dari dan sampai harus diisi bersama')
            start = day_start(datetime.strptime(dari, "%Y-%m-%d"))
            end = day_end(datetime.strptime(sampai, "%Y-%m-%d"))
            if start > end:
                raise ValueError('Tanggal dari tidak boleh setelah sampai')
        else:
            start, end = month_bounds(tahun, bulan)
    except ValueError as exc:
        detail = str(exc) if str(exc) else "Format tanggal harus YYYY-MM-DD"
        raise HTTPException(status_code=400, detail=detail) from exc

    # Titik potong widget as-of: akhir rentang bila filter diaktifkan (data
    # sampai hari terakhir periode terpilih), atau tanggal referensi seperti
    # perilaku lama. Tren penjualan berjarak pada bulan akhir rentang.
    as_of = end if (dari and sampai) else dt
    tren_bulan, tren_tahun = as_of.month, as_of.year

    # ── Permission user (RBAC v2) → tentukan section yang dihitung ──────
    perms, is_super = effective_permissions(db, current_user)

    def allowed(section: str) -> bool:
        if is_super:
            return True
        code = SECTION_PERMISSIONS.get(section)
        return code is None or code in perms

    payload = {}

    # Keuangan — reports.financial.view
    if allowed('laba_rugi'):
        # === Update #078 — rentang dari–sampai (dulu bulan/tahun) ===
        payload['laba_rugi'] = laporan_service.get_dashboard_laba_rugi(db, start, end)
        payload['beban_biaya'] = laporan_service.get_dashboard_beban_biaya(db, start, end)
        # Phase I — KPI neraca & margin (sumber data laporan keuangan)
        payload['balance_sheet_kpi'] = dashboard_service.get_balance_sheet_kpi_widget(db, as_of)
        payload['margin'] = dashboard_service.get_margin_widget(db, start, end)

    # Kas & Bank — reports.cashbank.view
    if allowed('cashflow'):
        # === Update #078 — rentang dari–sampai (dulu bulan/tahun) ===
        payload['cashflow'] = laporan_service.get_dashboard_cashflow(db, start, end)

    # Penjualan — sales.sales_invoice.view
    if allowed('tren_penjualan'):
        # === Update #078 — anchor tren mengikuti bulan akhir rentang ===
        payload['tren_penjualan'] = laporan_service.get_dashboard_tren_penjualan(db, tren_bulan, tren_tahun)
        # P0-03 (Re-Audit §7): widget hanya menampilkan invoice overdue
        # (jatuh_tempo < as_of).
        payload['faktur_jatuh_tempo'] = laporan_service.get_dashboard_faktur_jatuh_tempo(db, as_of, overdue_only=True)

    # Persediaan — inventory.stock.view
    if allowed('inventory_value'):
        payload['inventory_value'] = dashboard_service.get_inventory_value_widget(db, as_of)
        payload['low_stock'] = dashboard_service.get_low_stock_widget(db, limit=10)

    # Kesehatan akuntansi — reports.reconciliation_report.view
    if allowed('accounting_health'):
        payload['accounting_health'] = dashboard_service.get_accounting_health_summary_widget(db)

    # Produksi — production.request_order_part.view (#018)
    if allowed('produksi'):
        payload['produksi'] = dashboard_service.get_production_widget(db)

    # Pembelian — purchase.purchase_order.view (#018)
    if allowed('pembelian'):
        payload['pembelian'] = dashboard_service.get_purchase_widget(db)

    # Aktivitas terbaru — semua role
    payload['aktivitas_terbaru'] = laporan_service.get_dashboard_aktivitas_terbaru(db, as_of)

    return DashboardSummaryResponse(**payload)
