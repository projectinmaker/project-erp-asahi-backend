"""Update ASAHI #087 — Fix overflow diskon_global penawaran (Numeric 5,2 → 18,2).

Latar belakang (catatan update user #087):

Update #086 mengubah semantik diskon dari PERSENTASE menjadi NOMINAL Rp
(diskon per item & diskon global) untuk 4 dokumen: Penawaran, Sales Order,
Pesanan Pembelian, Invoice Pembelian. Migration #086 (cp0000000044) sudah
melebarkan kolom-kolom diskon terkait ke Numeric(18,2) — KECUALI
``penawaran.diskon_global`` yang di-skip karena model Python-nya sudah
tertulis Numeric(18,2). Faktanya di database produksi kolom tersebut masih
Numeric(5,2) (maks. 999,99) — nilai diskon nominal (mis. Rp 500.000) gagal
disimpan:

    psycopg2.errors.NumericValueOutOfRange: numeric field overflow
    DETAIL: A field with precision 5, scale 2 must round to an absolute
    value less than 10^3.

Migration ini menuntaskan yang terlewat: ALTER ``penawaran.diskon_global``
menjadi Numeric(18,2). Idempotent — aman dijalankan meskipun kolom sudah
18,2 (mis. environment dev yang kebetulan sudah lebar).

Downgrade: kembali Numeric(5,2) (jalur development saja — nilai nominal
besar akan gagal cast).
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'cp0000000045'
down_revision: str = 'cp0000000044'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # === Update #087 — lebarkan penawaran.diskon_global (nominal Rp) ke
    # Numeric(18,2); kolom ini terlewat oleh cp0000000044. Tidak ada backfill
    # (semantik sudah nominal sejak #086; cp0000000044 sudah mengonversi
    # data lama pada tabel-tabel yang di-alter). ===
    op.alter_column(
        'penawaran', 'diskon_global',
        type_=sa.Numeric(18, 2),
        existing_type=sa.Numeric(5, 2),
        existing_nullable=False,
        postgresql_using='diskon_global::numeric(18,2)',
    )


def downgrade() -> None:
    op.alter_column(
        'penawaran', 'diskon_global',
        type_=sa.Numeric(5, 2),
        existing_type=sa.Numeric(18, 2),
        existing_nullable=False,
        postgresql_using='diskon_global::numeric(5,2)',
    )
