"""Update ASAHI #085 — ROP: status PROSES/SELESAI + kolom rev (revisi edit).

Perubahan alur status Request Order Part (jawaban user, paket #085):

    DRAFT --"Buat ROP"--> PROSES --semua item dibelanjakan PO--> SELESAI

- ``PROSES``  : dokumen sudah diterbitkan Engineering (dulu langsung DIBUAT /
   final). Masih BISA diedit oleh semua user yang mengakses modul Produksi;
   setiap simpan edit menaikkan ``rev`` (tampil "ROP ASI/2026/001 Rev.1").
- ``SELESAI`` : otomatis saat SELURUH item ROP sudah dibelanjakan PO aktif
   (status PO != DIBATALKAN — termasuk draft; Opsi A #085) atau stok gudang
   mencukupi. Terkunci (read-only), hanya lihat/cetak/batalkan.
- ``DIBUAT``  : LEGACY — ROP lama sebelum #085. TANPA migrasi data: tetap
   disimpan apa adanya dan DIIKUTKAN sebagai SELESAI di filter/tampilan
   (dokumen lama dianggap selesai, tidak reset).

Migration ini:
1. Menambah dua nilai enum PostgreSQL ``statusrequestorderpart``:
       ALTER TYPE statusrequestpart ADD VALUE IF NOT EXISTS 'PROSES';
       ALTER TYPE statusrequestorderpart ADD VALUE IF NOT EXISTS 'SELESAI';
   (PostgreSQL 16 mengizinkan ADD VALUE di dalam transaksi selama nilai
   barunya tidak dipakai di transaksi yang sama — pola rbac00000002.)
2. Menambah kolom ``request_order_part.rev`` (Integer, default 0 — jumlah
   revisi edit; 0 = belum pernah diedit pasca-terbit, tampil tanpa "Rev.").

Downgrade: kolom rev di-drop; nilai enum tidak bisa dihapus di PostgreSQL
(no-op — kolom lama tidak memakai nilai baru).
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'cp0000000043'
down_revision: str = 'cp0000000042'
branch_labels = None
depends_on = None

STATUS_ENUM = 'statusrequestorderpart'


def upgrade() -> None:
    op.execute(f"ALTER TYPE {STATUS_ENUM} ADD VALUE IF NOT EXISTS 'PROSES'")
    op.execute(f"ALTER TYPE {STATUS_ENUM} ADD VALUE IF NOT EXISTS 'SELESAI'")
    op.add_column(
        'request_order_part',
        sa.Column('rev', sa.Integer(), nullable=False, server_default='0'),
    )


def downgrade() -> None:
    op.drop_column('request_order_part', 'rev')
    # No-op: PostgreSQL tidak mendukung penghapusan nilai enum.
    pass
