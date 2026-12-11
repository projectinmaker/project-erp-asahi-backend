"""=== Update #100 — Normalisasi waktu WIB (Asia/Jakarta, UTC+7) ===

Menjawab catatan user: "jam di ERP masih belum WIB jadi kesusahan aku cek
di log aktivitas". Akar masalah ganda:

1. Kolom timestamp di database ditulis/dibaca dengan campuran semantik:
   - `created_at` (timestamptz, default `datetime.utcnow` + sesi DB UTC)
     = instant UTC yang benar, tetapi dikirim mentah ke frontend tanpa
     normalisasi → tampilan bergantung timezone browser.
   - Nilai host-local (`datetime.now()` di server WIB, mis. statistik
     retensi log) = naive WIB → dikirim tanpa offset.
2. Filter tanggal Log Aktivitas memakai `datetime.combine(date, 00:00)`
   NAIVE vs `created_at` (instant UTC) → baris jam 00:00–06:59 WIB jatuh
   ke hari SEBELUMNYA saat difilter menurut tanggal.

Konvensi modul ini:
- `to_wib(dt)`   — naive DIANGGAP UTC (konvensi kolom DB) → aware WIB.
- `to_wib_local(dt)` — naive DIANGGAP jam lokal server WIB (nilai
  `datetime.now()` host) → aware WIB. Kebalikan `to_wib`; salah pilih
  fungsi = geser 7 jam.
- `wib_day_bounds(d)` — batas awal/akhir hari WIB sebagai datetime AWARE
  untuk filter tanggal kolom timestamptz (00:00 WIB tanggal D =
  17:00 UTC hari sebelumnya).

Semua keluaran berupa datetime aware (ISO dengan offset +07:00) sehingga
frontend mana pun menampilkan nilai WIB yang sama.
"""
from datetime import date, datetime, timedelta, timezone

try:  # Python 3.9+ — zoneinfo ada di stdlib.
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover — fallback Python lama.
    ZoneInfo = None  # type: ignore[assignment]


def _wib_zone():
    """ZoneInfo Asia/Jakarta bila tersedia; fallback offset tetap +07:00."""
    if ZoneInfo is not None:
        try:
            return ZoneInfo('Asia/Jakarta')
        except Exception:
            pass
    return timezone(timedelta(hours=7), name='WIB')


WIB = _wib_zone()


def to_wib(dt: datetime | None) -> datetime | None:
    """Konversi datetime → aware WIB; nilai NAIVE dianggap UTC (kolom DB)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB)


def to_wib_local(dt: datetime | None) -> datetime | None:
    """Konversi datetime host-local WIB (hasil datetime.now() di server
    WIB) → aware WIB; nilai NAIVE dianggap jam dinding WIB."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=WIB)
    return dt.astimezone(WIB)


def wib_day_bounds(d: date) -> tuple[datetime, datetime]:
    """(awal, akhir) hari WIB sebagai datetime AWARE — untuk filter tanggal.

    Contoh: d = 2025-12-11 → (2025-12-11T00:00:00+07:00,
    2025-12-11T23:59:59.999999+07:00). Dibandingkan ke kolom timestamptz
    sebagai instant yang benar, sehingga baris jam 00:00–06:59 WIB tetap
    terhitung pada hari yang benar (sebelumnya 00:00 naive dibaca sebagai
    00:00 UTC = 07:00 WIB — 7 jam pertama hari WIB "hilang" ke hari sebelumnya).
    """
    start = datetime(d.year, d.month, d.day, tzinfo=WIB)
    end = start + timedelta(days=1) - timedelta(microseconds=1)
    return start, end
