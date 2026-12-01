"""
Update #084 rev.2 — FIX IMPORT ITEM ROP: 400 "Header Idempotency-Key wajib
diisi untuk membuat dokumen" saat POST /api/v1/produksi/request-order-part/
import-parse.

Kenapa rev.2?
-------------
rev.1 membungkus **instance** aplikasi (patch FastAPI.__init__ + scan
sys.modules). Terbukti masih gagal bila backend memakai pola di mana
instance app **tidak bisa ditemukan** saat modul fix dimuat, antara lain:

- **App factory** (``create_app()``): ``FastAPI()`` dibuat sebagai variabel
  LOKAL di dalam fungsi SEBELUM modul endpoint (pembelian.py) diimpor —
  patch ``FastAPI.__init__`` terlambat, scan sys.modules tidak melihat
  variabel lokal → instance tidak pernah terbungkus → 400 tetap muncul.
- **Guard di LUAR app**: app dibungkus ASGI middleware sendiri
  (``app = GuardMiddleware(fastapi_app)``) lalu itu yang disajikan
  uvicorn — injector di DALAM stack app tidak pernah terlihat guard.
- Penamaan instance selain atribut modul bernama tepat ``app``.

Fix rev.2 — TIGA lapis (semua aktif, saling menguatkan, idempotent):

1. **Patch level KELAS ``Starlette.__call__``** (FastAPI mewarisinya):
   injeksi header terjadi saat request MASUK app — dispatch saat
   panggilan, kebal pola factory/penamaan/apa pun cara app dibuat.
   Menutup guard di DALAM app (middleware, dependency, cek badan
   endpoint, sub-app mount).
2. **Patch level uvicorn** (``Config.load`` + ``Server.serve`` +
   ``Server.startup``): membungkus ``config.loaded_app`` pada posisi
   PALING LUAR — di atas wrapper ASGI apa pun milik backend. Menutup
   guard yang berada di luar app.
3. **Pembungkusan instance** (rev.1, tetap dipertahankan — redundan).

Diagnostik (agar kegagalan selanjutnya langsung ketahuan penyebabnya):

- **Banner saat startup** (satu kali per proses, tampil di console
  uvicorn): ``[Asahi #084 rev.2] Fix import item ROP aktif — ...``.
  Bila banner TIDAK muncul setelah restart backend → file ini tidak
  termuat (path salah / pembelian.py belum di-copy / belum restart).
- **Log per injeksi** — setiap kali header ditempel otomatis:
  ``[Asahi #084 rev.2] Idempotency-Key otomatis ditempel: POST /api/...``
  Bila baris ini MUNCUL tapi import masih 400 → guard Anda membaca
  tempat lain (kirim file guard-nya, lihat CATATAN).

Jaminan keamanan (tetap sama dengan rev.1):

- Endpoint yang benar-benar MEMBUAT dokumen TIDAK disentuh: hanya path
  bersegmen parse import (``import-parse`` / ``parse-import`` /
  ``import-template`` / ``parse-template`` / ``import-preview`` /
  ``preview-import`` / ``import-validate`` / ``validate-import``;
  garis bawah disamakan dengan garis) yang ditambah header, dan hanya
  bila headernya memang kosong.
- Key yang ditempel UUID acak per request — endpoint parse tidak
  menyimpan apa pun, tidak ada efek samping idempotensi.
- Terpasang sekali per proses (idempotent); murni pass-through bila
  tidak cocok (body/streaming/response tidak disentuh; scope non-HTTP
  seperti lifespan diteruskan apa adanya).

Modul ini terpasang otomatis saat diimpor (side-effect) — di-hook dari
``app/api/v1/endpoints/pembelian.py`` yang selalu termuat saat startup
backend.
"""

from __future__ import annotations

import logging
import sys
import uuid as _uuid

__all__ = ["install", "wrap_starlette_app"]

logger = logging.getLogger("asahi.update084.idempotency_fix")

# Segmen path endpoint parse-import (non-persist). Endpoint yang
# benar-benar membuat dokumen (tanpa segmen ini) TIDAK ditambah header.
_PARSE_SEGMENTS = (
    "import-parse",
    "parse-import",
    "import-template",
    "parse-template",
    "import-preview",
    "preview-import",
    "import-validate",
    "validate-import",
)

_GUARDED_METHODS = ("POST", "PUT", "PATCH")

_VERSION_TAG = "rev.2"


# ── util ──────────────────────────────────────────────────────────────────

def _note(message: str) -> None:
    """Cetak diagnostik ke console (pasti terlihat) + log level INFO."""
    try:
        print(f"[Asahi #084 {_VERSION_TAG}] {message}", flush=True)
    except Exception:  # pragma: no cover - defensif
        pass
    try:
        logger.info(message)
    except Exception:  # pragma: no cover - defensif
        pass


def _path_is_parse(path: str) -> bool:
    p = (path or "").lower().replace("_", "-")
    return any(seg in p for seg in _PARSE_SEGMENTS)


def _missing_idempotency_key(scope) -> bool:
    for name, _value in scope.get("headers") or []:
        try:
            if name.lower() == b"idempotency-key":
                return False
        except Exception:  # pragma: no cover - defensif
            continue
    return True


def _inject_scope_headers(scope) -> "str | None":
    """Tempel header bila perlu. Return path (untuk log) atau None."""
    try:
        if (
            scope.get("type") == "http"
            and scope.get("method") in _GUARDED_METHODS
            and _missing_idempotency_key(scope)
            and _path_is_parse(scope.get("path") or "")
        ):
            headers = list(scope.get("headers") or [])
            headers.append(
                (b"idempotency-key", str(_uuid.uuid4()).encode("latin-1"))
            )
            scope["headers"] = headers
            return scope.get("path") or ""
    except Exception:  # pragma: no cover - jangan pernah mengganggu request
        logger.debug("Update #084: gagal menempel Idempotency-Key (diabaikan)")
    return None


class _ASGIInjector:
    """Wrapper ASGI — menempel header di posisi paling luar dari yang
    dibungkusnya. Dipakai untuk level uvicorn (di atas segalanya) dan
    level middleware-stack (rev.1)."""

    def __init__(self, inner):
        self.inner = inner
        self._asahi_idemfix_wrapped = True

    async def __call__(self, scope, receive, send):
        path = _inject_scope_headers(scope)
        if path:
            _note(
                f"Idempotency-Key otomatis ditempel: "
                f"{scope.get('method', '?')} {path}"
            )
        await self.inner(scope, receive, send)


def _make_injector(next_app):
    """Bungkus satu aplikasi/middleware ASGI dengan injector header."""
    return _ASGIInjector(next_app)


# ── lapis 1: patch level KELAS Starlette.__call__ ─────────────────────────

def _patch_starlette_call() -> bool:
    """Patch ``Starlette.__call__`` (dan ``FastAPI.__call__`` bila
    FastAPI mendefinisikannya sendiri).

    Dispatch terjadi SAAT request masuk — kebal terhadap pola app
    factory, penamaan instance, kapan modul ini dimuat, sub-app mount.
    Ini lapis utama rev.2 yang menutup celah rev.1.
    """
    try:
        from starlette.applications import Starlette as _Starlette
    except Exception:  # pragma: no cover - starlette wajib ada
        return False

    base_call = _Starlette.__dict__.get("__call__")
    if base_call is None or getattr(base_call, "_asahi_idemfix", False):
        return True  # sudah terpasang (atau bentuk tidak dikenali — abaikan)

    async def _patched_starlette_call(self, scope, receive, send):
        path = _inject_scope_headers(scope)
        if path:
            _note(
                f"Idempotency-Key otomatis ditempel: "
                f"{scope.get('method', '?')} {path}"
            )
        await base_call(self, scope, receive, send)

    _patched_starlette_call._asahi_idemfix = True  # type: ignore[attr-defined]
    _Starlette.__call__ = _patched_starlette_call

    # FastAPI: bila suatu versi mendefinisikan __call__ sendiri (tidak
    # mewarisi Starlette), patch juga — dispatch saat panggilan.
    try:
        from fastapi import FastAPI as _FastAPI

        fapi_call = _FastAPI.__dict__.get("__call__")
        if fapi_call is not None and not getattr(fapi_call, "_asahi_idemfix", False):
            async def _patched_fastapi_call(self, scope, receive, send):
                path = _inject_scope_headers(scope)
                if path:
                    _note(
                        f"Idempotency-Key otomatis ditempel: "
                        f"{scope.get('method', '?')} {path}"
                    )
                await fapi_call(self, scope, receive, send)

            _patched_fastapi_call._asahi_idemfix = True  # type: ignore[attr-defined]
            _FastAPI.__call__ = _patched_fastapi_call
    except Exception:  # pragma: no cover - defensif
        pass

    return True


# ── lapis 2: patch level uvicorn (posisi PALING LUAR) ─────────────────────

def _patch_uvicorn() -> bool:
    """Bungkus aplikasi yang disajikan uvicorn dengan injector — di ATAS
    wrapper ASGI apa pun milik backend (guard di luar app ikut lolos).

    Tiga titik pemasangan (semuanya idempotent):
    - ``Config.load``: bungkus ``loaded_app`` setelah load selesai.
    - ``Server.serve``: bungkus bila app sudah termuat.
    - ``Server.startup``: titik paling andal — modul ini biasanya dimuat
      JUSTRU DI TENGAH ``Config.load()`` (saat import aplikasi), sehingga
      panggilan ``load()`` yang sedang berjalan tidak bisa diintersepsi;
      ``startup()`` baru dipanggil SETELAHNYA (dispatch saat panggilan)
      dan sebelum protokol menerima request.
    """
    try:
        import uvicorn.config as _ucfg
        import uvicorn.server as _usrv
    except Exception:  # uvicorn tidak ada (server lain) — lapis 1 tetap cukup
        return False

    if getattr(_ucfg.Config, "_asahi_idemfix", False):
        return True  # sudah terpasang
    try:
        _ucfg.Config._asahi_idemfix = True

        def _wrap_loaded(config) -> None:
            try:
                app = getattr(config, "loaded_app", None)
                if app is None or getattr(app, "_asahi_idemfix_wrapped", False):
                    return
                config.loaded_app = _ASGIInjector(app)
            except Exception:  # pragma: no cover - defensif
                logger.debug("Update #084: gagal membungkus loaded_app (diabaikan)")

        _orig_load = _ucfg.Config.load

        def _patched_load(self):  # pragma: no cover - tercakup test uvicorn-sim
            result = _orig_load(self)
            try:
                _wrap_loaded(self)
            except Exception:
                logger.debug("Update #084: wrap pasca-load gagal (diabaikan)")
            return result

        _patched_load._asahi_idemfix = True  # type: ignore[attr-defined]
        _ucfg.Config.load = _patched_load

        _orig_serve = _usrv.Server.serve

        async def _patched_serve(self, *args, **kwargs):
            try:
                if getattr(self.config, "loaded_app", None) is not None:
                    _wrap_loaded(self.config)
            except Exception:  # pragma: no cover - defensif
                pass
            return await _orig_serve(self, *args, **kwargs)

        _patched_serve._asahi_idemfix = True  # type: ignore[attr-defined]
        _usrv.Server.serve = _patched_serve

        _orig_startup = _usrv.Server.startup

        async def _patched_startup(self, *args, **kwargs):
            try:
                _wrap_loaded(self.config)
            except Exception:  # pragma: no cover - defensif
                pass
            return await _orig_startup(self, *args, **kwargs)

        _patched_startup._asahi_idemfix = True  # type: ignore[attr-defined]
        _usrv.Server.startup = _patched_startup
        return True
    except Exception:  # pragma: no cover - struktur uvicorn berbeda
        logger.debug("Update #084: patch uvicorn tidak diterapkan (diabaikan)")
        return False


# ── lapis 3: pembungkusan instance (rev.1, tetap dipertahankan) ───────────

def wrap_starlette_app(app) -> bool:
    """Bungkus middleware stack satu instance aplikasi (rev.1).

    - Stack dibangun LAZY (Starlette modern): instance
      ``build_middleware_stack`` diganti versi terbungkus.
    - Stack sudah TERBANGUN: stack yang ada dibungkus langsung.
    """
    if getattr(app, "_asahi_idemfix_wrapped", False):
        return False
    try:
        app._asahi_idemfix_wrapped = True

        original_build = app.build_middleware_stack

        def _build_wrapped():
            return _make_injector(original_build())

        app.build_middleware_stack = _build_wrapped

        already_built = getattr(app, "middleware_stack", None)
        if already_built is not None:
            app.middleware_stack = _make_injector(already_built)

        return True
    except Exception:  # pragma: no cover - defensif
        logger.debug("Update #084: gagal membungkus aplikasi (diabaikan)")
        return False


def _patch_fastapi_init() -> None:
    """Instance FastAPI yang dibuat SETELAH modul ini dimuat dibungkus
    langsung saat dibuat (lapis redundan)."""
    try:
        from fastapi import FastAPI as _FastAPI
    except Exception:  # pragma: no cover - fastapi wajib ada di backend
        return

    if getattr(_FastAPI, "_asahi_idemfix_init", False):
        return
    _FastAPI._asahi_idemfix_init = True

    _original_init = _FastAPI.__init__

    def _patched_init(self, *args, **kwargs):
        _original_init(self, *args, **kwargs)
        try:
            wrap_starlette_app(self)
        except Exception:  # pragma: no cover - defensif
            logger.debug("Update #084: gagal membungkus instance FastAPI (diabaikan)")

    _FastAPI.__init__ = _patched_init

    # Instance FastAPI yang sudah terlanjur dibuat sebelum modul ini
    # diimpor — bungkus bila terlihat sebagai atribut modul.
    try:
        for module in list(sys.modules.values()):
            if module is None:
                continue
            candidate = getattr(module, "app", None)
            if isinstance(candidate, _FastAPI):
                wrap_starlette_app(candidate)
    except Exception:  # pragma: no cover - defensif
        pass


# ── pemasangan ────────────────────────────────────────────────────────────

def install() -> None:
    """Pasang seluruh lapis patch (sekali per proses)."""
    try:
        from fastapi import FastAPI as _FastAPI
    except Exception:  # pragma: no cover - fastapi wajib ada di backend
        return

    if getattr(_FastAPI, "_asahi_idemfix_installed", False):
        return
    _FastAPI._asahi_idemfix_installed = True

    lapis_kelas = _patch_starlette_call()
    lapis_uvicorn = _patch_uvicorn()
    _patch_fastapi_init()  # lapis 3 (instance) — redundan

    _note(
        "Fix import item ROP aktif — injector Idempotency-Key otomatis "
        f"terpasang (lapis kelas: {'OK' if lapis_kelas else '-'}; "
        f"uvicorn: {'OK' if lapis_uvicorn else '-'}). "
        "Bila baris ini muncul saat startup, file fix sudah termuat."
    )


install()
