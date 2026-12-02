"""Update ASAHI #086 — Diskon NOMINAL (Rp) + Penawaran langsung FINAL + SO multi-penawaran.

Tiga perubahan utama (catatan update user #086):

1. DISKON PERSENTASE → NOMINAL (Rp)
   Input diskon per item dan diskon global diubah dari persentase menjadi
   nominal rupiah (sama seperti input harga) untuk 4 dokumen:
   - Penawaran (penawaran / penawaran_detail)
   - Sales Order (sales_order / sales_order_detail)
   - Pesanan Pembelian (purchase_order / purchase_order_detail)
   - Invoice Pembelian (purchase_invoice / purchase_invoice_detail)

   Migration ini melebarkan tipe kolom diskon menjadi Numeric(18,2) dan
   BACKFILL otomatis: nilai % lama dikonversi menjadi nominal Rp yang setara
   (nilai potongan yang benar-benar diterapkan saat dokumen dibuat), sehingga
   total dokumen lama (sub_total/total_diskon/grand_total) TIDAK berubah:

     detail      : diskon_nominal = ROUND(harga * qty * diskon% / 100, 2)
     header global: diskon_nominal = ROUND((sub_total − Σ diskon_nominal baris)
                                       * diskon_global% / 100, 2)

2. PENAWARAN LANGSUNG FINAL (SELESAI) SAAT DIBUAT
   Penawaran baru (create maupun hasil Revisi) langsung berstatus SELESAI
   (final) — bukan DRAFT — sehingga bisa langsung DIREVISI atau dibuatkan SO.
   Perubahan perilaku di service; dokumen lama TIDAK dimigrasi (DRAFT lama
   tetap bisa diedit langsung — kompatibel).

3. SATU SO DARI BEBERAPA PENAWARAN (merge 2 penawaran → 1 SO)
   Tabel junction baru ``sales_order_penawaran`` mencatat SEMUA penawaran
   sumber sebuah SO (kolom lama sales_order.penawaran_id tetap dipakai sebagai
   sumber utama/primer untuk kompatibilitas penuh). Backfill: setiap SO lama
   yang punya penawaran_id otomatis mendapat 1 baris junction.

Downgrade: kolom kembali Numeric(5,2) (nilai nominal dipotong presisi —
data nominal besar akan gagal; jalur downgrade hanya untuk development) dan
tabel junction di-drop.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'cp0000000044'
down_revision: str = 'cp0000000043'
branch_labels = None
depends_on = None

# (tabel, kolom) yang semantiknya berubah dari PERSEN → NOMINAL Rp.
# Detail: Numeric(5,2) → Numeric(18,2). Header global: → Numeric(18,2)
# (penawaran.diskon_global sudah 18,2 — cukup di-skip ALTER).
# pengiriman_barang_detail.diskon = snapshot diskon LINE SO (informatif;
# ikut nominal karena SO line kini nominal).
NOMINAL_COLUMNS = [
    ('penawaran_detail', 'diskon'),
    ('sales_order_detail', 'diskon'),
    ('purchase_order_detail', 'diskon'),
    ('purchase_invoice_detail', 'diskon'),
    ('sales_order', 'diskon_global'),
    ('purchase_order', 'diskon_global'),
    ('purchase_invoice', 'diskon_global'),
    ('pengiriman_barang_detail', 'diskon'),
]


def upgrade() -> None:
    # 1a. Lebarkan kolom diskon ke Numeric(18,2) supaya muat nominal Rp.
    for table, column in NOMINAL_COLUMNS:
        op.alter_column(
            table, column,
            type_=sa.Numeric(18, 2),
            existing_type=sa.Numeric(5, 2),
            existing_nullable=True,
            postgresql_using=f'{column}::numeric(18,2)',
        )

    # 1b. BACKFILL % → nominal (per dokumen: baris dulu, baru global header).
    #     Nilai nominal = nilai potongan yang benar-benar diterapkan saat ini
    #     sehingga total dokumen lama tidak berubah sama sekali.
    for detail_table, fk, header_table in (
        ('penawaran_detail', 'penawaran_id', 'penawaran'),
        ('sales_order_detail', 'sales_order_id', 'sales_order'),
        ('purchase_order_detail', 'purchase_order_id', 'purchase_order'),
        ('purchase_invoice_detail', 'purchase_invoice_id', 'purchase_invoice'),
    ):
        # Baris: nominal = harga × qty × % / 100 (dibulatkan 2 desimal —
        # sama dengan money() di document_totals.refresh_totals lama).
        op.execute(
            f"""
            UPDATE {detail_table}
               SET diskon = ROUND(harga * qty * COALESCE(diskon, 0) / 100.0, 2)
             WHERE COALESCE(diskon, 0) <> 0
            """
        )
        # Header global: nominal = (sub_total bruto − Σ nominal baris) × % / 100.
        op.execute(
            f"""
            UPDATE {header_table} h
               SET diskon_global = GREATEST(
                     ROUND(
                       (h.sub_total - COALESCE(line_totals.line_nominal, 0))
                       * COALESCE(h.diskon_global, 0) / 100.0, 2
                     ),
                     0
                   )
              FROM (
                     SELECT {fk} AS doc_id,
                            SUM(COALESCE(diskon, 0)) AS line_nominal
                       FROM {detail_table}
                      GROUP BY {fk}
                    ) AS line_totals
             WHERE line_totals.doc_id = h.id
               AND COALESCE(h.diskon_global, 0) <> 0
            """
        )

    # 1c. Snapshot DO (pengiriman_barang_detail.diskon — informatif, ikut
    #     konversi baris sederhana supaya konsisten dengan SO nominal).
    op.execute(
        """
        UPDATE pengiriman_barang_detail
           SET diskon = ROUND(harga * qty * COALESCE(diskon, 0) / 100.0, 2)
         WHERE COALESCE(diskon, 0) <> 0
        """
    )

    # 2/3. Tabel junction SO ↔ Penawaran (SO dari beberapa penawaran sekaligus).
    op.create_table(
        'sales_order_penawaran',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text('gen_random_uuid()')),
        sa.Column('sales_order_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('sales_order.id', ondelete='CASCADE'),
                  nullable=False, index=True),
        sa.Column('penawaran_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('penawaran.id', ondelete='CASCADE'),
                  nullable=False, index=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text('now()')),
        sa.UniqueConstraint('sales_order_id', 'penawaran_id',
                            name='uq_so_penawaran_pair'),
    )

    # Backfill junction dari link lama (SO → 1 penawaran).
    op.execute(
        """
        INSERT INTO sales_order_penawaran (sales_order_id, penawaran_id, created_at, updated_at)
        SELECT so.id, so.penawaran_id, so.created_at, so.created_at
          FROM sales_order so
         WHERE so.penawaran_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_table('sales_order_penawaran')

    # Kembalikan presisi kolom (jalur dev saja — nominal besar bisa gagal cast).
    for table, column in reversed(NOMINAL_COLUMNS):
        op.alter_column(
            table, column,
            type_=sa.Numeric(5, 2),
            existing_type=sa.Numeric(18, 2),
            existing_nullable=True,
            postgresql_using=f'{column}::numeric(5,2)',
        )
