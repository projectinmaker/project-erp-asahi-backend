"""Update ASAHI #097 — Pindah Buku: kolom PENERIMA (nama penerima dana).

Catatan update user: "Modul kas&bank — Pindah Buku — tambah field penerima
di pindah buku".

Tambah kolom `transfer_bank.penerima` VARCHAR(255) NULL — nama orang/pihak
yang menerima dana; diisi di form Pindah Buku (opsional) dan tampil di
cetakan Bukti Pindah Buku. Pola kolom sama seperti `penerima` di tabel
`pembayaran_kas` (cp0000000005 — "Bayar Pemasok" print fields).

Tidak ada backfill; dokumen lama tanpa nilai tetap valid (tampil kosong).
Nullable tanpa default — aman bagi data yang sudah ada.

Downgrade: drop kolom (nilai penerima dibuang).
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'cp0000000047'
down_revision: str = 'cp0000000046'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('transfer_bank', sa.Column('penerima', sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column('transfer_bank', 'penerima')
