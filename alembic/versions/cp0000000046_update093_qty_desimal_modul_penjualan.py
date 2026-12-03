"""Update ASAHI #093 — Qty DESIMAL (Numeric 18,3) di modul Penjualan + rantai stok.

Latar belakang (catatan update user #093):

Qty di seluruh modul Penjualan (Penawaran, Sales Order, Pengiriman/DO,
Invoice, Retur, Tukar Faktur) semula WAJIB bilangan bulat — kolom DB
Integer + tipe int di schema Pydantic, sehingga input 0.1 ditolak.
Update ini melebarkan qty menjadi Numeric(18,3) (desimal, maks. 3 angka
di belakang koma) di seluruh dokumen Penjualan.

Karena Pengiriman (DO) & Retur menggerakkan STOK, rantai stok ikut
dilebarkan supaya qty 0.1 bisa dikirim & diretur tanpa error:

  - barang.stok
  - stok_mutasi (qty, saldo_sebelum, saldo_sesudah,
    warehouse_qty_before, warehouse_qty_after)
  - stock_balance.qty
  - stok_kartu_layer (qty_masuk, qty_sisa) — layer FIFO/FEFO

Modul Pembelian (PO/GRNI/Invoice Pembelian) & Persediaan (Penyesuaian/
Pemindahan/Permintaan) TETAP bilangan bulat di level input (schema int
tidak diubah) — nilai bulat kompatibel dengan kolom Numeric ini.

Semua konversi Integer → Numeric aman bagi data lama (int selalu
ter-cast persis ke numeric). Idempotent-safe: `postgresql_using`
eksplisit; tidak ada backfill.

Downgrade: kembali Integer — hanya untuk jalur development; baris yang
sudah menyimpan pecahan akan dibulatkan/ditolak oleh Postgres.
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'cp0000000046'
down_revision: str = 'cp0000000045'
branch_labels = None
depends_on = None


def _alter(table: str, column: str, nullable: bool = False) -> None:
    """Alter satu kolom qty Integer → Numeric(18,3)."""
    op.alter_column(
        table, column,
        type_=sa.Numeric(18, 3),
        existing_type=sa.Integer(),
        existing_nullable=nullable,
        postgresql_using=f'{column}::numeric(18,3)',
    )


def upgrade() -> None:
    # === Dokumen Penjualan (input user — desimal didukung mulai #093). ===
    _alter('penawaran_detail', 'qty')
    _alter('sales_order_detail', 'qty')
    _alter('sales_invoice_detail', 'qty')
    _alter('sales_retur_detail', 'qty')
    _alter('pengiriman_barang_detail', 'qty')
    _alter('tukar_faktur_detail', 'qty')

    # === Rantai stok (digerakkan DO/Retur — harus mengikuti qty dokumen). ===
    _alter('barang', 'stok')
    _alter('stok_mutasi', 'qty')
    _alter('stok_mutasi', 'saldo_sebelum')
    _alter('stok_mutasi', 'saldo_sesudah')
    _alter('stok_mutasi', 'warehouse_qty_before', nullable=True)
    _alter('stok_mutasi', 'warehouse_qty_after', nullable=True)
    _alter('stock_balance', 'qty')
    _alter('stok_kartu_layer', 'qty_masuk')
    _alter('stok_kartu_layer', 'qty_sisa')


def downgrade() -> None:
    # Jalur development saja — data pecahan akan gagal/dibulatkan.
    for table, column, nullable in [
        ('stok_kartu_layer', 'qty_sisa', False),
        ('stok_kartu_layer', 'qty_masuk', False),
        ('stock_balance', 'qty', False),
        ('stok_mutasi', 'warehouse_qty_after', True),
        ('stok_mutasi', 'warehouse_qty_before', True),
        ('stok_mutasi', 'saldo_sesudah', False),
        ('stok_mutasi', 'saldo_sebelum', False),
        ('stok_mutasi', 'qty', False),
        ('barang', 'stok', False),
        ('tukar_faktur_detail', 'qty', False),
        ('pengiriman_barang_detail', 'qty', False),
        ('sales_retur_detail', 'qty', False),
        ('sales_invoice_detail', 'qty', False),
        ('sales_order_detail', 'qty', False),
        ('penawaran_detail', 'qty', False),
    ]:
        op.alter_column(
            table, column,
            type_=sa.Integer(),
            existing_type=sa.Numeric(18, 3),
            existing_nullable=nullable,
            postgresql_using=f'round({column})::integer',
        )
