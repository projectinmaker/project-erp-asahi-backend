# Import base terlebih dahulu
from app.database import BaseModel

# Master Data
from app.models.akun_perkiraan import AkunPerkiraan

from app.models.master.kategori_barang import KategoriBarang
from app.models.master.satuan import Satuan
from app.models.master.gudang import Gudang
from app.models.master.kategori_aset import KategoriAset
from app.models.master.syarat_bayar import SyaratBayar
from app.models.master.pengguna import Pengguna
from app.models.master.karyawan import Karyawan
from app.models.master.pelanggan import Pelanggan
from app.models.master.supplier import Supplier
from app.models.master.barang import Barang, MetodeValuasi
from app.models.master.kas_bank_akun import KasBankAkun
from app.models.master.biaya_tambahan import BiayaTambahan
from app.models.master.setting_akun import SettingAkun
from app.models.master.app_setting import AppSetting, AppSettingKey
from app.models.master.company_profile import CompanyProfile
from app.models.master.mata_uang import MataUang
from app.models.master.alamat_pengiriman import AlamatPengiriman
from app.models.master.rekening_bank import RekeningBank

# RBAC v2 — Role & Permission (revisi role user)
from app.models.master.access import (
    Role, Permission, RolePermission, UserRole, UserPermissionOverride, AccessAuditLog,
)
# === Update #071 — konfigurasi persetujuan per jenis dokumen ===
from app.models.master.approval_config import ApprovalConfig, ApprovalApprover

# Transaksi - Kas & Bank
from app.models.transaksi.kas_bank.pembayaran import (
    PembayaranKas, StatusTransaksi, JENIS_TRANSAKSI_KAS,
)
from app.models.transaksi.kas_bank.penerimaan import PenerimaanKas
from app.models.transaksi.kas_bank.transfer_bank import TransferBank
# === Update #044 — Voucher Memorial (penghapusan piutang / Gagal Tagih) ===
from app.models.transaksi.kas_bank.voucher_memorial import (
    VoucherMemorial, VoucherMemorialDetail,
)

# Transaksi - Penjualan
from app.models.transaksi.penjualan.sales_order import SalesOrder, StatusPenjualan
from app.models.transaksi.penjualan.pengiriman_barang import PengirimanBarang
from app.models.transaksi.penjualan.sales_invoice import SalesInvoice
from app.models.transaksi.penjualan.sales_retur import SalesRetur
from app.models.transaksi.penjualan.penawaran import Penawaran
from app.models.transaksi.penjualan.sales_order_penawaran import SalesOrderPenawaran
from app.models.transaksi.penjualan.tukar_faktur import TukarFaktur

# Transaksi - Pembelian
from app.models.transaksi.pembelian.purchase_order import PurchaseOrder
from app.models.transaksi.pembelian.penerimaan_barang import PenerimaanBarang
from app.models.transaksi.pembelian.purchase_invoice import PurchaseInvoice
from app.models.transaksi.pembelian.purchase_retur import PurchaseRetur
from app.models.transaksi.pembelian.lppb import Lppb

# Transaksi - Persediaan
from app.models.transaksi.persediaan.permintaan_barang import PermintaanBarang, StatusPersediaan
from app.models.transaksi.persediaan.pemindahan_barang import PemindahanBarang, ProsesPemindahan
from app.models.transaksi.persediaan.penyesuaian_stok import PenyesuaianStok, TipePenyesuaian

# Transaksi - Produksi
from app.models.transaksi.produksi.request_order_part import (
    RequestOrderPart, RequestOrderPartItem, StatusRequestOrderPart,
)

# Transaksi - Aset Tetap
from app.models.transaksi.aset_tetap.aset_tetap import AsetTetap, MetodePenyusutan, StatusAsetTetap, AcquisitionSourceType

# Transaksi - Lainnya
from app.models.transaksi.jurnal import JurnalUmum, RefModule, StatusJurnal
from app.models.transaksi.stok_mutasi import StokMutasi, TipeMutasiStok
from app.models.transaksi.transaksi_biaya import TransaksiBiaya
from app.models.transaksi.penutupan_periode import PenutupanPeriode, StatusPeriode
from app.models.transaksi.penutupan_tahun import PenutupanTahun, StatusTahun  # AUD-14 (update #04)
from app.models.transaksi.stok_kartu_layer import StokKartuLayer

# Detail / Child Tables
from app.models.detail.jurnal_detail import JurnalDetail
from app.models.detail.pembayaran_rincian import PembayaranRincian
from app.models.detail.penerimaan_rincian import PenerimaanRincian
from app.models.detail.sales_order_detail import SalesOrderDetail
from app.models.detail.pengiriman_barang_detail import PengirimanBarangDetail
from app.models.detail.sales_invoice_detail import SalesInvoiceDetail
from app.models.detail.sales_retur_detail import SalesReturDetail
from app.models.detail.purchase_order_detail import PurchaseOrderDetail
from app.models.detail.penerimaan_barang_detail import PenerimaanBarangDetail
from app.models.detail.purchase_invoice_detail import PurchaseInvoiceDetail
from app.models.detail.purchase_retur_detail import PurchaseReturDetail
from app.models.detail.purchase_invoice_receipt_match import PurchaseInvoiceReceiptMatch
from app.models.detail.lppb_detail import LppbDetail
from app.models.detail.barang_satuan import BarangSatuan
from app.models.detail.penawaran_detail import PenawaranDetail
from app.models.detail.tukar_faktur_detail import TukarFakturDetail
# === Update #031 — katalog item penawaran + termin pembayaran SO ===
from app.models.master.penawaran_katalog import PenawaranKatalogItem
from app.models.transaksi.penjualan.sales_order_termin import SalesOrderTermin

__all__ = [
    # Master
    "AkunPerkiraan",
    "KategoriBarang",
    "Satuan",
    "Gudang",
    "KategoriAset",
    "SyaratBayar",
    "Pengguna",
    "Karyawan",
    "Pelanggan",
    "Supplier",
    "Barang",
    "MetodeValuasi",
    "KasBankAkun",
    "BiayaTambahan",
    "SettingAkun",
    "AppSetting",
    "AppSettingKey",
    "CompanyProfile",
    # Transaksi - Kas & Bank
    "PembayaranKas",
    "PenerimaanKas",
    "JENIS_TRANSAKSI_KAS",
    "TransferBank",
    # === Update #044 — Voucher Memorial (penghapusan piutang / Gagal Tagih) ===
    "VoucherMemorial",
    "VoucherMemorialDetail",
    "ApprovalConfig",
    "ApprovalApprover",
    # Transaksi - Penjualan
    "SalesOrder",
    "PengirimanBarang",
    "SalesInvoice",
    "SalesRetur",
    "Penawaran",
    "SalesOrderPenawaran",
    "PenawaranKatalogItem",
    "SalesOrderTermin",
    "TukarFaktur",
    # Transaksi - Pembelian
    "PurchaseOrder",
    "PenerimaanBarang",
    "PurchaseInvoice",
    "PurchaseRetur",
    "Lppb",
    # Transaksi - Persediaan
    "PermintaanBarang",
    "PemindahanBarang",
    "PenyesuaianStok",
    # Transaksi - Produksi
    "RequestOrderPart",
    "RequestOrderPartItem",
    # Transaksi - Aset Tetap
    "AsetTetap",
    # Transaksi - Lainnya
    "JurnalUmum",
    "StokMutasi",
    "TransaksiBiaya",
    "PenutupanPeriode",
    "StokKartuLayer",
    "DeletedDocumentLog",
    "DocumentCancellation",
    # Detail / Child
    "JurnalDetail",
    "PembayaranRincian",
    "PenerimaanRincian",
    "SalesOrderDetail",
    "PengirimanBarangDetail",
    "SalesInvoiceDetail",
    "SalesReturDetail",
    "PurchaseOrderDetail",
    "PenerimaanBarangDetail",
    "PurchaseInvoiceDetail",
    "PurchaseReturDetail",
    "LppbDetail",
    "PurchaseInvoiceReceiptMatch",
    "BarangSatuan",
    "PenawaranDetail",
    "TukarFakturDetail",
    # Enums
    "StatusTransaksi",
    "StatusPenjualan",
    "StatusPersediaan",
    "ProsesPemindahan",
    "TipePenyesuaian",
    "MetodePenyusutan",
    "StatusAsetTetap",
    "AcquisitionSourceType",
    "MetodeValuasi",
    "RefModule",
    "StatusJurnal",
    "TipeMutasiStok",
    "StatusPeriode",
    "StatusRequestOrderPart",
]
from app.models.transaksi.workflow import DocumentWorkflow, WorkflowEvent, IdempotentOperation

from app.models.transaksi.payment_allocation import PaymentAllocation
from app.models.transaksi.stock_balance import StockBalance
from app.models.transaksi.asset_event import AssetEvent

from app.models.transaksi.deleted_document_log import DeletedDocumentLog
from app.models.transaksi.document_cancellation import DocumentCancellation
