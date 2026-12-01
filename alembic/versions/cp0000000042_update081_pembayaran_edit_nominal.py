"""Update #081 — edit nominal Pembayaran + alasan edit.

Permintaan user (Kas & Bank → Pembayaran): "tambah fitur edit di kolom Aksi
Pembayaran agar nominalnya bisa diedit dan tambahkan kolom alasan kenapa
diedit".

Tabel ``pembayaran_kas`` bertambah 3 kolom (semua opsional — dokumen lama
tidak berubah):
- ``alasan_edit`` TEXT — alasan kenapa nominal diedit (wajib diisi saat edit;
  ditampilkan sebagai kolom "Alasan Edit" di daftar Pembayaran);
- ``edited_by_id`` UUID → ``pengguna.id`` — siapa yang melakukan edit;
- ``edited_at`` TIMESTAMPTZ — kapan edit dilakukan.

Edit nominal pada dokumen SELESAI (posted) membalik jurnal lama + memposting
ulang jurnal baru pada tanggal dokumen yang sama; jejak audit tetap utuh
(jurnal pembalik + jurnal baru + event workflow 'edit').

Revision ID: cp0000000042
Revises: cp0000000041
Create Date: 2026-12-01 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'cp0000000042'
down_revision: Union[str, Sequence[str], None] = 'cp0000000041'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('pembayaran_kas', sa.Column('alasan_edit', sa.Text(), nullable=True))
    op.add_column('pembayaran_kas', sa.Column('edited_by_id', sa.UUID(), nullable=True))
    op.add_column('pembayaran_kas', sa.Column('edited_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        'fk_pembayaran_kas_edited_by', 'pembayaran_kas', 'pengguna',
        ['edited_by_id'], ['id'],
    )


def downgrade() -> None:
    op.drop_constraint('fk_pembayaran_kas_edited_by', 'pembayaran_kas', type_='foreignkey')
    op.drop_column('pembayaran_kas', 'edited_at')
    op.drop_column('pembayaran_kas', 'edited_by_id')
    op.drop_column('pembayaran_kas', 'alasan_edit')
