#!/usr/bin/env python3
"""
reset_transaksi.py — Reset data transaksi ASAHI BOOKS ERP
==========================================================

Menghapus SEMUA data transaksi hasil test per modul (jurnal, penjualan
(termasuk Penawaran & Tukar Faktur), pembelian, kas & bank, persediaan,
aset tetap, pelunasan, workflow, histori dokumen terhapus, dsb.) TANPA
menyentuh:

  - Akun Perkiraan (COA) — struktur akun tetap utuh; snapshot saldo awal
    piutang/hutang/kas-bank kini IKUT dinol-kan (update #42, lihat bawah)
  - Setting Akun + Setting Aplikasi global (app_setting, mis. metode
    valuasi)
  - Master data menu Pengaturan (Pelanggan, Supplier, Barang + konversi
    satuan, Satuan, Gudang, Kategori Barang, Kategori Aset, Syarat Bayar,
    Biaya Tambahan, Kas/Bank Akun, Karyawan)
  - Pengaturan perusahaan: Company Profile, Mata Uang, Rekening Bank,
    Alamat Pengiriman
  - Pengguna + password + RBAC (roles, permissions, override)

Gunakan --reset-master bila master data tertentu juga ingin dikosongkan
(Pelanggan, Supplier, Gudang, Kategori Barang, Satuan, Karyawan — lihat
detail di opsi di bawah).

AKUN SUBLEDGER OTOMATIS (update #14):
  Setiap Pelanggan/Supplier baru otomatis mendapat akun subledger
  'Piutang - {Nama}' / 'Hutang - {Nama}' di COA. Saat --reset-master
  mengosongkan Pelanggan/Supplier, akun-akun itu kini IKUT DIHAPUS
  (sebelumnya tertinggal sebagai baris yatim bertanda miring di halaman
  Pelanggan/Supplier: 'Hutang - PT CONTOH', kode 211xxx/112xxx, tanpa
  data master). Yang dihapus HANYA akun bernama 'Hutang - ...' /
  'Piutang - ...' yang sudah tidak dipakai siapa pun; akun induk
  (mis. 211000 Hutang Usaha), akun yang masih di-link master lain, akun
  yang dipakai tabel lain (setting akun, kas/bank, barang, dsb.), dan
  akun yang punya sub-akun DIPERTAHANKAN. Akun hasil link manual
  (supplier-from-coa, nama bebas) juga dipertahankan. Opsi
  --keep-akun-subledger mengembalikan perilaku lama (semua akun COA
  dibiarkan); --clean-akun-yatim membersihkan akun yatim walau master
  Pelanggan/Supplier tidak direset.

SALDO AWAL INPUT — PIUTANG / HUTANG / KAS & BANK (update #42):
  Reset kini juga menghapus saldo awal yang pernah diinput user, apa pun
  pintunya: saldo awal piutang per Pelanggan (jurnal tipe SALDO_AWAL_AR),
  hutang per Supplier (SALDO_AWAL_AP), per akun dari daftar Akun
  Perkiraan termasuk Kas & Bank (SALDO_AWAL_AKUN), dan set global
  SA-INIT/SA-{tahun}. Jurnalnya memang SELALU ikut terhapus karena
  seluruh tabel jurnal ikut dikosongkan; yang BARU sekarang: snapshot
  saldo yang tertinggal juga dibersihkan —
    - kas_bank_akun.saldo dinol-kan (halaman Kas & Bank bersih)
    - akun_perkiraan.saldo + tanggal dinol-kan untuk akun kas/bank,
      sub-akun 'Piutang - ...' dan 'Hutang - ...'
  Sebelum update ini snapshot itu dibiarkan sehingga saldo awal lama masih
  tampak di halaman Kas/Bank & Akun Perkiraan padahal jurnal pendukungnya
  sudah tidak ada. Opsi --keep-saldo-awal mengembalikan perilaku lama
  (snapshot dipertahankan); --reset-saldo-awal tetap tersedia untuk
  menol-kan SEMUA snapshot COA (termasuk akun lain dari form Saldo Awal
  global: persediaan, modal, dsb.).

Semua penghapusan berjalan dalam SATU TRANSAKSI database. Jumlah baris
semua tabel master yang dipertahankan dihitung sebelum & sesudah; kalau
ada yang berubah (di luar akun subledger yang memang dihapus), seluruh
operasi di-ROLLBACK otomatis (tidak ada setengah-reset).

Usage:
    cd project-erp-asahi-backend
    python3 scripts/reset_transaksi.py --dry-run    # lihat rencana dulu
    python3 scripts/reset_transaksi.py              # interaktif (ketik RESET)
    python3 scripts/reset_transaksi.py --yes        # tanpa konfirmasi
    python3 scripts/reset_transaksi.py --list       # lihat klasifikasi tabel

    # Reset transaksi + master data (Pelanggan, Supplier, Gudang, Kategori
    # Barang, Satuan, Karyawan — konfirmasi interaktif: ketik RESET MASTER).
    # Akun subledger 'Piutang - ' / 'Hutang - ' ikut dibersihkan (update #14):
    python3 scripts/reset_transaksi.py --reset-master --dry-run
    python3 scripts/reset_transaksi.py --reset-master --yes

    # Reset master data tertentu saja (dipisah koma):
    python3 scripts/reset_transaksi.py --reset-master=pelanggan,supplier

    # Reset transaksi saja TAPI bersihkan akun subledger yatim yang
    # tertinggal dari reset-reset sebelumnya:
    python3 scripts/reset_transaksi.py --clean-akun-yatim --yes

    # Perilaku lama: reset master TANPA menyentuh akun COA subledger:
    python3 scripts/reset_transaksi.py --reset-master --keep-akun-subledger

    # Perilaku lama (sebelum update #42): pertahankan snapshot saldo awal
    # (kas_bank_akun.saldo + akun_perkiraan.saldo piutang/hutang/kas-bank);
    # jurnal SALDO_AWAL tetap ikut terhapus karena tabel jurnal dikosongkan:
    python3 scripts/reset_transaksi.py --keep-saldo-awal --yes

    # Hapus permanen TANPA backup JSON (pelanggan/supplier) — konfirmasi
    # interaktif meminta kata 'RESET MASTER PERMANEN':
    python3 scripts/reset_transaksi.py --reset-master --no-backup --yes

    # Pulihkan pelanggan/supplier (+ akun subledger-nya) dari backup:
    python3 scripts/restore_master.py backups/master-backup-pelanggan-supplier-YYYYMMDD-HHMMSS.json

    # Windows (PowerShell):
    python scripts\\reset_transaksi.py --dry-run

    # Dengan Poetry:
    poetry run python scripts/reset_transaksi.py --dry-run

Opsi:
    --db URL              Override DATABASE_URL untuk sekali jalan.
    --dry-run             Tampilkan rencana + jumlah baris, tanpa menghapus.
    --yes                 Langsung eksekusi tanpa konfirmasi interaktif.
    --keep-stok           Jangan sentuh modul persediaan sama sekali
                          (dokumen stok, mutasi, kartu stok, saldo gudang,
                          dan kolom barang.stok). Berguna kalau saldo awal
                          stok sudah di-set rapi dan tidak mau diulang.
                          Catatan: link Sales Order di permintaan_barang
                          (kolom sales_order_id) otomatis di-NULL-kan karena
                          dokumen SO ikut dihapus.
    --keep-saldo-awal     Pertahankan snapshot saldo awal (perilaku lama
                          sebelum update #42): kas_bank_akun.saldo dan
                          akun_perkiraan.saldo akun kas/bank/piutang/hutang
                          tidak disentuh. Jurnal SALDO_AWAL tetap ikut
                          terhapus karena tabel jurnal memang dikosongkan.
                          Tidak bisa digabung dengan --reset-saldo-awal.
    --reset-saldo-awal    Nol-kan SEMUA snapshot akun_perkiraan.saldo +
                          tanggal saldo awalnya — termasuk akun DI LUAR
                          piutang/hutang/kas-bank (mis. persediaan/modal
                          dari form Saldo Awal global). Tanpa flag ini,
                          snapshot piutang/hutang/kas-bank memang sudah
                          dinol-kan otomatis (update #42).
    --reset-kas-saldo     Nol-kan snapshot saldo kas/bank (kas_bank_akun.
                          saldo). Kini perilaku DEFAULT (update #42); flag
                          tetap diterima untuk kompatibilitas dan hanya
                          berguna bersama --keep-saldo-awal (nol-kan kas/
                          bank saja, snapshot COA lain dipertahankan).
    --reset-master [LIST] Kosongkan master data juga. Tanpa nilai / 'all' =
                          keenam master: pelanggan, supplier, gudang,
                          kategori (kategori_barang), satuan, karyawan.
                          Subset: --reset-master=pelanggan,supplier (dipisah
                          koma; alias 'kategori_barang' juga diterima).
                          Bonus: pilihan 'barang' untuk reset stok master
                          barang saja.
                          DEPENDENSI OTOMATIS: reset kategori/satuan/barang
                          ikut menghapus barang + barang_satuan (konversi
                          satuan) karena barang.kategori_id & barang.satuan_id
                          NOT NULL — data barang tidak boleh menggantung.
                          TIDAK BISA digabung --keep-stok bila gudang atau
                          barang ikut direset (data persediaan menunjuk
                          keduanya dengan FK NOT NULL).
                          Master lain TETAP dipertahankan: Kas/Bank Akun,
                          Kategori Aset, Syarat Bayar, Biaya Tambahan,
                          COA, Pengguna/RBAC.
                          BACKUP OTOMATIS (update #13): reset yang menyentuh
                          pelanggan/supplier menulis backup JSON lengkap ke
                          backups/ SEBELUM menghapus — reset dibatalkan bila
                          backup gagal ditulis. Pulihkan kapan saja via
                          scripts/restore_master.py <file-backup>.
                          AKUN SUBLEDGER (update #14): akun COA otomatis
                          'Piutang - ...' / 'Hutang - ...' milik data yang
                          dihapus ikut dibersihkan (ikut masuk backup) —
                          lihat penjelasan di atas.
    --keep-akun-subledger Jangan hapus akun subledger otomatis saat reset
                          master (perilaku update #13: akun 'Hutang - ...'
                          tetap ada & bebas dipakai ulang). Tidak bisa
                          digabung dengan --clean-akun-yatim.
    --clean-akun-yatim    Bersihkan akun subledger yatim ('Hutang - ...' /
                          'Piutang - ...' yang tidak di-link master mana pun)
                          walau Pelanggan/Supplier TIDAK direset — untuk
                          membereskan sisa reset-reset lama. Tetap
                          menjalankan reset transaksi penuh seperti biasa;
                          akun yang masih di-link pelanggan/supplier aktif
                          TIDAK disentuh.
    --no-backup           Lewati backup JSON otomatis pelanggan/supplier
                          (hapus PERMANEN tanpa jalan pulang; konfirmasi
                          interaktif meminta kata 'RESET MASTER PERMANEN').
                          Inilah SATU-SATUNYA cara menghapus permanen
                          pelanggan/supplier — dari aplikasi/UI penghapusan
                          selalu soft (status -> NONAKTIF).
    --backup-dir DIR      Direktori tujuan backup otomatis (default: folder
                          'backups/' di root project).
    --list                Tampilkan klasifikasi tabel KEEP/WIPE lalu keluar.

Efek setelah reset (yang diharapkan):
    - Nomor dokumen otomatis mulai dari -001 lagi (dihitung dari data
      tersisa di database) — termasuk Penawaran (PEN-) dan Tukar Faktur
      (TF-).
    - Semua periode kembali terbuka (penutupan_periode dihapus).
    - Halaman Saldo Awal tampak "belum di-set" karena jurnal SALDO_AWAL
      ikut terhapus — input ulang kapan saja lewat menu. Saldo awal
      piutang per Pelanggan, hutang per Supplier, dan saldo awal Kas &
      Bank per akun juga bersih: snapshot kas_bank_akun.saldo serta
      akun_perkiraan.saldo (akun piutang/hutang/kas-bank) dinol-kan
      (update #42; --keep-saldo-awal untuk mempertahankan snapshot).
    - Idempotency-Key lama bisa dipakai ulang (cache idempotent_operation
      dikosongkan).
    - Login user / password / role tidak berubah sama sekali.
    - Dengan --reset-master: master terpilih kosong total (hard delete,
      termasuk yang ber-status NONAKTIF) — input ulang lewat menu
      Pengaturan. Pelanggan & Supplier otomatis dibackup dulu ke JSON
      (backups/) dan bisa dipulihkan kapan saja lewat
      scripts/restore_master.py — kecuali dijalankan dengan --no-backup.
      Akun subledger otomatis 'Piutang - ...' / 'Hutang - ...' milik data
      terhapus ikut dihapus (ikut dibackup; akun yang dipakai tabel lain
      dipertahankan). Akun COA lain — termasuk hasil link manual
      (supplier-from-coa) — tetap ada dan bebas dipakai ulang.

Changelog:
    2026-12-03  + WIPE : sales_order_penawaran (tabel penghubung Sales Order
                         dengan Penawaran). Sebelumnya belum terklasifikasi
                         sehingga script menolak jalan.
    2026-11-19  + AUTO_WIPE_WITH_MASTER: approval_approver ikut dihapus
                         otomatis bila --reset-master menyentuh master yang
                         ditunjuk FK-nya (mis. karyawan). Hanya tabel di
                         daftar eksplisit itu; pengguna/roles tidak pernah
                         ikut. Pesan error FK NOT NULL juga tidak lagi
                         menyebut --keep-stok saja.
    2026-11-19  + KEEP : approval_config, approval_approver (konfigurasi
                         approval: aturan dan daftar approver). Ini
                         pengaturan, bukan transaksi, jadi dipertahankan;
                         histori approval per dokumen tetap terhapus lewat
                         document_workflow/workflow_event. Sebelumnya belum
                         terklasifikasi sehingga script menolak jalan.
    2026-11-10  + WIPE : voucher_memorial, voucher_memorial_detail (Voucher
                         Memorial / jurnal memorial beserta rinciannya);
                         sebelumnya belum terklasifikasi sehingga script
                         menolak jalan.
    2026-11-05  + WIPE : penawaran_katalog_item (item katalog di Penawaran),
                         sales_order_termin (termin pembayaran Sales Order).
                         Keduanya anak dari dokumen transaksi; sebelumnya
                         belum terklasifikasi sehingga script menolak jalan.
    2026-11-04  + Saldo awal input ikut dihapus secara default (update #42):
                 jurnal SALDO_AWAL semua varian (set global SA-INIT/SA-{tahun},
                 piutang per Pelanggan SALDO_AWAL_AR, hutang per Supplier
                 SALDO_AWAL_AP, per akun SALDO_AWAL_AKUN) memang sudah selalu
                 terhapus via wipe jurnal; kini snapshot tersisa juga
                 dibersihkan: kas_bank_akun.saldo dinol-kan, akun_perkiraan.
                 saldo + tanggal dinol-kan untuk akun kas/bank dan sub-akun
                 'Piutang - ...'/'Hutang - ...'. Opsi baru --keep-saldo-awal
                 mempertahankan snapshot (perilaku lama); --reset-saldo-awal
                 kini juga meng-NULL-kan tanggal dan tetap menol-kan SEMUA
                 snapshot COA; --reset-kas-saldo jadi default (no-op kecuali
                 digabung --keep-saldo-awal).
    2026-10-26  + Tabel yang terdaftar di model tapi tidak ada di database
                (migrasi belum jalan / tabel sudah di-drop) kini dilewati
                dengan peringatan, bukan membuat script gagal dengan
                'relation ... does not exist'.
    2026-10-20  + WIPE : kas_identifikasi, kas_identifikasi_rincian (Kas &
                         Bank), lppb, lppb_detail (Pembelian),
                         penutupan_tahun (tutup tahun — periode/tahun
                         kembali terbuka), document_cancellation (histori
                         pembatalan dokumen). Sebelumnya belum
                         terklasifikasi sehingga script menolak jalan.
    2026-10-13  + WIPE : request_order_part, request_order_part_item
                         (modul Request Order Part — dokumen transaksi
                         beserta item-nya; sebelumnya belum terklasifikasi
                         sehingga script menolak jalan).
    2026-10-12  + KEEP : company_profile, mata_uang, rekening_bank,
                         alamat_pengiriman (tabel baru dari migrasi
                         terbaru yang sebelumnya belum terklasifikasi —
                         script menolak jalan). Semuanya master/pengaturan
                         sehingga tidak ikut dihapus saat reset.
    2026-10-05  + Akun subledger otomatis (update #14): --reset-master yang
                menyentuh pelanggan/supplier kini ikut menghapus akun COA
                'Piutang - {Nama}' / 'Hutang - {Nama}' (auto-created) milik
                data yang dihapus + akun yatim senama yang tidak dipakai
                siapa pun — halaman Pelanggan/Supplier bersih dari baris
                miring tanpa master. Baris akun yang dihapus ikut masuk
                backup JSON (direstore bersama masternya). Proteksi: akun
                induk/root (setting akun), akun yang masih di-link data
                hidup, akun yang direferensikan tabel lain (barang,
                kas/bank, kategori aset, dsb.), dan akun yang punya
                sub-akun TIDAK dihapus. Opsi baru --keep-akun-subledger
                (perilaku lama) dan --clean-akun-yatim (bersih-bersih akun
                yatim tanpa reset master).
    2026-10-02  + Backup otomatis (update #13): --reset-master yang menyentuh
                pelanggan/supplier menulis backup JSON lengkap (semua kolom,
                semua status) ke backups/ SEBELUM menghapus — reset batal
                bila backup gagal. Pulihkan via scripts/restore_master.py
                (idempoten). --no-backup = hapus permanen eksplisit
                (konfirmasi 'RESET MASTER PERMANEN'); --backup-dir untuk
                lokasi khusus. Dari aplikasi/UI, hapus pelanggan/supplier
                tetap soft (NONAKTIF) — permanen hanya lewat script ini.
    2026-10-02  + --reset-master (update #11): kosongkan master data
                Pelanggan, Supplier, Gudang, Kategori Barang, Satuan,
                Karyawan (semua / subset). Reset kategori/satuan/barang
                otomatis menghapus barang + barang_satuan (FK NOT NULL).
                Ditolak bila digabung --keep-stok + reset gudang/barang.
                Konfirmasi interaktif meminta kata 'RESET MASTER'.
    2026-10-01  Selaras dengan update #3–#5:
                + WIPE : penawaran, penawaran_detail (update #3),
                         tukar_faktur, tukar_faktur_detail (update #4)
                + KEEP : app_setting (update #2 — setting global,
                         mis. metode valuasi)
                + --keep-stok kini otomatis me-NULL-kan
                  permintaan_barang.sales_order_id (link SO update #4)
                  karena tabel sales_order ikut dihapus.

Catatan keamanan:
    - Script TIDAK perlu dijalankan bersamaan dengan backend berhenti,
      tapi pastikan tidak ada user yang sedang aktif melakukan transaksi.
    - Tabel baru dari migrasi masa depan yang belum terdaftar di klasifikasi
      akan membuat script MENOLAK JALAN (fail-safe) — tambahkan dulu ke
      KEEP_TABLES / WIPE_TABLES di bawah.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

# Tambahkan root project ke sys.path (sama pola dengan bootstrap_admin.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# ============================================================
# KLASIFIKASI TABEL — sumber kebenaran script ini
# ============================================================

# Tabel modul persediaan yang bisa DIPERTAHANKAN lewat --keep-stok
STOK_TABLES = frozenset({
    "permintaan_barang",
    "pemindahan_barang",
    "penyesuaian_stok",
    "stok_mutasi",
    "stok_kartu_layer",
    "stock_balance",
})

# Master / konfigurasi — TIDAK PERNAH disentuh
KEEP_TABLES = frozenset({
    # COA & setting akuntansi + setting aplikasi global
    "akun_perkiraan",
    "setting_akun",
    "app_setting",  # key-value global (update #2: METODE_VALUASI, dsb.)
    # Master data (menu Pengaturan)
    "kategori_barang",
    "satuan",
    "gudang",
    "kategori_aset",
    "syarat_bayar",
    "biaya_tambahan",
    "pelanggan",
    "supplier",
    "barang",
    "barang_satuan",
    "kas_bank_akun",
    "karyawan",
    # Pengaturan perusahaan & referensi (menu Pengaturan)
    "company_profile",     # profil perusahaan (nama, alamat, NPWP, logo, dsb.)
    "mata_uang",           # master mata uang
    "rekening_bank",       # rekening bank perusahaan
    "alamat_pengiriman",   # master alamat pengiriman
    # Pengguna & RBAC v2
    "pengguna",
    "roles",
    "permissions",
    "role_permissions",
    "user_roles",
    "user_permission_overrides",
    "access_audit_logs",
    # Konfigurasi approval (siapa yang menyetujui dokumen apa)
    "approval_config",
    "approval_approver",
})

# Transaksi — dikosongkan saat reset
WIPE_TABLES = frozenset({
    # Jurnal
    "jurnal_umum",
    "jurnal_detail",
    "voucher_memorial",
    "voucher_memorial_detail",
    # Kas & Bank
    "penerimaan_kas",
    "penerimaan_rincian",
    "pembayaran_kas",
    "pembayaran_rincian",
    "transfer_bank",
    "rekonsiliasi_bank",
    "rekonsiliasi_bank_detail",
    "kas_identifikasi",
    "kas_identifikasi_rincian",
    # Penjualan (Penawaran & Tukar Faktur termasuk — update #3/#4)
    "penawaran",
    "penawaran_detail",
    "penawaran_katalog_item",
    "sales_order",
    "sales_order_detail",
    "sales_order_termin",
    "sales_order_penawaran",
    "pengiriman_barang",
    "pengiriman_barang_detail",
    "sales_invoice",
    "sales_invoice_detail",
    "sales_retur",
    "sales_retur_detail",
    "tukar_faktur",
    "tukar_faktur_detail",
    # Pembelian
    "purchase_order",
    "purchase_order_detail",
    "penerimaan_barang",
    "penerimaan_barang_detail",
    "purchase_invoice",
    "purchase_invoice_detail",
    "purchase_retur",
    "purchase_retur_detail",
    "purchase_invoice_receipt_match",
    "lppb",
    "lppb_detail",
    # Request Order Part
    "request_order_part",
    "request_order_part_item",
    # Aset Tetap
    "aset_tetap",
    "asset_event",
    # Pelunasan, workflow, histori, audit transaksional, dsb.
    "transaksi_biaya",
    "payment_allocation",
    "penutupan_periode",
    "penutupan_tahun",
    "document_workflow",
    "workflow_event",
    "idempotent_operation",
    "deleted_document_log",
    "document_cancellation",
}) | STOK_TABLES

# Grup tampilan (urutan yang rapi untuk output konsol)
WIPE_GROUPS = [
    ("Jurnal", [
        "jurnal_umum", "jurnal_detail", "voucher_memorial", "voucher_memorial_detail",
    ]),
    ("Kas & Bank", [
        "penerimaan_kas", "penerimaan_rincian", "pembayaran_kas", "pembayaran_rincian",
        "transfer_bank", "rekonsiliasi_bank", "rekonsiliasi_bank_detail",
        "kas_identifikasi", "kas_identifikasi_rincian",
    ]),
    ("Penjualan", [
        "penawaran", "penawaran_detail", "penawaran_katalog_item",
        "sales_order", "sales_order_detail", "sales_order_termin",
        "sales_order_penawaran",
        "pengiriman_barang", "pengiriman_barang_detail",
        "sales_invoice", "sales_invoice_detail", "sales_retur", "sales_retur_detail",
        "tukar_faktur", "tukar_faktur_detail",
    ]),
    ("Pembelian", [
        "purchase_order", "purchase_order_detail", "penerimaan_barang", "penerimaan_barang_detail",
        "purchase_invoice", "purchase_invoice_detail", "purchase_retur", "purchase_retur_detail",
        "purchase_invoice_receipt_match", "lppb", "lppb_detail",
    ]),
    ("Persediaan", [
        "permintaan_barang", "pemindahan_barang", "penyesuaian_stok",
        "stok_mutasi", "stok_kartu_layer", "stock_balance",
    ]),
    ("Request Order Part", ["request_order_part", "request_order_part_item"]),
    ("Aset Tetap", ["aset_tetap", "asset_event"]),
    ("Pelunasan / Workflow / Histori", [
        "transaksi_biaya", "payment_allocation", "penutupan_periode",
        "penutupan_tahun", "document_workflow", "workflow_event",
        "idempotent_operation", "deleted_document_log", "document_cancellation",
    ]),
]

KEEP_GROUPS = [
    ("COA & Setting", ["akun_perkiraan", "setting_akun", "app_setting"]),
    ("Master Data", [
        "barang", "barang_satuan", "pelanggan", "supplier", "kategori_barang",
        "satuan", "gudang", "kategori_aset", "syarat_bayar", "biaya_tambahan",
        "karyawan",
    ]),
    ("Pengaturan Perusahaan", [
        "company_profile", "mata_uang", "rekening_bank", "alamat_pengiriman",
    ]),
    ("Konfigurasi Approval", ["approval_config", "approval_approver"]),
    ("Kas/Bank Akun & Pengguna", ["kas_bank_akun", "pengguna"]),
    ("RBAC (role & permission)", [
        "roles", "permissions", "role_permissions", "user_roles",
        "user_permission_overrides", "access_audit_logs",
    ]),
]

# ============================================================
# RESET MASTER DATA (--reset-master)
# ============================================================

# Nama pilihan CLI -> tabel (alias dinormalisasi, huruf kecil)
MASTER_RESET_CHOICES: dict[str, str] = {
    "pelanggan": "pelanggan",
    "supplier": "supplier",
    "gudang": "gudang",
    "kategori": "kategori_barang",
    "kategori_barang": "kategori_barang",
    "satuan": "satuan",
    "karyawan": "karyawan",
    "barang": "barang",  # ekstra: reset master barang saja
}

# Default saat --reset-master tanpa nilai / 'all' / 'semua'
# (keenam master yang diminta user — update #11)
MASTER_RESET_ALL = ("pelanggan", "supplier", "gudang", "kategori", "satuan", "karyawan")

# Label tampilan (urutan rapi untuk output konsol)
MASTER_RESET_LABELS = [
    ("Pelanggan", "pelanggan"),
    ("Supplier", "supplier"),
    ("Gudang", "gudang"),
    ("Kategori Barang", "kategori_barang"),
    ("Satuan", "satuan"),
    ("Karyawan", "karyawan"),
    ("Barang", "barang"),
    ("Konversi Satuan", "barang_satuan"),
    ("Approver Approval", "approval_approver"),
]

# Tabel konfigurasi (normalnya KEEP) yang ikut dihapus otomatis HANYA bila
# salah satu FK-nya menunjuk master yang sedang direset (mis. approval_approver
# -> karyawan). Tanpa ini, reset karyawan gagal (FK NOT NULL) atau
# meninggalkan approver kosong (FK nullable di-NULL-kan). Daftar ini sengaja
# eksplisit: tabel KEEP lain (pengguna, roles, dst.) TIDAK pernah ikut
# terhapus otomatis.
AUTO_WIPE_WITH_MASTER = frozenset({"approval_approver"})

# Master yang otomatis di-backup ke JSON sebelum dihapus (update #13).
# Data pelanggan/supplier (kontak, NPWP, info bank, credit limit) terlalu
# berharga untuk dibuang tanpa jalan pulang. Hapus permanen keduanya hanya
# mungkin lewat script ini DAN harus eksplisit (--no-backup); dari aplikasi
# (UI) penghapusan pelanggan/supplier selalu soft (status -> NONAKTIF).
BACKUP_TABLES = frozenset({"pelanggan", "supplier"})

# ============================================================
# AKUN SUBLEDGER OTOMATIS (update #14)
# ============================================================
# Konvensi nama akun subledger auto-created:
#   supplier  -> 'Hutang - {Nama Supplier}'   (auto_create_hutang_coa)
#   pelanggan -> 'Piutang - {Nama Pelanggan}' (auto_create_piutang_coa)
# Nama supplier/pelanggan bisa berubah, tapi endpoint update selalu
# me-sync nama akun ke 'Hutang - {Nama baru}' / 'Piutang - {Nama baru}'
# sehingga prefiks ini stabil sebagai penanda akun subledger otomatis.
SUBLEDGER_FAMILIES: dict[str, dict] = {
    "hutang": {
        "prefix": "hutang - ",       # LOWER(nama) LIKE 'hutang - %'
        "master_table": "supplier",
        "master_fk": "akun_hutang_id",
        "label": "Hutang",
        "setting_key": "HUTANG_USAHA",
    },
    "piutang": {
        "prefix": "piutang - ",
        "master_table": "pelanggan",
        "master_fk": "akun_piutang_id",
        "label": "Piutang",
        "setting_key": "PIUTANG_USAHA",
    },
}

# Batas jumlah baris akun yang ditampilkan satu-satu di rencana
SUBLEDGER_SHOW_LIMIT = 15


def _jsonify(value):
    """Konversi nilai kolom DB -> tipe yang aman disimpan di JSON."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, uuid.UUID)):
        return str(value)
    return str(value)  # enum / tipe PG khusus lain (pelanggan/supplier tak memakainya)


def _write_master_backup(
    engine, metadata, tables: list[str], backup_dir: Path, reset_value: str,
    coa_ids: list[str] | None = None,
) -> Path:
    """Tulis seluruh baris tabel master terpilih ke file JSON (sebelum hapus).

    Dipanggil SETELAH konfirmasi user dan SEBELUM transaksi hapus — bila
    gagal (disk penuh, dsb.) script berhenti sehingga TIDAK ADA data yang
    terhapus tanpa backup. Mengembalikan path file backup yang ditulis.

    Update #14: parameter coa_ids — daftar id akun subledger yang akan
    dihapus; baris-baris akun_perkiraan TERSEBUT SAJA (bukan seluruh COA)
    ikut disimpan di bagian depan file supaya bisa dipulihkan bersama
    pelanggan/supplier-nya lewat restore_master.py.
    """
    from sqlalchemy import bindparam, text

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir.mkdir(parents=True, exist_ok=True)
    # Nama file tetap mengikuti master yang direset (akun_perkiraan adalah
    # muatan tambahan, bukan target reset).
    named = [t for t in tables if t != "akun_perkiraan"] or list(tables)
    path = backup_dir / f"master-backup-{'-'.join(sorted(named))}-{stamp}.json"

    payload = {
        "format": "asahi-master-backup",
        "version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "source_database": engine.url.render_as_string(hide_password=True),
        "reset_command": f"--reset-master={reset_value}",
        "tables": {},
    }
    try:
        with engine.connect() as conn:
            for t in tables:
                tbl = metadata.tables[t]
                order_col = "kode" if "kode" in tbl.columns else "id"
                if t == "akun_perkiraan" and coa_ids is not None:
                    # Subset akun subledger yang akan dihapus (update #14)
                    stmt = (
                        text('SELECT * FROM "akun_perkiraan" WHERE CAST(id AS TEXT) IN :ids')
                        .bindparams(bindparam("ids", expanding=True))
                    )
                    rows = [
                        {c.name: _jsonify(row[c.name]) for c in tbl.columns}
                        for row in conn.execute(stmt, {"ids": sorted(coa_ids)}).mappings()
                    ]
                    rows.sort(key=lambda r: (r.get("kode") or "", r.get("id") or ""))
                else:
                    rows = [
                        {c.name: _jsonify(row[c.name]) for c in tbl.columns}
                        for row in conn.execute(
                            text(f'SELECT * FROM "{t}" ORDER BY "{order_col}"')
                        ).mappings()
                    ]
                payload["tables"][t] = {
                    "count": len(rows),
                    "columns": [c.name for c in tbl.columns],
                    "rows": rows,
                }
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:
        raise SystemExit(
            f"[ERROR] Gagal menulis backup {path}: {exc}\n"
            "        Reset DIBATALKAN — tidak ada data yang terhapus."
        ) from exc
    return path


class SafetyAbort(Exception):
    """Dilempar ketika verifikasi keamanan gagal -> seluruh transaksi di-rollback."""


def _parse_master_reset(value: str) -> tuple[frozenset[str], list[str]]:
    """Parse nilai --reset-master menjadi (set tabel, daftar tabel auto-ikut).

    Dependensi FK NOT NULL di-expand otomatis:
      - kategori_barang / satuan direset -> barang ikut (barang.kategori_id
        & barang.satuan_id NOT NULL)
      - barang direset -> barang_satuan ikut (barang_satuan.barang_id
        NOT NULL)
    SystemExit dengan pesan jelas untuk pilihan tak dikenal.
    """
    value = (value or "").strip().lower()
    if not value or value in ("all", "semua"):
        picks = list(MASTER_RESET_ALL)
    else:
        picks = [p.strip().lower() for p in value.split(",") if p.strip()]

    tables: set[str] = set()
    for p in picks:
        t = MASTER_RESET_CHOICES.get(p)
        if t is None:
            known = ", ".join(MASTER_RESET_ALL) + " (+ barang)"
            raise SystemExit(
                f"[ERROR] Pilihan --reset-master tak dikenal: '{p}'\n"
                f"        Yang tersedia: {known}\n"
                "        Atau pakai tanpa nilai / 'all' untuk keenam master sekaligus."
            )
        tables.add(t)

    auto: list[str] = []
    if (tables & {"kategori_barang", "satuan"}) and "barang" not in tables:
        tables.add("barang")
        auto.append("barang")
    if "barang" in tables and "barang_satuan" not in tables:
        tables.add("barang_satuan")
        auto.append("barang_satuan")
    return frozenset(tables), auto


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="reset_transaksi.py",
        description=(
            "Reset data transaksi Asahi Books ERP (master & pengaturan tetap utuh). "
            "Opsi --reset-master juga mengosongkan master data tertentu "
            "(Pelanggan, Supplier, Gudang, Kategori Barang, Satuan, Karyawan) "
            "beserta akun subledger otomatisnya."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Contoh:\n"
            "  python3 scripts/reset_transaksi.py --dry-run\n"
            "  python3 scripts/reset_transaksi.py --yes\n"
            "  python3 scripts/reset_transaksi.py --keep-stok --yes\n"
            "  python3 scripts/reset_transaksi.py --keep-saldo-awal --yes\n"
            "  python3 scripts/reset_transaksi.py --reset-master --dry-run\n"
            "  python3 scripts/reset_transaksi.py --reset-master --yes\n"
            "  python3 scripts/reset_transaksi.py --reset-master=pelanggan,supplier --yes\n"
            "  python3 scripts/reset_transaksi.py --clean-akun-yatim --yes\n"
            "  python3 scripts/reset_transaksi.py --reset-master --keep-akun-subledger --yes\n"
            "  python3 scripts/reset_transaksi.py --db postgresql://user:pass@host:5432/dbname\n"
        ),
    )
    parser.add_argument(
        "--db", default=None,
        help="Override DATABASE_URL sekali jalan (contoh: postgresql://asahi_dev:asahi_dev_123@localhost:5432/asahi_erp_dev)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Tampilkan rencana & jumlah baris tanpa menghapus apa pun")
    parser.add_argument("--yes", action="store_true", help="Langsung eksekusi tanpa konfirmasi interaktif")
    parser.add_argument(
        "--keep-stok", action="store_true",
        help="Jangan sentuh modul persediaan (dokumen stok, mutasi, kartu stok, saldo gudang, barang.stok)",
    )
    parser.add_argument(
        "--keep-saldo-awal", action="store_true",
        help=(
            "Pertahankan snapshot saldo awal (kas_bank_akun.saldo + "
            "akun_perkiraan.saldo akun kas/bank/piutang/hutang) — perilaku "
            "sebelum update #42. Jurnal SALDO_AWAL tetap ikut terhapus "
            "karena tabel jurnal memang dikosongkan. Tidak bisa digabung "
            "dengan --reset-saldo-awal."
        ),
    )
    parser.add_argument(
        "--reset-saldo-awal", action="store_true",
        help=(
            "Nol-kan SEMUA snapshot akun_perkiraan.saldo + tanggal saldo "
            "awalnya — termasuk akun di luar piutang/hutang/kas-bank (mis. "
            "persediaan/modal dari form Saldo Awal global). Tanpa flag ini, "
            "snapshot piutang/hutang/kas-bank sudah dinol-kan otomatis."
        ),
    )
    parser.add_argument(
        "--reset-kas-saldo", action="store_true",
        help=(
            "Nol-kan snapshot saldo kas/bank (kas_bank_akun.saldo). Kini "
            "perilaku DEFAULT (update #42); hanya berguna bersama "
            "--keep-saldo-awal (nol-kan kas/bank saja, snapshot COA lain "
            "dipertahankan)."
        ),
    )
    parser.add_argument(
        "--reset-master", nargs="?", const="all", default=None, metavar="LIST",
        help=(
            "Kosongkan master data juga. Tanpa nilai / 'all' = keenam master: "
            "pelanggan, supplier, gudang, kategori, satuan, karyawan. "
            "Subset dipisah koma, mis. --reset-master=pelanggan,supplier. "
            "Reset kategori/satuan/barang otomatis ikut menghapus barang + "
            "barang_satuan (FK NOT NULL). Tidak kompatibel dengan --keep-stok "
            "bila gudang/barang ikut direset. Akun subledger otomatis "
            "'Piutang - ...' / 'Hutang - ...' milik data yang dihapus ikut "
            "dibersihkan (update #14; lihat --keep-akun-subledger)."
        ),
    )
    parser.add_argument(
        "--keep-akun-subledger", action="store_true",
        help=(
            "Jangan hapus akun subledger otomatis ('Piutang - ...' / "
            "'Hutang - ...') saat reset master — perilaku update #13 "
            "(akun tetap ada & bebas dipakai ulang). Tidak bisa digabung "
            "dengan --clean-akun-yatim."
        ),
    )
    parser.add_argument(
        "--clean-akun-yatim", action="store_true",
        help=(
            "Bersihkan akun subledger yatim ('Hutang - ...' / 'Piutang - ...' "
            "yang tidak di-link master mana pun) walau Pelanggan/Supplier "
            "tidak direset — untuk membereskan sisa reset lama. Akun yang "
            "masih dipakai pelanggan/supplier hidup tidak disentuh."
        ),
    )
    parser.add_argument(
        "--no-backup", action="store_true",
        help=(
            "Jangan buat backup JSON otomatis untuk Pelanggan/Supplier saat "
            "reset master menyentuh keduanya — hapus PERMANEN tanpa jalan "
            "pulang (konfirmasi interaktif meminta kata 'RESET MASTER PERMANEN')."
        ),
    )
    parser.add_argument(
        "--backup-dir", default=None, metavar="DIR",
        help="Direktori tujuan backup otomatis (default: folder 'backups/' di root project).",
    )
    parser.add_argument("--list", action="store_true", help="Tampilkan klasifikasi tabel KEEP/WIPE lalu keluar")
    return parser.parse_args()


def _count(conn, table: str) -> int:
    from sqlalchemy import text
    return int(conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar_one())


def _delete_order(metadata, wipe: frozenset[str]) -> list[str]:
    """Urutan DELETE child-dulu (tabel yang MERUJUK sebelum tabel yang DIRUJUK).

    Dihitung otomatis dari graf FK di metadata, jadi selalu benar walau
    schema berkembang. Self-reference (mis. jurnal_umum.reversal_of_id)
    diabaikan — satu statement DELETE FROM menghapus sekaligus sehingga
    tidak menyisakan referensi menggantung.
    """
    import graphlib

    graph: dict[str, set[str]] = {}
    for t in wipe:
        deps: set[str] = set()
        for fk in metadata.tables[t].foreign_keys:
            ref = fk.column.table.name
            if ref in wipe and ref != t:
                deps.add(ref)
        graph[t] = deps

    try:
        # static_order: tabel yang DIRUJUK duluan -> dibalik agar child duluan
        order = list(graphlib.TopologicalSorter(graph).static_order())
    except graphlib.CycleError as exc:
        raise SystemExit(
            f"[ERROR] Siklus FK antar tabel transaksi terdeteksi: {exc}\n"
            "         Hapus manual dengan DELETE berurutan atau laporkan ke developer."
        )
    order.reverse()
    return order


def _fk_keep_to_wipe(metadata, keep: frozenset[str], wipe: frozenset[str]) -> list[tuple[str, str]]:
    """Kolom FK di tabel KEEP yang menunjuk tabel WIPE (harus di-NULL-kan dulu).

    Hanya relevan pada mode --keep-stok (mis. penyesuaian_stok.jurnal_umum_id
    -> jurnal_umum). Kalau ada yang NOT NULL, script menolak jalan karena
    data yang dipertahankan akan menggantung.
    """
    out: list[tuple[str, str]] = []
    for t in sorted(keep):
        for fk in metadata.tables[t].foreign_keys:
            if fk.column.table.name in wipe:
                col = fk.parent
                if not col.nullable:
                    raise SystemExit(
                        f"[ERROR] Kolom {t}.{col.name} NOT NULL dan menunjuk tabel transaksi "
                        f"({fk.column.table.name}) yang akan dihapus, sehingga data yang "
                        "dipertahankan akan menggantung. Jalankan tanpa --keep-stok / kurangi "
                        "pilihan --reset-master, atau daftarkan tabel itu ke "
                        "AUTO_WIPE_WITH_MASTER bila memang konfigurasi yang boleh ikut dihapus."
                    )
                out.append((t, col.name))
    return out


def _sequences(conn, wipe: frozenset[str]) -> list[str]:
    """Daftar sequence milik tabel yang dihapus (untuk RESTART dari 1).

    Khusus PostgreSQL — dialect lain (mis. SQLite untuk testing) tidak
    punya sequence, kembalikan kosong.
    """
    from sqlalchemy import text
    if conn.dialect.name != "postgresql":
        return []
    rows = conn.execute(
        text(
            """
            SELECT DISTINCT s.relname
            FROM pg_class s
            JOIN pg_depend d ON d.objid = s.oid AND d.deptype = 'a'
            JOIN pg_class t ON t.oid = d.refobjid
            WHERE s.relkind = 'S'
              AND t.relname = ANY(:tbls)
              AND t.relnamespace = current_schema()::regnamespace
            """
        ),
        {"tbls": sorted(wipe)},
    ).scalars().all()
    return sorted(rows)


# ============================================================
# SALDO AWAL INPUT — piutang / hutang / kas & bank (update #42)
# ============================================================

def _saldo_awal_coa_ids(conn) -> set[str]:
    """Id akun perkiraan yang snapshot saldonya dinol-kan saat reset.

    Cakupan saldo awal yang pernah diinput user (apa pun pintunya):
      - akun kas & bank        : link kas_bank_akun.akun_perkiraan_id
      - sub-akun piutang       : link pelanggan.akun_piutang_id + akun
                                 bernama 'Piutang - ...' (termasuk yatim)
      - sub-akun hutang        : link supplier.akun_hutang_id + akun
                                 bernama 'Hutang - ...' (termasuk yatim)

    Harus dipanggil SEBELUM tabel master/transaksi dihapus supaya link
    pelanggan/supplier masih terbaca (--reset-master menghapus barisnya —
    akun subledger yang ikut terhapus otomatis tidak match UPDATE lagi,
    jadi aman).

    Tuple (tabel-kolom-link, prefiks-nama-akun) untuk piutang/hutang sama
    dengan SUBLEDGER_FAMILIES di atas.
    """
    from sqlalchemy import text
    ids: set[str] = set()

    def _add(rows) -> None:
        for r in rows:
            if r is not None:
                ids.add(str(r))

    # Akun kas & bank (master kas_bank_akun tidak pernah direset).
    try:
        _add(conn.execute(
            text('SELECT DISTINCT CAST(akun_perkiraan_id AS TEXT) FROM "kas_bank_akun" '
                 "WHERE akun_perkiraan_id IS NOT NULL")
        ).scalars())
    except Exception:
        pass

    # Sub-akun piutang/hutang: link master + pola nama (yatim ikut).
    for fam in ("piutang", "hutang"):
        info = SUBLEDGER_FAMILIES[fam]
        try:
            _add(conn.execute(
                text(f'SELECT DISTINCT CAST("{info["master_fk"]}" AS TEXT) '
                     f'FROM "{info["master_table"]}" WHERE "{info["master_fk"]}" IS NOT NULL')
            ).scalars())
        except Exception:
            pass
        try:
            _add(conn.execute(
                text('SELECT CAST(id AS TEXT) FROM "akun_perkiraan" WHERE LOWER(nama) LIKE :prefiks'),
                {"prefiks": info["prefix"] + "%"},
            ).scalars())
        except Exception:
            pass
    return ids


def _saldo_awal_plan(conn, coa_ids: set[str]) -> dict:
    """Info tampilan rencana saldo awal input (update #42).

    Return {"jurnal", "kas_rows", "coa_rows", "coa_ids"}:
      - jurnal   : jumlah jurnal SALDO_AWAL (semua varian: global, piutang
                   per pelanggan, hutang per supplier, per akun) yang ikut
                   terhapus via wipe tabel jurnal.
      - kas_rows : jumlah akun kas/bank yang saldonya masih != 0.
      - coa_rows : jumlah akun piutang/hutang/kas-bank (target) yang
                   snapshot saldonya masih != 0.
    """
    from sqlalchemy import bindparam, text

    def _scalar(query, params=None):
        try:
            return conn.execute(query, params or {}).scalar_one()
        except Exception:
            return None

    jurnal_n = int(_scalar(
        text("SELECT COUNT(*) FROM jurnal_umum WHERE ref_module = 'SALDO_AWAL'")) or 0)
    kas_rows = int(_scalar(
        text("SELECT COUNT(*) FROM kas_bank_akun WHERE saldo <> 0")) or 0)
    coa_rows = 0
    if coa_ids:
        stmt = (
            text('SELECT COUNT(*) FROM "akun_perkiraan" '
                 "WHERE CAST(id AS TEXT) IN :ids AND saldo <> 0")
            .bindparams(bindparam("ids", expanding=True))
        )
        coa_rows = int(_scalar(stmt, {"ids": sorted(coa_ids)}) or 0)
    return {"jurnal": jurnal_n, "kas_rows": kas_rows, "coa_rows": coa_rows, "coa_ids": coa_ids}


# ============================================================
# AKUN SUBLEDGER OTOMATIS — kandidat & proteksi (update #14)
# ============================================================

def _subledger_families(args: argparse.Namespace, master_tables: frozenset[str]) -> list[str]:
    """Keluarga subledger ('hutang'/'piutang') yang kandidatnya dibersihkan.

    Aturan aktivasi:
      - default : reset master supplier -> bersih 'hutang'; pelanggan ->
                  bersih 'piutang' (linked + yatim).
      - --clean-akun-yatim : tambah kedua keluarga (yatim saja yang
                  terhapus; linked ke data hidup tetap terlindungi oleh
                  pemeriksaan referensi).
      - --keep-akun-subledger : tidak ada yang dibersihkan.
    """
    if args.keep_akun_subledger:
        return []
    fams: list[str] = []
    if "supplier" in master_tables:
        fams.append("hutang")
    if "pelanggan" in master_tables:
        fams.append("piutang")
    if args.clean_akun_yatim:
        for f in ("hutang", "piutang"):
            if f not in fams:
                fams.append(f)
    return fams


def _subledger_root_ids(conn) -> set[str]:
    """Id akun root Piutang/Hutang Usaha dari setting_akun (jangan dihapus)."""
    from sqlalchemy import text
    roots: set[str] = set()
    try:
        rows = conn.execute(
            text(
                'SELECT CAST(akun_perkiraan_id AS TEXT) FROM "setting_akun" '
                'WHERE "key" IN (:k1, :k2)'
            ),
            {"k1": SUBLEDGER_FAMILIES["hutang"]["setting_key"],
             "k2": SUBLEDGER_FAMILIES["piutang"]["setting_key"]},
        ).scalars()
        roots = {str(r) for r in rows if r}
    except Exception:
        # setting_akun tak terbaca -> proteksi root dinonaktifkan; pola nama
        # 'Hutang - ' sudah tidak match akun root ('Hutang Usaha') jadi aman.
        roots = set()
    return roots


def _akun_protected_refs(conn, metadata, keep: frozenset[str]) -> dict[str, set[str]]:
    """Peta id akun_perkiraan -> label proteksi dari tabel KEEP (post-reset).

    Sumber proteksi = semua kolom FK di tabel keep yang menunjuk
    akun_perkiraan (dihitung dinamis dari metadata, jadi tabel master baru
    ikut terlindungi otomatis):
      - supplier.akun_hutang_id / pelanggan.akun_piutang_id -> 'masih
        dipakai supplier/pelanggan' (saat tabelnya TIDAK ikut direset)
      - akun_perkiraan.induk_id -> 'punya sub-akun'
      - setting_akun / kas_bank_akun / barang / kategori_aset / dsb. ->
        'dipakai <tabel>.<kolom>'
    """
    from sqlalchemy import text
    refs: dict[str, set[str]] = {}
    for tname in sorted(keep):
        tbl = metadata.tables.get(tname)
        if tbl is None:
            continue
        for fk in tbl.foreign_keys:
            if fk.column.table.name != "akun_perkiraan":
                continue
            col = fk.parent.name
            if tname == "akun_perkiraan" and col == "induk_id":
                label = "punya sub-akun"
            elif col in ("akun_hutang_id", "akun_piutang_id"):
                label = f"masih di-link {tname}"
            else:
                label = f"dipakai {tname}.{col}"
            try:
                rows = conn.execute(
                    text(f'SELECT DISTINCT CAST("{col}" AS TEXT) FROM "{tname}" WHERE "{col}" IS NOT NULL')
                ).scalars()
                for rid in rows:
                    refs.setdefault(str(rid), set()).add(label)
            except Exception:
                continue
    return refs


def _subledger_linked_ids(conn, families: list[str]) -> set[str]:
    """Id akun yang saat ini di-link master pelanggan/supplier (info tampilan).

    Dipakai hanya untuk membedakan '(ter-link)' vs '(yatim)' pada rencana —
    penentuan hapus tetap lewat proteksi referensi.
    """
    from sqlalchemy import text
    linked: set[str] = set()
    for fam in families:
        info = SUBLEDGER_FAMILIES[fam]
        try:
            rows = conn.execute(
                text(
                    f'SELECT DISTINCT CAST("{info["master_fk"]}" AS TEXT) '
                    f'FROM "{info["master_table"]}" WHERE "{info["master_fk"]}" IS NOT NULL'
                )
            ).scalars()
            linked |= {str(r) for r in rows if r}
        except Exception:
            continue
    return linked


def _subledger_plan(
    conn, metadata, keep: frozenset[str], families: list[str],
    check_journal: bool = False,
) -> dict:
    """Hitung akun subledger otomatis yang boleh dihapus + yang dilindungi.

    Dipanggil dua kali: saat penyusunan rencana (sebelum transaksi) dan di
    dalam transaksi SETELAH tabel transaksi/master dihapus (nilai
    otoritatif). Kandidat = akun_perkiraan bernama 'Hutang - ...' /
    'Piutang - ...' sesuai keluarga aktif. Proteksi:
      - akun root Piutang/Hutang Usaha (setting_akun)
      - direferensikan kolom FK tabel KEEP mana pun (masih dipakai supplier/
        pelanggan hidup, setting akun, kas/bank, barang, dsb.)
      - punya sub-akun (induk_id menunjuk dia)
      - (opsional, pasca-wipe) masih ada jurnal_detail yang memakainya
    Return: {"delete": [...], "keep": [...], "families": [...]}
    """
    from sqlalchemy import text

    delete_rows: list[dict] = []
    keep_rows: list[dict] = []

    if not families:
        return {"delete": delete_rows, "keep": keep_rows, "families": families}

    protected = _akun_protected_refs(conn, metadata, keep)
    roots = _subledger_root_ids(conn)
    linked = _subledger_linked_ids(conn, families)

    journal_refs: set[str] = set()
    if check_journal:
        try:
            rows = conn.execute(
                text('SELECT DISTINCT CAST(akun_perkiraan_id AS TEXT) FROM "jurnal_detail" '
                     "WHERE akun_perkiraan_id IS NOT NULL")
            ).scalars()
            journal_refs = {str(r) for r in rows if r}
        except Exception:
            journal_refs = set()

    # Kandidat per keluarga (prefiks nama, lower-case)
    seen: set[str] = set()
    for fam in families:
        info = SUBLEDGER_FAMILIES[fam]
        rows = conn.execute(
            text(
                'SELECT CAST(id AS TEXT) AS id, kode, nama FROM "akun_perkiraan" '
                "WHERE LOWER(nama) LIKE :prefiks"
            ),
            {"prefiks": info["prefix"] + "%"},
        ).mappings()
        for r in rows:
            akun_id = str(r["id"])
            if akun_id in seen:
                continue  # akun bisa match dua keluarga (tidak mungkin, tapi hemat)
            seen.add(akun_id)
            kode = str(r["kode"] or "")
            nama = str(r["nama"] or "")
            reasons: set[str] = set()
            if akun_id in roots:
                reasons.add("akun induk Piutang/Hutang Usaha")
            if akun_id in protected:
                reasons |= protected[akun_id]
            if akun_id in journal_refs:
                reasons.add("dipakai jurnal (tersisa)")
            if reasons:
                keep_rows.append({"id": akun_id, "kode": kode, "nama": nama,
                                  "alasan": " & ".join(sorted(reasons))})
            else:
                delete_rows.append({
                    "id": akun_id, "kode": kode, "nama": nama,
                    "ter_link": akun_id in linked,
                    "keluarga": info["label"],
                })

    delete_rows.sort(key=lambda r: (r["kode"], r["nama"]))
    keep_rows.sort(key=lambda r: (r["kode"], r["nama"]))
    return {"delete": delete_rows, "keep": keep_rows, "families": families}


def _delete_subledger(conn, plan: dict) -> int:
    """Hapus akun subledger sesuai rencana (dipanggil DI DALAM transaksi).

    Hanya boleh dipanggil SETELAH seluruh tabel WIPE dikosongkan (tidak
    boleh ada jurnal_detail / master terhapus yang masih menunjuk akun).
    Return jumlah baris terhapus; mismatch jumlah -> SafetyAbort.
    """
    from sqlalchemy import bindparam, text
    ids = [r["id"] for r in plan["delete"]]
    if not ids:
        return 0
    stmt = (
        text('DELETE FROM "akun_perkiraan" WHERE CAST(id AS TEXT) IN :ids')
        .bindparams(bindparam("ids", expanding=True))
    )
    res = conn.execute(stmt, {"ids": ids})
    deleted = int(res.rowcount or 0)
    if deleted != len(ids):
        raise SafetyAbort(
            f"Akun subledger terhapus {deleted}, seharusnya {len(ids)} — "
            "ada id kandidat yang hilang di tengah transaksi."
        )
    return deleted


def _print_subledger_plan(subledger: dict | None) -> None:
    """Bagian rencana: daftar akun subledger yang dihapus / dipertahankan."""
    if not subledger:
        return
    delete_rows = subledger.get("delete", [])
    keep_rows = subledger.get("keep", [])
    fams = subledger.get("families", [])
    if not fams:
        return

    labels = "/".join(SUBLEDGER_FAMILIES[f]["label"] for f in fams)
    print(f"\n  AKUN SUBLEDGER OTOMATIS ('{labels} - ...') — update #14:")
    if not delete_rows and not keep_rows:
        print("    (tidak ada akun subledger otomatis di COA)")
        return
    if delete_rows:
        n_link = len([r for r in delete_rows if r["ter_link"]])
        n_yatim = len(delete_rows) - n_link
        tag = []
        if n_link:
            tag.append(f"{n_link} ter-link data yang dihapus")
        if n_yatim:
            tag.append(f"{n_yatim} yatim")
        print(f"    Akan dihapus  : {len(delete_rows)} akun ({', '.join(tag)})")
        for r in delete_rows[:SUBLEDGER_SHOW_LIMIT]:
            print(f"      {r['kode']:<10} {r['nama']}")
        if len(delete_rows) > SUBLEDGER_SHOW_LIMIT:
            print(f"      ... dan {len(delete_rows) - SUBLEDGER_SHOW_LIMIT} akun lainnya")
    else:
        print("    Akan dihapus  : (tidak ada — semua kandidat terlindungi)")
    if keep_rows:
        print(f"    Dipertahankan : {len(keep_rows)} akun")
        for r in keep_rows[:SUBLEDGER_SHOW_LIMIT]:
            print(f"      {r['kode']:<10} {r['nama']}  —  {r['alasan']}")
        if len(keep_rows) > SUBLEDGER_SHOW_LIMIT:
            print(f"      ... dan {len(keep_rows) - SUBLEDGER_SHOW_LIMIT} akun lainnya")
    print("    (opsi --keep-akun-subledger mempertahankan semuanya)")


def _print_header(title: str) -> None:
    print()
    print("=" * 64)
    print(f"  {title}")
    print("=" * 64)


def _print_plan(
    args: argparse.Namespace,
    masked_url: str,
    wipe: frozenset[str],
    keep: frozenset[str],
    wipe_counts: dict[str, int],
    keep_counts: dict[str, int],
    null_fks: list[tuple[str, str]],
    sequences: list[str],
    delete_order: list[str],
    master_tables: frozenset[str] = frozenset(),
    master_auto: list[str] | None = None,
    subledger: dict | None = None,
    saldo_awal: dict | None = None,
) -> None:
    master_auto = master_auto or []
    _print_header(
        "ASAHI BOOKS ERP — RESET DATA TRANSAKSI"
        + (" + MASTER DATA" if master_tables else "")
    )
    print(f"  Database : {masked_url}")
    print(f"  Mode     : {'KEEP-STOK (persediaan dipertahankan)' if args.keep_stok else 'RESET PENUH (stok juga direset)'}")
    print(f"  Wipe     : {len(wipe)} tabel transaksi"
          + (f" + {len(master_tables)} tabel master (--reset-master)" if master_tables else ""))
    print(f"  Keep     : {len(keep)} tabel master/pengaturan")

    print("\n  YANG AKAN DIHAPUS (data transaksi):")
    for group_name, tables in WIPE_GROUPS:
        tables = [t for t in tables if t in wipe]
        if not tables:
            continue
        shown = [f"{t} ({wipe_counts[t]})" for t in tables if wipe_counts.get(t, 0) > 0]
        empty_n = len([t for t in tables if wipe_counts.get(t, 0) == 0])
        line = f"    {group_name:<34}"
        if shown:
            print(f"{line}{', '.join(shown)}")
        else:
            print(f"{line}(semua sudah kosong)")
        if empty_n and not shown:
            pass
    total_rows = sum(wipe_counts[t] for t in wipe if t not in master_tables)
    nonempty = len([t for t, c in wipe_counts.items() if c > 0 and t not in master_tables])
    print(f"\n    TOTAL transaksi: {total_rows} baris di {nonempty} tabel berisi data "
          f"({len(wipe) - len(master_tables) - nonempty} tabel sudah kosong)")

    if master_tables:
        master_rows = sum(wipe_counts[t] for t in master_tables)
        print("\n  MASTER DATA YANG IKUT DIHAPUS (--reset-master):")
        for label, t in MASTER_RESET_LABELS:
            if t in master_tables:
                tag = "  [otomatis — bergantung pada master yang dihapus]" if t in master_auto else ""
                print(f"    {label:<34}{t} ({wipe_counts[t]}){tag}")
        print(f"    TOTAL master: {master_rows} baris di {len(master_tables)} tabel "
              "(hard delete, termasuk status NONAKTIF)")

    print("\n  YANG DIPERTAHANKAN (tidak disentuh):")
    for group_name, tables in KEEP_GROUPS:
        tables = [t for t in tables if t in keep]
        if not tables:
            continue
        shown = ", ".join(f"{t} ({keep_counts[t]})" for t in tables)
        print(f"    {group_name:<34}{shown}")
    if args.keep_stok:
        stok_kept = [t for t in STOK_TABLES if t in keep]
        shown = ", ".join(f"{t} ({keep_counts[t]})" for t in stok_kept)
        print(f"    {'Persediaan (--keep-stok)':<34}{shown}")

    print("\n  TINDAKAN TAMBAHAN:")
    if null_fks:
        for t, c in null_fks:
            print(f"    - {t}.{c} di-NULL-kan (data stok yang dipertahankan tidak menggantung)")
    else:
        print("    - (tidak ada FK yang perlu di-NULL-kan)")
    if not args.keep_stok:
        print("    - barang.stok dinol-kan (snapshot stok hasil test)")
    else:
        print("    - barang.stok DIPERTAHANKAN (--keep-stok)")
    if sequences:
        print(f"    - {len(sequences)} sequence ID transaksi restart dari 1")

    # Saldo awal input — piutang / hutang / kas & bank (update #42)
    sa = saldo_awal or {"jurnal": 0, "kas_rows": 0, "coa_rows": 0}
    if args.keep_saldo_awal:
        print(f"    - jurnal saldo awal ikut terhapus ({sa['jurnal']} jurnal — tabel jurnal memang dikosongkan)")
        if args.reset_kas_saldo:
            print("    - kas_bank_akun.saldo dinol-kan (--reset-kas-saldo; snapshot COA dipertahankan)")
        else:
            print("    - snapshot saldo awal DIPERTAHANKAN (--keep-saldo-awal)")
    else:
        print(f"    - SALDO AWAL INPUT ikut dihapus (update #42): {sa['jurnal']} jurnal SALDO_AWAL")
        print("      (piutang per Pelanggan, hutang per Supplier, Kas & Bank per akun, set global)")
        print(f"      kas_bank_akun.saldo dinol-kan ({sa['kas_rows']} akun masih berisi saldo)")
        print(f"      akun_perkiraan.saldo+tanggal dinol-kan ({sa['coa_rows']} akun piutang/hutang/kas-bank berisi saldo)")
    if args.reset_saldo_awal:
        print("    - SEMUA akun_perkiraan.saldo + tanggal dinol-kan (--reset-saldo-awal; termasuk akun lain)")

    # Akun subledger otomatis (update #14)
    if subledger and subledger.get("families"):
        n_del = len(subledger.get("delete", []))
        print(f"    - {n_del} akun subledger otomatis 'Piutang - '/'Hutang - ' ikut dihapus"
              + (" (--keep-akun-subledger untuk mempertahankan)" if n_del else ""))

    if delete_order:
        print(f"\n  Urutan hapus (child dulu): {' > '.join(delete_order[:8])}"
              + (" > ..." if len(delete_order) > 8 else ""))

    if subledger:
        _print_subledger_plan(subledger)

    if master_tables:
        print()
        print("  " + "!" * 60)
        print("  !!! PERHATIAN: --reset-master AKTIF")
        print("  !!! Master data di atas ikut DIHAPUS (hard delete, tidak")
        print("  !!! bisa di-undo) bersama seluruh data transaksi!")
        if not args.keep_akun_subledger:
            print("  !!! Akun subledger otomatis 'Piutang - '/'Hutang - ' ikut")
            print("  !!! dibersihkan (lihat daftar di atas; --keep-akun-subledger")
            print("  !!! untuk mempertahankan).")
        print("  !!! Pelanggan/Supplier otomatis dibackup ke JSON dulu")
        print("  !!! (kecuali --no-backup) — lihat rincian backup di bawah")
        print("  !!! rencana ini.")
        print("  " + "!" * 60)


def _confirm(args: argparse.Namespace, master_reset: bool = False, permanent: bool = False) -> bool:
    if args.yes:
        return True
    if permanent:
        kata = "RESET MASTER PERMANEN"
    elif master_reset:
        kata = "RESET MASTER"
    else:
        kata = "RESET"
    try:
        jawab = input(f"\n  Ketik {kata} (huruf besar) untuk melanjutkan, Enter/Ctrl+C untuk batal: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return jawab.strip() == kata


def main() -> int:
    args = parse_args()

    # ---------- Validasi kombinasi flag (update #14) ----------
    if args.keep_akun_subledger and args.clean_akun_yatim:
        print("[ERROR] --keep-akun-subledger dan --clean-akun-yatim bertentangan:")
        print("        yang pertama mempertahankan akun subledger, yang kedua")
        print("        membersihkannya. Pilih salah satu.")
        return 2

    # ---------- Validasi kombinasi flag (update #42) ----------
    if args.keep_saldo_awal and args.reset_saldo_awal:
        print("[ERROR] --keep-saldo-awal dan --reset-saldo-awal bertentangan:")
        print("        yang pertama mempertahankan snapshot saldo awal, yang kedua")
        print("        menol-kan SEMUA snapshot COA. Pilih salah satu.")
        return 2

    # Update #42 — saldo awal input (piutang/hutang/kas-bank) ikut dibersihkan
    # secara default; --keep-saldo-awal mengembalikan perilaku lama.
    zero_saldo_awal = not args.keep_saldo_awal

    # Override env SEBELUM import app.* (config di-cache dengan lru_cache)
    if args.db:
        os.environ["DATABASE_URL"] = args.db

    # Import ditunda supaya override --db efektif.
    # pkgutil dipakai (bukan cuma `import app.models`) karena ada model yang
    # TIDAK diimport di app/models/__init__.py (mis. rekonsiliasi_bank) —
    # walk_packages memastikan SEMUA tabel terdaftar di metadata.
    import importlib
    import pkgutil

    from sqlalchemy import bindparam, create_engine, text
    from app.config import get_settings
    from app.database import BaseModel
    import app.models as models_pkg  # noqa: F401

    for mod in pkgutil.walk_packages(models_pkg.__path__, prefix="app.models."):
        importlib.import_module(mod.name)

    metadata = BaseModel.metadata
    metadata_tables = set(metadata.tables.keys())

    # ---------- Validasi klasifikasi (fail-safe) ----------
    known = KEEP_TABLES | WIPE_TABLES
    unknown = metadata_tables - known
    if unknown:
        print("[ERROR] Tabel di schema belum terklasifikasi (tambahkan ke KEEP_TABLES / WIPE_TABLES):")
        for t in sorted(unknown):
            print(f"        - {t}")
        return 2
    missing = known - metadata_tables
    if missing:
        print("[ERROR] Tabel di klasifikasi tidak ada di schema (migrasi belum jalan?):")
        for t in sorted(missing):
            print(f"        - {t}")
        return 2

    keep = frozenset(KEEP_TABLES)
    wipe = frozenset(WIPE_TABLES)
    if args.keep_stok:
        keep = keep | STOK_TABLES
        wipe = wipe - STOK_TABLES

    # ---------- --reset-master : pindahkan master terpilih KEEP -> WIPE ----------
    master_tables: frozenset[str] = frozenset()
    master_auto: list[str] = []
    if args.reset_master is not None:
        master_tables, master_auto = _parse_master_reset(args.reset_master)
        # Guard konflik --keep-stok: data persediaan menunjuk gudang & barang
        # dengan FK NOT NULL (pemindahan_barang.ke_gudang_id, penyesuaian_stok
        # .barang_id, stock_balance.barang_id, dll.) sehingga tidak boleh
        # dipertahankan bila gudang/barang dihapus.
        if args.keep_stok and (master_tables & {"gudang", "barang"}):
            penyebab = (
                "gudang" if "gudang" in master_tables
                else "barang (diperlukan reset kategori/satuan)"
            )
            print(
                "[ERROR] --keep-stok tidak bisa digabung dengan reset "
                f"{penyebab}: data persediaan yang dipertahankan menunjuk "
                "gudang/barang dengan FK NOT NULL sehingga akan menggantung.\n"
                "        Hilangkan --keep-stok, atau batasi --reset-master ke "
                "pelanggan,supplier,karyawan."
            )
            return 2
        tidak_ada = master_tables - set(metadata_tables)
        if tidak_ada:
            print(f"[ERROR] Tabel master tidak ada di schema: {', '.join(sorted(tidak_ada))}")
            return 2
        keep = keep - master_tables
        wipe = wipe | master_tables

        # Konfigurasi yang bergantung pada master yang direset ikut dihapus
        # (hanya yang tercantum di AUTO_WIPE_WITH_MASTER & benar-benar punya
        # FK ke master terpilih). Contoh: approval_approver -> karyawan.
        dependen = frozenset(
            t for t in AUTO_WIPE_WITH_MASTER
            if t in keep and any(
                fk.column.table.name in master_tables
                for fk in metadata.tables[t].foreign_keys
            )
        )
        if dependen:
            master_tables = master_tables | dependen
            master_auto = master_auto + sorted(dependen)
            keep = keep - dependen
            wipe = wipe | dependen

    # ---------- Akun subledger otomatis (update #14) ----------
    families = _subledger_families(args, master_tables)

    # ---------- Backup otomatis pelanggan/supplier (update #13) ----------
    # Master berharga yang dibackup ke JSON sebelum dihapus; hapus permanen
    # tanpa backup harus eksplisit lewat --no-backup.
    backup_targets = master_tables & BACKUP_TABLES
    do_backup = bool(backup_targets) and not args.no_backup
    backup_dir = (
        Path(args.backup_dir).expanduser()
        if args.backup_dir
        else Path(__file__).resolve().parent.parent / "backups"
    )
    backup_path: Path | None = None

    if args.list:
        _print_header("KLASIFIKASI TABEL")
        print(f"  KEEP ({len(keep)}):")
        for g, tables in KEEP_GROUPS:
            tables = [t for t in tables if t in keep]
            if tables:
                print(f"    {g:<34}{', '.join(tables)}")
        if args.keep_stok:
            print(f"    {'Persediaan (--keep-stok)':<34}{', '.join(sorted(STOK_TABLES))}")
        print(f"\n  WIPE ({len(wipe)}):")
        for g, tables in WIPE_GROUPS:
            tables = [t for t in tables if t in wipe]
            if tables:
                print(f"    {g:<34}{', '.join(tables)}")
        print("\n  MASTER RESET (--reset-master, dipindah KEEP -> WIPE):")
        print(f"    {'Tanpa nilai / all':<34}{', '.join(MASTER_RESET_ALL)}")
        print(f"    {'Subset (dipisah koma)':<34}--reset-master=pelanggan,supplier")
        print("    Keterangan: reset kategori/satuan/barang otomatis ikut")
        print("    menghapus barang + barang_satuan (FK NOT NULL); tidak")
        print("    kompatibel dengan --keep-stok bila gudang/barang ikut.")
        print("\n  BACKUP OTOMATIS (update #13):")
        print(f"    {'Tabel yang dibackup':<34}{', '.join(sorted(BACKUP_TABLES))}")
        print("    Aktif saat --reset-master menyentuh pelanggan/supplier;")
        print("    pulihkan dengan scripts/restore_master.py <file-backup>.")
        print("    --no-backup = hapus permanen tanpa backup (kata konfirmasi")
        print("    berubah jadi 'RESET MASTER PERMANEN').")
        print("\n  AKUN SUBLEDGER OTOMATIS (update #14):")
        print("    Saat --reset-master menyentuh pelanggan/supplier, akun COA")
        print("    'Piutang - ...' / 'Hutang - ...' (auto-created) milik data")
        print("    yang dihapus ikut dihapus bila tidak dipakai pihak lain;")
        print("    akun root/induk, akun yang masih di-link data hidup, akun")
        print("    yang dipakai tabel lain, dan akun yang punya sub-akun")
        print("    dipertahankan. Baris akun yang dihapus ikut masuk backup.")
        print(f"    {'--keep-akun-subledger':<34}pertahankan semua (perilaku lama)")
        print(f"    {'--clean-akun-yatim':<34}bersihkan akun yatim tanpa reset master")
        print("\n  SALDO AWAL INPUT (update #42):")
        print("    Reset kini juga menghapus saldo awal yang diinput — piutang")
        print("    per Pelanggan, hutang per Supplier, Kas & Bank per akun, dan")
        print("    set global: jurnal SALDO_AWAL selalu ikut terhapus (tabel")
        print("    jurnal dikosongkan) + snapshot dinol-kan (kas_bank_akun.saldo")
        print("    dan akun_perkiraan.saldo akun piutang/hutang/kas-bank).")
        print(f"    {'--keep-saldo-awal':<34}pertahankan snapshot (perilaku lama)")
        print(f"    {'--reset-saldo-awal':<34}nol-kan SEMUA snapshot COA + tanggal")
        return 0

    # ---------- Siapkan engine ----------
    settings = get_settings()
    engine = create_engine(settings.DATABASE_URL)
    masked_url = engine.url.render_as_string(hide_password=True)

    # ---------- Tabel ada di model tapi belum/tidak ada di database ----------
    # (mis. migrasi belum dijalankan atau tabel sudah di-drop). Tabel yang
    # tidak ada di DB tidak punya data untuk dihapus, jadi dilewati dengan
    # peringatan — bukan membuat seluruh script gagal.
    try:
        from sqlalchemy import inspect as sa_inspect
        db_tables = set(sa_inspect(engine).get_table_names())
    except Exception as exc:
        print(f"[ERROR] Tidak bisa connect ke database: {exc}")
        print(f"        Target: {masked_url}")
        return 2
    absent = sorted((keep | wipe) - db_tables)
    if absent:
        print("[PERINGATAN] Tabel ada di model tapi TIDAK ada di database — dilewati:")
        for t in absent:
            print(f"             - {t}")
        print("             (jalankan migrasi bila tabel itu memang seharusnya ada)")
        keep = frozenset(keep - set(absent))
        wipe = frozenset(wipe - set(absent))
        master_tables = frozenset(master_tables - set(absent))

    delete_order = _delete_order(metadata, wipe)
    null_fks = _fk_keep_to_wipe(metadata, keep, wipe)

    # ---------- Fase 1: baca (tanpa mengubah apa pun) ----------
    try:
        with engine.connect() as conn:
            wipe_counts = {t: _count(conn, t) for t in wipe}
            keep_counts = {t: _count(conn, t) for t in keep}
            sequences = _sequences(conn, wipe)
            # Rencana akun subledger (tampilan + isi backup). Pemeriksaan
            # jurnal TIDAK dilakukan di sini — jurnal_detail pasti terhapus
            # di transaksi yang sama.
            subledger_plan = _subledger_plan(conn, metadata, keep, families)
            # Rencana saldo awal input (update #42): piutang / hutang / kas &
            # bank — jumlah jurnal SALDO_AWAL yang ikut terhapus + snapshot
            # yang akan dinol-kan. Id akun dikumpulkan SEKARANG karena link
            # pelanggan/supplier masih terbaca (sebelum --reset-master).
            saldo_awal_ids = _saldo_awal_coa_ids(conn)
            saldo_awal_plan = _saldo_awal_plan(conn, saldo_awal_ids)
    except Exception as exc:
        print(f"[ERROR] Tidak bisa connect ke database: {exc}")
        print(f"        Target: {masked_url}")
        return 2

    # Jumlah baris master sebelum dihapus (untuk ringkasan akhir)
    master_before = {t: wipe_counts.get(t, 0) for t in master_tables}

    _print_plan(args, masked_url, wipe, keep, wipe_counts, keep_counts, null_fks, sequences, delete_order,
                master_tables=master_tables, master_auto=master_auto,
                subledger=subledger_plan if families else None,
                saldo_awal=saldo_awal_plan)

    if backup_targets and do_backup:
        nama_file = f"master-backup-{'-'.join(sorted(backup_targets))}-<waktu>.json"
        print(f"\n  BACKUP OTOMATIS sebelum hapus: {', '.join(sorted(backup_targets))}")
        if subledger_plan["delete"]:
            print(f"  Termasuk: {len(subledger_plan['delete'])} akun subledger yang ikut dihapus")
        print(f"  File  : {backup_dir / nama_file}")
        print("  Pulihkan kapan saja dengan: python3 scripts/restore_master.py <file-backup>")
    elif backup_targets:
        print("\n  " + "!" * 60)
        print("  !!! --no-backup AKTIF: Pelanggan & Supplier akan dihapus")
        print("  !!! PERMANEN tanpa backup JSON — tidak bisa dipulihkan!")
        if subledger_plan["delete"]:
            print(f"  !!! Termasuk {len(subledger_plan['delete'])} akun subledger otomatis.")
        print("  " + "!" * 60)

    if args.dry_run:
        print("\n  [DRY-RUN] Tidak ada yang dihapus & backup belum ditulis.")
        print("  Jalankan tanpa --dry-run untuk eksekusi sungguhan.")
        return 0

    if not _confirm(
        args,
        master_reset=bool(master_tables),
        permanent=bool(backup_targets) and args.no_backup,
    ):
        print("  Dibatalkan — database tidak diubah.")
        return 1

    # ---------- Backup master berharga SEBELUM transaksi hapus ----------
    if do_backup:
        backup_tables = sorted(backup_targets)
        coa_ids = [r["id"] for r in subledger_plan["delete"]] if families else []
        if coa_ids:
            # akun_perkiraan dulu di payload supaya restore_master bisa
            # memasang kembali link akun pelanggan/supplier (update #14)
            backup_tables = ["akun_perkiraan"] + backup_tables
        backup_path = _write_master_backup(
            engine, metadata, backup_tables, backup_dir, args.reset_master,
            coa_ids=coa_ids or None,
        )
        print(f"\n  [OK] Backup master ditulis: {backup_path}")
        print("       (pulihkan dengan: python3 scripts/restore_master.py <file-backup>)")

    # ---------- Fase 2: eksekusi dalam SATU transaksi ----------
    subledger_deleted = 0
    subledger_kept_n = len(subledger_plan["keep"]) if families else 0
    kas_saldo_n = 0
    coa_saldo_n = 0
    try:
        with engine.connect() as conn:
            with conn.begin():
                # Hitung ulang di dalam transaksi (nilai otoritatif)
                keep_before = {t: _count(conn, t) for t in keep}

                # 0. SALDO AWAL (update #42) — kumpulkan id akun target
                #    SEBELUM penghapusan: link pelanggan/supplier di tabel
                #    master hilang saat --reset-master menghapus barisnya.
                #    Akun subledger yang ikut terhapus otomatis tidak akan
                #    match UPDATE di langkah 4.5 (aman).
                tx_saldo_ids = _saldo_awal_coa_ids(conn) if zero_saldo_awal else set()

                # 1. NULL-kan FK dari tabel keep -> wipe (mode --keep-stok)
                for t, c in null_fks:
                    conn.execute(text(f'UPDATE "{t}" SET "{c}" = NULL'))

                # 2. DELETE berurutan child-dulu
                deleted_rows = 0
                touched_tables = 0
                for t in delete_order:
                    res = conn.execute(text(f'DELETE FROM "{t}"'))
                    if res.rowcount and res.rowcount > 0:
                        deleted_rows += res.rowcount
                        touched_tables += 1

                # 2.5 AKUN SUBLEDGER OTOMATIS (update #14) — setelah semua
                # tabel transaksi & master terpilih kosong, hitung ulang
                # kandidat (nilai otoritatif) lalu hapus.
                if families:
                    final_plan = _subledger_plan(
                        conn, metadata, keep, families, check_journal=True
                    )
                    if do_backup:
                        plan_ids = {r["id"] for r in subledger_plan["delete"]}
                        baru = [r for r in final_plan["delete"] if r["id"] not in plan_ids]
                        if baru:
                            raise SafetyAbort(
                                "Muncul akun subledger baru yang tidak ada di backup "
                                f"({len(baru)} akun, mis. {baru[0]['kode']}) — kemungkinan "
                                "ada aktivitas bersamaan. Jalankan ulang script."
                            )
                    subledger_deleted = _delete_subledger(conn, final_plan)
                    subledger_kept_n = len(final_plan["keep"])

                # 3. Restart sequence ID transaksi
                for seq in sequences:
                    conn.execute(text(f'ALTER SEQUENCE "{seq}" RESTART WITH 1'))

                # 4. Snapshot master hasil transaksi
                if not args.keep_stok:
                    conn.execute(text("UPDATE barang SET stok = 0"))

                # 4.5 SALDO AWAL INPUT (update #42) — piutang / hutang /
                #     kas & bank. Jurnal SALDO_AWAL-nya sudah terhapus di
                #     langkah 2 (tabel jurnal dikosongkan); bersihkan snapshot
                #     yang tertinggal supaya halaman Kas/Bank & Akun Perkiraan
                #     tidak menampilkan saldo awal lama tanpa jurnal pendukung.
                if zero_saldo_awal or args.reset_kas_saldo:
                    res = conn.execute(text("UPDATE kas_bank_akun SET saldo = 0 WHERE saldo <> 0"))
                    kas_saldo_n = int(res.rowcount or 0)
                if zero_saldo_awal and tx_saldo_ids:
                    stmt = (
                        text(
                            'UPDATE "akun_perkiraan" SET saldo = 0, tanggal = NULL '
                            "WHERE CAST(id AS TEXT) IN :ids AND (saldo <> 0 OR tanggal IS NOT NULL)"
                        )
                        .bindparams(bindparam("ids", expanding=True))
                    )
                    res = conn.execute(stmt, {"ids": sorted(tx_saldo_ids)})
                    coa_saldo_n = int(res.rowcount or 0)
                if args.reset_saldo_awal:
                    conn.execute(text("UPDATE akun_perkiraan SET saldo = 0, tanggal = NULL"))

                # 5. Verifikasi: tabel master TIDAK BOLEH berubah jumlah baris
                #    (kecuali akun_perkiraan yang memang berkurang sebanyak
                #    akun subledger yang dihapus — update #14).
                allowed_delta = {"akun_perkiraan": subledger_deleted}
                keep_after = {t: _count(conn, t) for t in keep}
                changed = {
                    t: (keep_before[t], keep_after[t])
                    for t in keep
                    if keep_after[t] != keep_before[t] - allowed_delta.get(t, 0)
                }
                if changed:
                    raise SafetyAbort(
                        "Tabel master berubah jumlah baris (seharusnya tidak disentuh): "
                        + ", ".join(f"{t}: {b} -> {a}" for t, (b, a) in changed.items())
                    )

                # 6. Verifikasi: semua tabel wipe benar-benar kosong
                leftover = {t: _count(conn, t) for t in wipe}
                leftover = {t: c for t, c in leftover.items() if c > 0}
                if leftover:
                    raise SafetyAbort(
                        "Masih ada baris tersisa di tabel transaksi: "
                        + ", ".join(f"{t}: {c}" for t, c in leftover.items())
                    )
    except SafetyAbort as exc:
        # conn.begin() context sudah me-ROLLBACK otomatis
        print(f"\n[ERROR] Verifikasi keamanan gagal — SEMUA perubahan di-ROLLBACK.")
        print(f"        {exc}")
        return 2
    except KeyboardInterrupt:
        print("\n[ERROR] Dibatalkan di tengah jalan — SEMUA perubahan di-ROLLBACK.")
        return 1
    except Exception as exc:
        print(f"\n[ERROR] Gagal & di-ROLLBACK: {exc}")
        return 2

    # ---------- Ringkasan hasil ----------
    _print_header("RESET SELESAI")
    print(f"  [OK] {deleted_rows} baris dihapus dari {touched_tables} tabel")
    if master_tables:
        shown = ", ".join(f"{t} ({master_before[t]} baris)" for t in sorted(master_tables))
        print(f"  [OK] Master data direset ({len(master_tables)} tabel): {shown}")
    if families:
        print(f"  [OK] {subledger_deleted} akun subledger otomatis ('Piutang - '/'Hutang - ') dihapus")
        if subledger_kept_n:
            print(f"       {subledger_kept_n} akun kandidat dipertahankan (dipakai pihak lain / punya sub-akun)")

    # Saldo awal input (update #42)
    if zero_saldo_awal:
        print(f"  [OK] Saldo awal input dihapus: {saldo_awal_plan['jurnal']} jurnal SALDO_AWAL + snapshot dinol-kan")
        print(f"       kas_bank_akun.saldo: {kas_saldo_n} akun; akun_perkiraan.saldo piutang/hutang/kas-bank: {coa_saldo_n} akun")
    elif args.keep_saldo_awal:
        print(f"  [OK] Snapshot saldo awal DIPERTAHANKAN (--keep-saldo-awal);"
              f" jurnal saldo awal terhapus: {saldo_awal_plan['jurnal']}")
    if args.reset_saldo_awal:
        print("  [OK] SEMUA akun_perkiraan.saldo + tanggal dinol-kan (--reset-saldo-awal)")
    if backup_path is not None:
        print(f"  [OK] Backup master pelanggan/supplier : {backup_path}")
        print("       Pulihkan kapan saja:")
        print(f"       python3 scripts/restore_master.py {backup_path}")
    print(f"  [OK] {len(keep)} tabel master/pengaturan terverifikasi tidak berubah"
          + (f" (akun_perkiraan -{subledger_deleted} akun subledger)" if subledger_deleted else ""))
    if sequences:
        print(f"  [OK] {len(sequences)} sequence ID transaksi restart dari 1")
    if null_fks:
        for t, c in null_fks:
            print(f"  [OK] {t}.{c} di-NULL-kan (data stok dipertahankan)")
    print()
    print("  Selanjutnya:")
    print("   - Login tetap pakai user & password yang sama (tidak berubah).")
    print("   - Nomor dokumen otomatis mulai dari -001 lagi.")
    print("   - Halaman Saldo Awal akan tampak 'belum di-set' — input ulang kapan saja.")
    print("     Saldo awal piutang per Pelanggan, hutang per Supplier, dan saldo")
    print("     awal Kas & Bank juga bersih (snapshot dinol-kan — update #42).")
    if master_tables:
        print("   - Master yang direset kini kosong — input ulang lewat menu Pengaturan")
        print("     (Kas/Bank Akun, Kategori Aset, Syarat Bayar, Biaya Tambahan tetap ada).")
        if subledger_deleted:
            print("   - Halaman Pelanggan/Supplier kini bersih dari baris akun subledger")
            print("     yatim; akun induk (mis. 211000 Hutang Usaha) tetap ada.")
        if backup_path is not None:
            print("   - Pelanggan/Supplier (+ akun subledger-nya) bisa dipulihkan dari backup:")
            print(f"     python3 scripts/restore_master.py {backup_path}")
    print("   - Kalau tampilan laporan masih memuat data lama, refresh / restart backend")
    print("     untuk membersihkan cache memori.")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())