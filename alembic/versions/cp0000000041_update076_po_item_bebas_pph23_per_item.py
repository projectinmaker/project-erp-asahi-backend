"""Update #076 — PO item bebas + PPh23 per item (Opsi 1).

1. Tabel ``purchase_order_detail``:
   - ``barang_id`` menjadi NULLABLE (item bebas / teks bebas — mirror #032
     sales_order_detail: baris jasa atau item di luar master barang);
   - kolom baru ``item_nama`` VARCHAR(200) + ``item_satuan`` VARCHAR(50)
     (snapshot nama & satuan baris bebas untuk cetak);
   - kolom baru ``pph23_applicable`` BOOLEAN NOT NULL DEFAULT FALSE +
     ``pph23`` NUMERIC(5,2) NOT NULL DEFAULT 2 — PPh23 PER ITEM (Opsi 1):
     baris ber-flag memakai tarif barisnya sendiri; baris tanpa flag
     mengikuti tarif level dokumen (bila aktif). ``total_pph23`` dokumen
     = Σ PPh23 per baris.
2. Tabel ``penerimaan_barang_detail`` (downstream item bebas):
   - ``barang_id`` menjadi NULLABLE + kolom ``item_nama``/``item_satuan``;
   - ``satuan_id`` menjadi NULLABLE (baris bebas tanpa satuan master).
   Baris barang NULL tidak menggerakkan stok (finish_penerimaan skip).
3. Tabel ``purchase_invoice_detail``: ``barang_id`` NULLABLE +
   ``item_nama``/``item_satuan`` (posting invoice tetap berbasis nilai).
4. Tabel ``purchase_retur_detail``: ``barang_id`` NULLABLE +
   ``item_nama``/``item_satuan`` (retur baris bebas tidak menggerakkan stok).

Data lama tidak berubah: semua baris existing tetap ber-barang (nullable
hanya membuka jalur baru); PPh23 per item default tidak aktif sehingga
total dokumen lama dihitung dengan rumus lama.

Revision ID: cp0000000041
Revises: cp0000000040
Create Date: 2026-11-28 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'cp0000000041'
down_revision: Union[str, Sequence[str], None] = 'cp0000000040'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1) purchase_order_detail — item bebas + PPh23 per item
    op.alter_column('purchase_order_detail', 'barang_id', existing_type=sa.UUID(), nullable=True)
    op.add_column('purchase_order_detail', sa.Column('item_nama', sa.String(length=200), nullable=True))
    op.add_column('purchase_order_detail', sa.Column('item_satuan', sa.String(length=50), nullable=True))
    op.add_column('purchase_order_detail', sa.Column('pph23_applicable', sa.Boolean(), nullable=False, server_default='false'))
    op.add_column('purchase_order_detail', sa.Column('pph23', sa.Numeric(5, 2), nullable=False, server_default='2'))

    # 2) penerimaan_barang_detail — downstream item bebas
    op.alter_column('penerimaan_barang_detail', 'barang_id', existing_type=sa.UUID(), nullable=True)
    op.add_column('penerimaan_barang_detail', sa.Column('item_nama', sa.String(length=200), nullable=True))
    op.add_column('penerimaan_barang_detail', sa.Column('item_satuan', sa.String(length=50), nullable=True))
    op.alter_column('penerimaan_barang_detail', 'satuan_id', existing_type=sa.UUID(), nullable=True)

    # 3) purchase_invoice_detail — downstream item bebas
    op.alter_column('purchase_invoice_detail', 'barang_id', existing_type=sa.UUID(), nullable=True)
    op.add_column('purchase_invoice_detail', sa.Column('item_nama', sa.String(length=200), nullable=True))
    op.add_column('purchase_invoice_detail', sa.Column('item_satuan', sa.String(length=50), nullable=True))

    # 4) purchase_retur_detail — downstream item bebas
    op.alter_column('purchase_retur_detail', 'barang_id', existing_type=sa.UUID(), nullable=True)
    op.add_column('purchase_retur_detail', sa.Column('item_nama', sa.String(length=200), nullable=True))
    op.add_column('purchase_retur_detail', sa.Column('item_satuan', sa.String(length=50), nullable=True))


def downgrade() -> None:
    # 4) purchase_retur_detail
    op.drop_column('purchase_retur_detail', 'item_satuan')
    op.drop_column('purchase_retur_detail', 'item_nama')
    op.alter_column('purchase_retur_detail', 'barang_id', existing_type=sa.UUID(), nullable=False)

    # 3) purchase_invoice_detail
    op.drop_column('purchase_invoice_detail', 'item_satuan')
    op.drop_column('purchase_invoice_detail', 'item_nama')
    op.alter_column('purchase_invoice_detail', 'barang_id', existing_type=sa.UUID(), nullable=False)

    # 2) penerimaan_barang_detail
    op.alter_column('penerimaan_barang_detail', 'satuan_id', existing_type=sa.UUID(), nullable=False)
    op.drop_column('penerimaan_barang_detail', 'item_satuan')
    op.drop_column('penerimaan_barang_detail', 'item_nama')
    op.alter_column('penerimaan_barang_detail', 'barang_id', existing_type=sa.UUID(), nullable=False)

    # 1) purchase_order_detail
    op.drop_column('purchase_order_detail', 'pph23')
    op.drop_column('purchase_order_detail', 'pph23_applicable')
    op.drop_column('purchase_order_detail', 'item_satuan')
    op.drop_column('purchase_order_detail', 'item_nama')
    op.alter_column('purchase_order_detail', 'barang_id', existing_type=sa.UUID(), nullable=False)
