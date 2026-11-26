#!/usr/bin/env python3
"""
restructure_coa_group.py — Restrukturisasi COA sesuai struktur workbook final
=============================================================================
VERSI 2 (tahap 1 dari rencana restrukturisasi — jalankan SEKALI saja)

STRUKTUR TARGET
---------------

  113000  Piutang Lain-lain (GROUP)                <- SCRIPT
  |-- 113001  Piutang Lain-lain (Detil)            <- SCRIPT (penampung histori lama)
  |-- 113002  PT HIKARI ABADI INDONESIA            <- via UI (ketik kode manual)
  |-- 113003  CV HADID JAYA                        <- via UI
  |-- 113004  PT EPIC INDO PERKASA                 <- via UI
  |-- 113005  Ichsan                               <- via UI
  `-- 113100  Piutang Karyawan (GROUP)             <- SCRIPT (node BARU)
      |-- 113101  ARIS M                           <- via UI / --seed-karyawan
      |-- 113102  ALFATH                           <- via UI / --seed-karyawan
      `-- ...   (35 akun karyawan)

  221000  Hutang Pembelian Aset (GROUP)            <- SCRIPT
  |-- 221001  Hutang Pembelian Aset (Detil)        <- SCRIPT (penampung)
  `-- 221002..221006  5 akun mesin                 <- via UI

  310000  Modal Disetor (GROUP)                    <- SCRIPT
  |-- 310001  Modal Disetor (Detil)                <- SCRIPT (penampung)
  `-- 310002..310004  3 pemegang saham             <- via UI

APA YANG DILAKUKAN SCRIPT (satu transaksi atomik)
--------------------------------------------------
A. Per akun target (default 113000, 221000, 310000) — ubah DETAIL -> GROUP:
   1. Buat akun DETAIL anak penampung (113001 / 221001 / 310001):
      - nama default "{nama induk} (Detil)" — override: --kode "113000=Nama"
      - mewarisi klasifikasi, saldo_normal, flag control-account, dan
        system_account_type (OTHER_AR / ASSET_PAYABLE / PAID_IN_CAPITAL)
        dari induk — jadi pencarian akun-by-role tetap menemukannya.
   2. Pindahkan SEMUA referensi FK (jurnal_detail, setting_akun, karyawan,
      kas_bank_akun, dll. — kolom ditemukan otomatis dari metadata schema)
      dari target -> anak penampung. Semua laporan (Neraca, Buku Besar,
      Laba Rugi) dihitung dari jurnal_detail, jadi histori ikut pindah
      dengan aman tanpa angka berubah.
   3. Pindahkan snapshot saldo: target.saldo -> anak; target jadi 0.
   4. Ubah target menjadi GROUP murni (non-postable, flag control dibersihkan).

B. Buat node GROUP BARU (default 113100 "Piutang Karyawan" di bawah 113000):
   - Node ini TIDAK punya histori, jadi bisa langsung dibuat sebagai GROUP —
     tidak perlu proses 2 tahap. Dibuat dalam transaksi yang sama, SETELAH
     induknya berubah menjadi GROUP, jadi hierarki selalu konsisten.
   - Anak-anaknya (113101 ARIS M, 113102 ALFATH, ...) dibuat via UI, ATAU
     otomatis dengan flag --seed-karyawan (lihat bawah).

C. (OPSIONAL, default OFF) --seed-karyawan:
   - Untuk semua baris tabel karyawan yang akun_piutang_id-nya masih
     menunjuk 113000: buat otomatis akun DETAIL per karyawan di bawah
     113100 (kode 113101, 113102, ... urut nama; nama akun = nama
     karyawan) lalu update karyawan.akun_piutang_id ke akun tsb.
   - Tanpa flag ini, referensi karyawan ikut pindah ke penampung 113001
     (aman), lalu Anda buat akun + link ulang via UI satu per satu.

KEAMANAN
--------
- DEFAULT = PREVIEW (dry-run) — tidak ada perubahan apa pun.
- SATU TRANSAKSI database: gagal di langkah mana pun = rollback penuh.
- Idempoten: akun yang sudah GROUP / node group yang sudah ada -> dilewati.
- Snapshot baris akun lama disimpan ke tabel audit restructure_coa_audit.

BACKUP DULU sebelum --apply:
  pg_dump -U asahi_dev -h localhost -Fc asahi_erp_dev > backup_sebelum_restrukturisasi.dump

CONTOH PENGGUNAAN
-----------------
  python3 scripts/restructure_coa_group.py                        # preview
  python3 scripts/restructure_coa_group.py --apply                # eksekusi + konfirmasi
  python3 scripts/restructure_coa_group.py --apply --yes          # tanpa prompt
  python3 scripts/restructure_coa_group.py --apply --seed-karyawan
  python3 scripts/restructure_coa_group.py --kode 113000          # target tertentu saja
  python3 scripts/restructure_coa_group.py --kode "113000=Piutang Lain-lain (Detil)"
  python3 scripts/restructure_coa_group.py --group "114100:Piutang Lainnya X:113000"
  python3 scripts/restructure_coa_group.py --tanpa-group          # tanpa buat 113100
"""
from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

# Tambahkan root project ke sys.path (pola sama dengan bootstrap_admin.py)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Rencana default — sesuai struktur workbook final (lihat docstring di atas).
DEFAULT_TARGETS = ("113000", "221000", "310000")
DEFAULT_GROUPS = ("113100:Piutang Karyawan:113000",)


# ============================================================
# Helper murni (tidak butuh database — mudah diverifikasi)
# ============================================================

def parse_group_entry(entry: str) -> tuple[str, str, str] | None:
    """Parse entri --group 'KODE:NAMA:INDUK'.

    Nama boleh mengandung karakter ':' (segmen tengah digabung kembali).
    Return (kode, nama, induk_kode), atau None bila format salah.
    """
    parts = [p.strip() for p in entry.split(":")]
    if len(parts) < 3 or not parts[0] or not parts[1] or not parts[-1]:
        return None
    kode = parts[0]
    induk = parts[-1]
    nama = ":".join(parts[1:-1])
    return kode, nama, induk


def next_numeric_kode(existing_codes: set[str], base_kode: str) -> str:
    """Kode anak berikutnya di bawah node GROUP base_kode: base+1, base+2, ...

    Untuk GROUP 113100 -> anak 113101, 113102, ... (persis penomoran
    workbook). Guard: skip kandidat yang sudah dipakai akun mana pun
    (kolom kode unique global di akun_perkiraan).
    """
    if not base_kode.isdigit():
        raise ValueError(
            f"Kode group '{base_kode}' bukan numerik — generator kode anak "
            "hanya mendukung kode flat numerik (mis. 113100)."
        )
    candidate = int(base_kode) + 1
    while str(candidate) in existing_codes:
        candidate += 1
    return str(candidate)


# ============================================================
# Penemuan otomatis kolom FK -> akun_perkiraan.id
# ============================================================

def discover_fk_columns(metadata) -> list[tuple[str, str]]:
    """Semua (nama_tabel, nama_kolom) yang punya FK ke akun_perkiraan.id.

    Kolom self-reference akun_perkiraan.induk_id DIKECUALIKAN — relasi
    hierarki induk/anak tidak diganggu script ini.
    """
    result: list[tuple[str, str]] = []
    for table in metadata.tables.values():
        for fk in table.foreign_keys:
            if fk.target_fullname == "akun_perkiraan.id":
                if table.name == "akun_perkiraan" and fk.parent.name == "induk_id":
                    continue
                result.append((table.name, fk.parent.name))
    return sorted(result)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="restructure_coa_group.py",
        description=(
            "Restrukturisasi COA sesuai workbook: ubah akun DETAIL menjadi GROUP "
            "(113000/221000/310000) dengan penampung histori, plus buat node GROUP "
            "baru 113100 'Piutang Karyawan' — satu transaksi atomik. "
            "Default PREVIEW — gunakan --apply untuk eksekusi."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Contoh:\n"
            "  python3 scripts/restructure_coa_group.py\n"
            "  python3 scripts/restructure_coa_group.py --apply\n"
            "  python3 scripts/restructure_coa_group.py --apply --seed-karyawan\n"
            "  python3 scripts/restructure_coa_group.py --kode 113000 221000\n"
            "  python3 scripts/restructure_coa_group.py --kode '113000=Piutang Lain-lain (Detil)'\n"
            "  python3 scripts/restructure_coa_group.py --group '114100:Uang Muka Karyawan:113000'\n"
        ),
    )
    parser.add_argument(
        "--kode", nargs="+", default=list(DEFAULT_TARGETS),
        metavar="KODE[=NAMA_ANAK]",
        help=(
            f"Akun target yang diubah DETAIL->GROUP (default: {' '.join(DEFAULT_TARGETS)}). "
            "Bisa disertai nama penampung khusus format KODE=NAMA, "
            "mis. '113000=Piutang Lain-lain (Detil)'."
        ),
    )
    parser.add_argument(
        "--group", action="append", default=None,
        metavar="KODE:NAMA:INDUK",
        help=(
            "Node GROUP baru yang dibuat script, format KODE:NAMA:INDUK. "
            f"Default: {' | '.join(DEFAULT_GROUPS)}. Bisa diulang untuk beberapa "
            "group. Gunakan --tanpa-group untuk melewati pembuatan group."
        ),
    )
    parser.add_argument(
        "--tanpa-group", action="store_true",
        help="Jangan buat node GROUP baru sama sekali (hanya restrukturisasi target).",
    )
    parser.add_argument(
        "--seed-karyawan", action="store_true",
        help=(
            "Buat otomatis akun piutang per-karyawan di bawah 113100 "
            "(113101, 113102, ... urut nama) untuk semua karyawan yang "
            "akun_piutang_id-nya menunjuk 113000, lalu update link-nya. "
            "Tanpa flag ini akun karyawan dibuat manual via UI."
        ),
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="BENAR-BENAR eksekusi. Tanpa flag ini script hanya preview.",
    )
    parser.add_argument(
        "--yes", action="store_true",
        help="Lewati prompt konfirmasi (untuk pemakaian terotorisasi/otomasi).",
    )
    args = parser.parse_args()

    # ---------- Import app (setelah sys.path siap & argparse selesai) ----------
    from sqlalchemy import create_engine, text
    from app.config import get_settings
    from app.database import BaseModel, SessionLocal
    from app.models.akun_perkiraan import AkunPerkiraan, TingkatAkun
    from app.models.master.karyawan import Karyawan
    from app.services.coa_linkage_service import _generate_next_detail_kode
    import app.models as models_pkg  # noqa: F401 — daftarkan semua tabel

    settings = get_settings()
    engine = create_engine(settings.DATABASE_URL)
    masked_url = engine.url.render_as_string(hide_password=True)

    print("=" * 72)
    print("RESTRUKTURISASI COA — sesuai struktur workbook (VERSI 2)")
    print("=" * 72)
    print(f"Database : {masked_url}")
    print(f"Mode     : {'APPLY (EKSEKUSI)' if args.apply else 'PREVIEW (dry-run — tidak ada perubahan)'}")
    print(f"Target   : {', '.join(e.partition('=')[0] for e in args.kode)}")
    group_entries = [] if args.tanpa_group else (args.group or list(DEFAULT_GROUPS))
    print(f"Group baru: {', '.join(group_entries) if group_entries else '(tidak ada)'}")
    if args.seed_karyawan:
        print("Seed     : akun piutang per-karyawan AKTIF (--seed-karyawan)")
    print()

    fk_columns = discover_fk_columns(BaseModel.metadata)

    db = SessionLocal()
    try:
        # ==============================================================
        # FASE 1 — PERENCANAAN (tidak ada tulisan ke database)
        # ==============================================================
        plans = []            # restrukturisasi target -> penampung
        target_by_kode: dict[str, dict] = {}

        for entry in args.kode:
            kode, _, nama_override = entry.partition("=")
            kode = kode.strip()
            nama_override = nama_override.strip() or None
            acc = db.query(AkunPerkiraan).filter(AkunPerkiraan.kode == kode).first()
            if acc is None:
                print(f"[ERROR] Akun '{kode}' tidak ditemukan di database — dilewati.")
                continue

            if acc.tingkat != TingkatAkun.DETAIL:
                print(f"[SKIP] {acc.kode} {acc.nama!r} sudah berlevel {acc.tingkat.value} "
                      f"(bukan DETAIL) — tidak perlu direstrukturisasi.")
                continue

            # PENTING: kode penampung dihitung SEBELUM node baru dibuat supaya
            # urutan sequence tidak tergeser (113000 -> 113001, dst.).
            child_kode = _generate_next_detail_kode(db, acc)
            child_nama = nama_override or f"{acc.nama} (Detil)"

            # Hitung referensi FK per tabel (tampilkan yang > 0 saja)
            refs: list[tuple[str, str, int]] = []
            total_rows = 0
            for table_name, col_name in fk_columns:
                cnt = db.execute(
                    text(f'SELECT COUNT(*) FROM "{table_name}" WHERE "{col_name}" = :aid'),
                    {"aid": acc.id},
                ).scalar() or 0
                if cnt:
                    refs.append((table_name, col_name, cnt))
                    total_rows += cnt

            plan = {
                "acc": acc,
                "child_kode": child_kode,
                "child_nama": child_nama,
                "refs": refs,
                "total_rows": total_rows,
                "group": None,       # diisi di bawah bila ada group menempel
                "karyawan_rows": [],  # diisi bila --seed-karyawan
            }
            plans.append(plan)
            target_by_kode[kode] = plan

        if not plans and not group_entries:
            print("\nTidak ada akun yang perlu direstrukturisasi. Selesai.")
            return 0

        # ---------- Node GROUP baru ----------
        group_plans = []
        for gentry in group_entries:
            parsed = parse_group_entry(gentry)
            if parsed is None:
                print(f"[ERROR] Format --group '{gentry}' salah — pakai KODE:NAMA:INDUK. Dilewati.")
                continue
            gkode, gnama, ginduk_kode = parsed

            if db.query(AkunPerkiraan.id).filter(AkunPerkiraan.kode == gkode).first():
                print(f"[SKIP] Akun {gkode} sudah ada di database — node group dilewati.")
                continue

            induk_acc = db.query(AkunPerkiraan).filter(AkunPerkiraan.kode == ginduk_kode).first()
            if induk_acc is None:
                print(f"[ERROR] Induk '{ginduk_kode}' untuk group {gkode} tidak ditemukan — dilewati.")
                continue

            attached = target_by_kode.get(ginduk_kode)
            if induk_acc.tingkat in (TingkatAkun.GROUP, TingkatAkun.HEADER) or attached:
                # Induk sudah GROUP/HEADER, atau menjadi GROUP pada run ini -> valid.
                group_plans.append({
                    "kode": gkode, "nama": gnama, "induk": induk_acc, "attached": attached,
                })
                if attached:
                    attached["group"] = group_plans[-1]
            else:
                print(
                    f"[SKIP] Induk {ginduk_kode} ({induk_acc.nama!r}) masih DETAIL dan tidak "
                    f"direstrukturisasi pada run ini — group {gkode} tidak dibuat. "
                    f"Tambahkan {ginduk_kode} ke --kode bila memang mau direstrukturisasi."
                )

        # ---------- Rencana akun per-karyawan (--seed-karyawan) ----------
        all_existing_kode = {
            row[0] for row in db.query(AkunPerkiraan.kode).all()
        }
        # Kode yang akan dipakai run ini juga harus dihitung (penampung & group).
        for p in plans:
            all_existing_kode.add(p["child_kode"])
        for gp in group_plans:
            all_existing_kode.add(gp["kode"])

        if args.seed_karyawan:
            for gp in group_plans:
                plan = gp["attached"]
                if plan is None:
                    continue  # group lepas (induk tidak direstrukturisasi) — tidak ada karyawan terkait
                if not gp["kode"].isdigit():
                    print(f"[SKIP] --seed-karyawan: kode group {gp['kode']} bukan numerik — "
                          "generator kode anak (base+1) tidak bisa dipakai. Akun karyawan dibuat manual via UI.")
                    continue
                rows = (
                    db.query(Karyawan)
                    .filter(Karyawan.akun_piutang_id == plan["acc"].id)
                    .order_by(Karyawan.nama)
                    .all()
                )
                for row in rows:
                    row_kode = next_numeric_kode(all_existing_kode, gp["kode"])
                    all_existing_kode.add(row_kode)
                    plan["karyawan_rows"].append({"row": row, "kode": row_kode})

        # ==============================================================
        # FASE 2 — CETAK RENCANA + STRUKTUR AKHIR
        # ==============================================================
        print("-" * 72)
        print("RENCANA PERUBAHAN")
        print("-" * 72)
        for p in plans:
            acc = p["acc"]
            print(f"\nAkun target : {acc.kode} — {acc.nama}  [{acc.header.value} / {acc.saldo_normal.value}]")
            print(f"  Level sekarang   : DETAIL (postable)")
            print(f"  Level setelahnya : GROUP (wadah, tidak postable)")
            print(f"  Penampung BARU   : {p['child_kode']} — {p['child_nama']}")
            print(f"  Saldo dipindah   : {acc.saldo} (target -> penampung; target jadi 0)")
            if p["refs"]:
                seed_notes_karyawan = args.seed_karyawan and p["group"] is not None
                print(f"  Referensi yang dipindahkan ke penampung ({p['total_rows']} baris):")
                for table_name, col_name, cnt in p["refs"]:
                    if seed_notes_karyawan and table_name == "karyawan":
                        print(f"    - karyawan.{col_name}: {cnt} baris -> "
                              f"{'dipindah ke akun per-karyawan baru' if p['karyawan_rows'] else 'penampung'}")
                    else:
                        print(f"    - {table_name}.{col_name}: {cnt} baris")
            else:
                print("  Referensi lain   : tidak ada (akun bersih).")
            existing_children = db.query(AkunPerkiraan).filter(
                AkunPerkiraan.induk_id == acc.id).count()
            print(f"  Sub-akun existing: {existing_children} (tidak disentuh)")

        for gp in group_plans:
            print(f"\nNode GROUP baru : {gp['kode']} — {gp['nama']}")
            print(f"  Induk            : {gp['induk'].kode} — {gp['induk'].nama}")
            print(f"  Postable         : TIDAK (wadah murni, klasifikasi mewarisi induk)")

        if args.seed_karyawan:
            total_seed = sum(len(p["karyawan_rows"]) for p in plans)
            print(f"\nSEED KARYAWAN: {total_seed} akun akan dibuat")
            for p in plans:
                if p["karyawan_rows"]:
                    print(f"  Di bawah {p['group']['kode']} {p['group']['nama']}:")
                    for kr in p["karyawan_rows"]:
                        print(f"    - {kr['kode']}  {kr['row'].nama}")

        # ---------- Struktur akhir (peta visual) ----------
        print("\n" + "-" * 72)
        print("STRUKTUR AKHIR SETELAH SCRIPT")
        print("-" * 72)
        for p in plans:
            acc = p["acc"]
            print(f"{acc.kode}  {acc.nama}  [GROUP]")
            print(f"|-- {p['child_kode']}  {p['child_nama']}  [DETAIL — penampung histori]")
            if p["group"]:
                gp = p["group"]
                print(f"|-- {gp['kode']}  {gp['nama']}  [GROUP — baru]")
                if p["karyawan_rows"]:
                    for kr in p["karyawan_rows"]:
                        print(f"    |-- {kr['kode']}  {kr['row'].nama}  [DETAIL]")
                else:
                    first_hint = f"{gp['kode']}+1" if not gp["kode"].isdigit() else next_numeric_kode(set(), gp["kode"])
                    print(f"    |-- {first_hint} dst.  "
                          f"[DETAIL — dibuat via UI, kode diketik manual]")
            if acc.kode == "113000":
                print(f"|-- 113002 dst.  [DETAIL — via UI, KETIK kode manual]")
            else:
                print(f"|-- (kode berikutnya)  [DETAIL — via UI, auto-kode OK]")

        if not args.apply:
            print("\n" + "=" * 72)
            print("MODE PREVIEW — tidak ada perubahan yang dilakukan.")
            print("Jalankan ulang dengan --apply (setelah backup database!) untuk eksekusi.")
            print("=" * 72)
            print("Backup dulu bila belum:")
            print(f"  pg_dump -U {engine.url.username} -h {engine.url.host} -p {engine.url.port or 5432} "
                  f"-Fc {engine.url.database} > backup_sebelum_restrukturisasi.dump")
            return 0

        # ---------- Konfirmasi ----------
        if not args.yes:
            print("\nPERINGATAN: perubahan struktural COA tidak bisa dibalik dari UI.")
            jawab = input(f"Backup sudah diambil & lanjut restrukturisasi {len(plans)} akun "
                          f"+ {len(group_plans)} group baru? (ketik YA): ")
            if jawab.strip().upper() != "YA":
                print("Dibatalkan. Tidak ada perubahan.")
                return 1

        # ==============================================================
        # FASE 3 — EKSEKUSI (SATU TRANSAKSI)
        # ==============================================================
        db.execute(text(
            'CREATE TABLE IF NOT EXISTS restructure_coa_audit ('
            '  id SERIAL PRIMARY KEY,'
            '  waktu TIMESTAMPTZ NOT NULL DEFAULT now(),'
            '  aksi VARCHAR(20) NOT NULL DEFAULT \'RESTRUKTURISASI\','
            '  akun_kode VARCHAR(20) NOT NULL,'
            '  child_kode VARCHAR(20) NOT NULL,'
            '  akun_lama JSONB NOT NULL'
            ')'
        ))

        def audit_insert(aksi: str, akun_kode: str, child_kode: str, payload: dict) -> None:
            db.execute(
                text(
                    "INSERT INTO restructure_coa_audit (aksi, akun_kode, child_kode, akun_lama) "
                    "VALUES (:a, :k, :c, CAST(:j AS JSONB))"
                ),
                {"a": aksi, "k": akun_kode, "c": child_kode, "j": json.dumps(payload, default=str)},
            )

        for p in plans:
            acc = p["acc"]
            child_kode, child_nama = p["child_kode"], p["child_nama"]

            # 1) Snapshot akun lama ke audit
            audit_insert("RESTRUKTURISASI", acc.kode, child_kode, {
                "id": str(acc.id), "kode": acc.kode, "nama": acc.nama,
                "tingkat": acc.tingkat.value, "header": acc.header.value,
                "saldo_normal": acc.saldo_normal.value,
                "induk_id": str(acc.induk_id) if acc.induk_id else None,
                "induk_kode": acc.induk_kode, "saldo": str(acc.saldo),
                "allow_system_posting": acc.allow_system_posting,
                "allow_manual_posting": acc.allow_manual_posting,
                "is_control_account": acc.is_control_account,
                "subledger_type": acc.subledger_type,
                "system_account_type": acc.system_account_type,
                "reconciliation_required": acc.reconciliation_required,
            })

            # 2) Buat penampung DETAIL (postable, mewarisi klasifikasi & flag)
            child = AkunPerkiraan(
                kode=child_kode,
                nama=child_nama,
                header=acc.header,
                tingkat=TingkatAkun.DETAIL,
                induk_id=acc.id,
                induk_kode=acc.kode,
                saldo_normal=acc.saldo_normal,
                saldo=acc.saldo or Decimal("0"),
                tanggal=acc.tanggal,
                status=acc.status or "AKTIF",
                is_subledger=False,
                account_class=acc.account_class,
                account_subclass=acc.account_subclass,
                financial_statement=acc.financial_statement,
                report_group=acc.report_group,
                system_account_type=acc.system_account_type,
                allow_system_posting=True,
                allow_manual_posting=True,
                is_control_account=acc.is_control_account or False,
                subledger_type=acc.subledger_type,
                reconciliation_required=acc.reconciliation_required or False,
                active=acc.active if acc.active is not None else True,
            )
            db.add(child)
            db.flush()
            print(f"\n[APPLY] {acc.kode}: penampung {child_kode} dibuat (id={child.id})")

            # 3) Buat node GROUP baru yang menempel pada target ini
            group_obj = None
            if p["group"]:
                gp = p["group"]
                group_obj = AkunPerkiraan(
                    kode=gp["kode"],
                    nama=gp["nama"],
                    header=acc.header,
                    tingkat=TingkatAkun.GROUP,
                    induk_id=acc.id,
                    induk_kode=acc.kode,
                    saldo_normal=acc.saldo_normal,
                    saldo=Decimal("0"),
                    tanggal=acc.tanggal,
                    status="AKTIF",
                    is_subledger=False,
                    account_class=acc.account_class,
                    account_subclass=acc.account_subclass,
                    financial_statement=acc.financial_statement,
                    report_group=acc.report_group,
                    system_account_type=None,
                    allow_system_posting=False,
                    allow_manual_posting=False,
                    is_control_account=False,
                    subledger_type=None,
                    reconciliation_required=False,
                    active=True,
                )
                db.add(group_obj)
                db.flush()
                audit_insert("CREATE_GROUP", gp["kode"], acc.kode, {
                    "nama": gp["nama"], "induk_kode": acc.kode,
                    "induk_id": str(acc.id),
                })
                print(f"[APPLY] {acc.kode}: node GROUP {gp['kode']} {gp['nama']!r} dibuat")

            # 4) Seed akun per-karyawan (opsional)
            if p["karyawan_rows"] and group_obj is not None:
                for kr in p["karyawan_rows"]:
                    krow = kr["row"]
                    emp = AkunPerkiraan(
                        kode=kr["kode"],
                        nama=krow.nama,
                        header=acc.header,
                        tingkat=TingkatAkun.DETAIL,
                        induk_id=group_obj.id,
                        induk_kode=group_obj.kode,
                        saldo_normal=acc.saldo_normal,
                        saldo=Decimal("0"),
                        tanggal=acc.tanggal,
                        status="AKTIF",
                        is_subledger=False,
                        account_class=acc.account_class,
                        account_subclass=acc.account_subclass,
                        financial_statement=acc.financial_statement,
                        report_group=acc.report_group,
                        system_account_type=None,
                        allow_system_posting=True,
                        allow_manual_posting=True,
                        is_control_account=False,
                        subledger_type=None,
                        reconciliation_required=False,
                        active=True,
                    )
                    db.add(emp)
                    db.flush()
                    db.execute(
                        text("UPDATE karyawan SET akun_piutang_id = :new_id, "
                             "updated_at = now() WHERE id = :kid"),
                        {"new_id": emp.id, "kid": krow.id},
                    )
                    print(f"[APPLY] {group_obj.kode}: akun karyawan {kr['kode']} "
                          f"{krow.nama!r} dibuat + link karyawan diupdate")
                audit_insert("SEED_KARYAWAN", group_obj.kode,
                             f"{p['karyawan_rows'][0]['kode']}-{p['karyawan_rows'][-1]['kode']}",
                             {"jumlah": len(p["karyawan_rows"]),
                              "dari_akun": acc.kode})

            # 5) Pindahkan sisa referensi FK -> penampung
            #    (baris karyawan yang di-seed sudah dipindah pada langkah 4;
            #     UPDATE di bawah otomatis menemukan 0 baris untuk kolom itu.)
            for table_name, col_name, _cnt in p["refs"]:
                result = db.execute(
                    text(f'UPDATE "{table_name}" SET "{col_name}" = :cid '
                         f'WHERE "{col_name}" = :aid'),
                    {"cid": child.id, "aid": acc.id},
                )
                moved = result.rowcount if result.rowcount is not None and result.rowcount >= 0 else 0
                if moved:
                    print(f"[APPLY] {acc.kode}: {table_name}.{col_name} -> {moved} baris "
                          f"dipindah ke {child_kode}")

            # 6) Ubah target menjadi GROUP murni
            acc.tingkat = TingkatAkun.GROUP
            acc.saldo = Decimal("0")
            acc.allow_system_posting = False
            acc.allow_manual_posting = False
            acc.is_control_account = False
            acc.subledger_type = None
            acc.system_account_type = None
            acc.reconciliation_required = False
            db.flush()
            print(f"[APPLY] {acc.kode}: menjadi GROUP (non-postable, saldo=0)")

        # ---------- Group lepas (induk sudah GROUP, bukan target run ini) ----------
        for gp in group_plans:
            if gp["attached"] is not None:
                continue  # sudah dibuat di loop target
            induk = gp["induk"]
            group_obj = AkunPerkiraan(
                kode=gp["kode"], nama=gp["nama"], header=induk.header,
                tingkat=TingkatAkun.GROUP,
                induk_id=induk.id, induk_kode=induk.kode,
                saldo_normal=induk.saldo_normal, saldo=Decimal("0"),
                status="AKTIF", is_subledger=False,
                account_class=induk.account_class,
                account_subclass=induk.account_subclass,
                financial_statement=induk.financial_statement,
                report_group=induk.report_group,
                system_account_type=None,
                allow_system_posting=False, allow_manual_posting=False,
                is_control_account=False, subledger_type=None,
                reconciliation_required=False, active=True,
            )
            db.add(group_obj)
            db.flush()
            audit_insert("CREATE_GROUP", gp["kode"], induk.kode,
                         {"nama": gp["nama"], "induk_kode": induk.kode})
            print(f"\n[APPLY] Node GROUP lepas {gp['kode']} {gp['nama']!r} dibuat di bawah {induk.kode}")

        db.commit()
        print("\n" + "=" * 72)
        print("SUKSES — semua perubahan ter-commit dalam satu transaksi.")
        print("=" * 72)
        print("LANGKAH BERIKUTNYA (via UI Akun Perkiraan):")
        print("  1. Di bawah 113000 Piutang Lain-lain (GROUP):")
        print("     buat 113002 PT HIKARI ABADI INDONESIA, 113003 CV HADID JAYA,")
        print("     113004 PT EPIC INDO PERKASA, 113005 Ichsan, dst.")
        print("     >> KETIK kode secara MANUAL. Saran kode otomatis akan")
        print("        mengusulkan 113101 (blok kode karyawan) — jangan dipakai.")
        print("  2. Di bawah 113100 Piutang Karyawan (GROUP):")
        if any(p["karyawan_rows"] for p in plans):
            print("     akun karyawan sudah dibuat script (--seed-karyawan).")
            print("     Cukup pastikan link akun_piutang di form Karyawan benar.")
        else:
            print("     buat 113101 ARIS M, 113102 ALFATH, dst. (35 akun).")
            print("     >> KETIK kode secara MANUAL. Saran otomatis mengusulkan")
            print("        113001 yang sudah dipakai penampung histori -> error.")
            print("     >> Lalu link tiap akun di form Karyawan (field akun piutang).")
        print("  3. Di bawah 221000 / 310000:")
        print("     buat 221002..221006 (akun mesin) dan 310002..310004")
        print("     (pemegang saham). Auto-kode OK (221002, 310002, ...).")
        print("  4. Histori jurnal lama tetap utuh di 113001/221001/310001 —")
        print("     Neraca/Buku Besar/Laba Rugi mengikuti otomatis.")
        print("  5. Audit tersimpan di tabel restructure_coa_audit.")
        return 0

    except Exception as exc:
        db.rollback()
        print(f"\n[ERROR] Gagal — SEMUA perubahan di-rollback. Detail: {exc}")
        import traceback
        traceback.print_exc()
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
