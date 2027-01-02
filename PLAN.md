# Noodle Pixum — Phased, Test-Gated Remediation Plan (`AUDIT.md`)

**Target Baseline:** `main` at `40fe31f` (PR #11 / `d8a1f18`), addressing all 26 findings (`F-01`–`F-26`) in [`AUDIT.md`](AUDIT.md).  
**Architectural Guardrails:** Single-process FastAPI + Uvicorn (`--workers 1`), vanilla ES-module JS/CSS/HTML (no bundler/framework), minimal Docker image, zero unnecessary third-party dependencies.  
**Status:** Batches 0–6 are done and merged in PR #13; its description lists where the work differs from this plan. Batch 7 waits for Checkpoints 2–4.

---

## 1. Architecture Decisions & Open Questions

### Up-Front Design Decisions

| Decision Area | Choice Made | Rejected Alternative & Rationale |
|---|---|---|
| **Synthetic `.mcfx` test fixture (Batch 0)** | Generate a valid SQLite `.mcfx` dynamically in `conftest.py` (`tmp_path_factory`, `205 × 270 mm`, 26 pages, `coverWidth=420`, `coverHeight=274`, `4 MB`-padded `data.mcf`, `folderid.xml`, `spinetextarea`), honoring `MCFX_TEMPLATE` env var if explicitly set. | Committing a 4 MB binary `.mcfx` to git bloats history. Note: `old_width=205.0 mm` is required so existing [`test_server.py:590-601`](test_server.py#L590-L601) (`102.5 / 205.0 * 90 == 45`) passes identically. |
| **Pure-JS test harness (Batch 0)** | Use Node 22's built-in `node --test` on native ES modules (`tests/*.test.mjs`) importing `static/layouts.js`, `static/adjust.js`, and a new DOM-free `static/geometry.js`. | Vitest/Jest/Playwright add `package.json`, `node_modules`, and CI bloat for pure math/preflight logic. |
| **Persistence locking (`F-03`)** | Process-wide `threading.RLock` instances in `server.py` (`_layouts_lock` and per-project `_project_lock(project_id)`), never held across `await`, paired with unique-temp-file + `os.fsync` (file and parent dir) in `safekeeping.write()`. | SQLite migration violates lean JSON-folder design; `asyncio.Lock` alone cannot serialize FastAPI's sync `def` threadpool endpoints (`delete`, `untrash`, `backup`) or `asyncio.to_thread(bring_back)` against the event loop. |
| **DNS-rebinding SSRF pinning (`F-14`)** | Subclass `httpcore.AsyncNetworkBackend` (`_PublicOnlyBackend`, ~25 LOC, already installed via `httpx==0.29.0`/`httpcore==1.0.9`) to resolve once, assert all IPs `is_global`, and connect TCP directly to the verified IP while preserving `Host`/TLS SNI. | Adding a third-party SSRF library or disabling redirects breaks Wikimedia/Openverse CDNs and adds dependencies. |
| **PDF `/TrimBox`, `/BleedBox` & sRGB `OutputIntent` (`F-12`)** | Pure-Python PDF 1.4 incremental updater (`pdf_boxes.py`, ~80 LOC) appending updated Page dicts (`/TrimBox`, `/BleedBox`), Catalog `/OutputIntents`, compressed sRGB ICC stream (`ImageCms.createProfile('sRGB')`), and `xref`/`trailer /Prev`. | `pikepdf` bundles ~10–15 MB of C++ `libqpdf`. Cairo's `PDF_VERSION_1_4` output always uses classic uncompressed `xref` tables and simple Page dicts. Revisit `pikepdf` *only* if Checkpoint 3 print-shop uploaders require full PDF/X-4 rewriting. |
| **Adjustment precision (`F-18`)** | Reorder the adjustment pipeline in **both** `adjust.py` and `static/adjust.js` to `tone` (exposure/shadows/highlights/contrast) → `matrix` (saturation/B&W) → `warmth`, preserving B&W+warmth sepia and eliminating 8-bit highlight clipping when combining high saturation with exposure/highlight recovery. Keep single-pass 8-bit LUT fast path when `saturation == 0 and not bw`. | Adding `numpy` (~60–100 MB in Docker) or full float32 Pillow band pipelines triples peak RAM on 48 MP photos for marginal gain over eliminating pre-tone saturation clipping. |
| **`prints/` cache invalidation (`F-08`, `F-11`, `F-18`)** | Add explicit `PRINT_CACHE_VER = 2` to `prints/` filename stems in `server.py` (`{asset}-{version}-{kind}-v{PRINT_CACHE_VER}`) and `exporter.decorate` (`{asset}-art-v{PRINT_CACHE_VER}`). | `exporter.recipe()` only hashes `ADJUST_CODE` for adjusted photos; `plain` photos never invalidated when `exporter.printable()` ICC/EXIF behavior changed. Bumping `PRINT_CACHE_VER` cleanly invalidates both `plain` and adjusted cached files, and `run_export` sweeps old files automatically. |
| **Unified Geometry Contract (`F-02`, `F-06`, `F-09`, `F-10`, `F-13`)** | Mirror one shared coordinate/zone specification in `geometry.py` (Python) and `static/geometry.js` (JS), cross-tested via parity tests (like `test_adjust.py:36`). | Patching bleed/spine/faces/resize independently caused the existing divergences between editor preview, preflight, and export. |
| **Docker fonts & `Comic Relief` Italic (`F-05`, `F-17`)** | Install `fontconfig` (CLI binary for `fc-cache`, ~200 KB) in `Dockerfile`, copy `static/fonts/print/*.ttf` to `/usr/local/share/fonts/noodle-pixum/`, add a 12-line Fontconfig rule synthesizing oblique for `Comic Relief` italic, run `fc-cache -f`, and call `FcConfigAppFontAddDir` in `svg.py`. | Installing full `fonts-noto-*` adds 10–150 MB; Fontconfig synthetic oblique matches CSS faux-italic with zero extra `.ttf` files. |
| **Existing album migration (`F-06`, `F-23`)** | Add `schemaVersion: 1` lazily on next save; never auto-shift existing cover items on load (visually display the spine band so the user sees overlap and can re-snap cleanly); never overwrite `p.w`/`p.h` with thumbnail pixels (keep fallback aspect ratio in memory only). | Auto-rewriting saved coordinates on open would trigger spurious `rev` bumps/409 conflicts and silently alter already-checked covers. |

### Open Questions Requiring User Confirmation (Before Starting Specific Batches)

1. **Before Batch 1 (`F-05` / `F-10` — Emoji & non-Latin fallback in Docker):** Keep the Docker image minimal (only the 10 bundled Latin/Greek/Cyrillic print fonts + preflight warning for unprintable characters), **or** install `fonts-noto-core` / `fonts-noto-color-emoji` (~15 MB) so emojis/extra scripts render in PDF/JPG exports? *(Default in plan: keep image minimal and catch unprintable glyphs in Batch 2 preflight.)*
2. **Before Batch 1 (`F-14` — Reverse-proxy blank-password block):** Confirm blocking blank `APP_PASSWORD` whenever `X-Forwarded-For`/`Forwarded` headers are present (with an explicit opt-out env var `ALLOW_UNAUTHENTICATED_PROXY=1` for trusted VPN/Authelia/Tailscale setups that terminate auth at the proxy). *(Default in plan: block by default + opt-out env var.)*
3. **Before Batch 5 (`F-17` — `Comic Relief` Italic):** Keep synthetic oblique via Fontconfig (matching browser faux-italic) **or** disable the Italic checkbox when `Comic Sans MS` is selected? *(Default in plan: Fontconfig synthetic oblique rule.)*

---

## 2. Master Finding Traceability Matrix

| Finding ID | Severity | Batch | Scope | Test Coverage Added |
|---|---|---|---|---|
| **F-01** | P0 | Batch 1 | Full | `test_pdf_writer.py`: 20-page multi-worker (`workers=8`) JPG export with text on every spread |
| **F-02** | P0 | Batch 2 | Full | `test_pdf_writer.py`: pixel assertions on Photoweb & `own` (`inner=True`) Page 1, last page, contrasting Pages 2–3, spread-crossing item, and `cover='ends'` |
| **F-03** | P0 | Batch 1 | Full | `test_server.py`: `fsync`/atomic write spy, concurrent `restore`+`add_layout` & `delete`+`save`/`export` thread-race tests, corrupt `project.json` resilience |
| **F-04** | P0 | Batch 1 | Full | `test_server.py`: backup upload byte-cap (`413`), multi-file zip-bomb cumulative byte-cap (`400`), and entry-count cap (`400`) |
| **F-05** | P0 | Batch 1 | Full | `test_artwork.py`: SVG `<text>` non-blank pixel assertion via `svg.py`; Checkpoint 1 Docker `fc-list` & in-container `svg.py` smoke check |
| **F-06** | P1 | Batch 2 | Full | `tests/geometry.test.mjs` & `test_pdf_writer.py`: cover back/spine/front zone coordinates and centered front/back `cover='ends'` pixel checks |
| **F-07** | P1 | Batch 4 + Batch 7 | Deterministic Part (B4) / Runtime-Gated (B7) | `test_mcfx_writer.py`: clamped corner `length`, stripped trailing `\n`; B7 updates `gap`/`shadowAngle`/Qt weight assertions after Checkpoint 3 |
| **F-08** | P1 | Batch 3 + Batch 7 | Deterministic Part (B3) / Runtime-Gated (B7) | `test_server.py`: EXIF orientation 5–8 swap in `_facts()`; `tests/geometry.test.mjs`: `onload` never overwrites missing `p.w`/`p.h` with preview size; B7 verifies live Noodle payload |
| **F-09** | P1 | Batch 2 | Full | `tests/geometry.test.mjs`: face in 10 mm cover bleed flagged as cut off, rotated (`15°`/`45°`) face on fold detected, cover spine band width detected, background faces checked |
| **F-10** | P1 | Batch 2 | Full | `test_server.py` & `tests/geometry.test.mjs`: `/preflight` Pango unknown-glyph & overflow tests, `project.print` rescaled DPI test, inner gutter & spine text safe-zone warnings |
| **F-11** | P1 | Batch 3 | Full | `test_adjust.py` & `test_server.py`: Display P3, AdobeRGB, CMYK+CMYK-ICC, `LA`+Grayscale-ICC round-trips, Linear-sRGB detection, `PRINT_CACHE_VER` cache invalidation |
| **F-12** | P1 | Batch 4 + Batch 7 | Deterministic Part (B4) / Runtime-Gated (B7) | `test_pdf_writer.py`: `/TrimBox`, `/BleedBox`, `/OutputIntents`, xref/offset integrity check; B7 adjusts Saal/Flexilivre shop rules after Checkpoint 3 |
| **F-13** | P1 | Batch 2 | Full | `test_resize.py` & `test_server.py`: piecewise back/spine/front cover reflow when spine grows 10→30 mm, `change_product` clears `print` |
| **F-14** | P1 | Batch 1 | Full | `test_artwork.py`: `_PublicOnlyBackend` IP pinning test (blocks DNS rebinding); `test_server.py`: `X-Forwarded-For` blank-password block (`503`), 401 & comment rate limits (`429`) |
| **F-15** | P1 | Batch 1 | Full | `test_mcfx_writer.py` & `test_server.py`: rejects `.mcfx` containing SQLite triggers, views, or extra tables; `pillow>=13.1.0` version assertion |
| **F-16** | P1 | Batch 3 + Batch 7 | Deterministic Part (B3) / Runtime-Gated (B7) | `test_server.py`: `/original` retry before fallback, `404`/`isTrashed` vs `502`/`429` separation, all-deleted album `lost` detection, non-JSON proxy handling; B7 verifies live `?edited=true` |
| **F-17** | P1 | Batch 5 + Batch 7 | Deterministic Part (B5) / Runtime-Gated (B7) | `test_pdf_writer.py`: `Comic Relief` italic rendering; `tests/geometry.test.mjs` / static checks for `checkVisibility` guard & touch CSS; B7 applies Checkpoint 4 Safari/iOS fixes |
| **F-18** | P2 | Batch 3 | Full | `test_adjust.py` & `test_server.py`: high-saturation + negative-highlights non-clipping check, Python-vs-JS parity test, `/light` includes artwork & single-channel clip |
| **F-19** | P2 | Batch 3 | Full | `test_pdf_writer.py`: `_pixels()` `'BGRa'` pixel parity, JPG limit-exceeded note warning; `test_artwork.py`: streamed download temp-file behavior |
| **F-20** | P2 | Batch 4 + Batch 7 | Deterministic Part (B4) / Runtime-Gated (B7) | `test_mcfx_writer.py`: extra column in `Files`, preserved non-image metadata rows, updated `data.mcf` `LastModified`; B7 adds booklet/softcover template support if Checkpoint 3 needs it |
| **F-21** | P2 | Batch 3 | Full | `test_artwork.py`: `width="25000" height="25000"` large-viewBox SVG succeeds under `RLIMIT_AS` |
| **F-22** | P2 | Batch 5 | Full | `tests/geometry.test.mjs`: passive metadata refresh does not dirty/bump `rev`; `wheelTimer` cancel on undo; `loading="lazy"` & incremental strip cache unit checks |
| **F-23** | P2 | Batch 6 | Full | `test_server.py`: `schemaVersion` round-trip, corrupt `art/*.jpg` rejected on backup restore, `go_back` restores `print` & survives same-second calls; `test_artwork.py`: 302 without `Location` returns 502 |
| **F-24** | P2 | Batch 6 | Full | `test_server.py`: lifespan cleans stale `work-*`/`restore-*`, unauthenticated `GET /healthz` returns `200` even with `APP_PASSWORD` |
| **F-25** | P3 | Batch 5 | Full | `test_pdf_writer.py`: trailing-space centered/right alignment parity; `tests/geometry.test.mjs`: duplicate background-image detection |
| **F-26** | P3 | Batch 5 + Batch 6 | Full (UX/art/`.mcfx` in B5; Logs in B6) | `test_mcfx_writer.py`: no `/data/` URI in `fotoRelationships`; `test_server.py`: `DELETE /api/projects/{id}/art/{key}` (blocks if in use, deletes if unused), log filter redacts `/share/` token |

*Traceability audit: all 26 findings (`F-01`–`F-26`) mapped; 0 dropped.*

---

## 3. Batch-by-Batch Execution Plan

### Batch 0 — Unlock Test Suite & Pure-JS Harness — ✅ Done
- **Goal & Findings Addressed:** Eliminate skipped tests in `test_mcfx_writer.py` and `test_server.py` using a deterministic synthetic `.mcfx` fixture, and establish a zero-dependency `node --test` harness for pure JS modules. *(Unblocks verification for all subsequent batches.)*
- **Dependencies:** None.
- **Exact File & Symbol Changes:**
  - `conftest.py` *(new)*:
    - Add `build_synthetic_mcfx(path: Path, pages=26, width=205.0, height=270.0, cover_width=420.0, cover_height=274.0)` creating a valid SQLite `.mcfx` with `PRAGMA application_id = 0x4D434658`, table `Files(Filename TEXT PRIMARY KEY, Data BLOB, LastModified INTEGER)`, `folderid.xml` containing a UUID `folder_id`, and `4 MB`-padded `data.mcf` (`mcfx_writer._pad`) with `<fotobook folderID="..." article_name="Large%20Portrait" productname="ALB98">`, `<project .../>`, `<savingVersion .../>`, `<articleConfig productvariant_visiblename="Matte"/>`, `<fotoRelationships/>`, `<page type="fullcover">` (with `<bundlesize width="4200" height="2740"/>` and `<area areatype="spinetextarea"/>`), `<page type="emptypage" pagenr="0">` (`bundlesize width="4100" height="2700"`), and `<page type="normalpage" pagenr="1..26">` (`bundlesize width="4100" height="2700"`).
    - Expose session-scoped fixture `mcfx_template(tmp_path_factory)` that uses `os.environ['MCFX_TEMPLATE']` when present and otherwise builds the synthetic template once per session.
  - `test_mcfx_writer.py` & `test_server.py`:
    - Remove module-level `pytestmark = pytest.mark.skipif(...)`; wire tests to use the `mcfx_template` fixture (or fallback path set via `conftest.py` before collection).
  - `tests/layouts.test.mjs` *(new)*:
    - Native `node --test` suite exercising `static/layouts.js` (`arrangements`, `divide`, `focus`, `chapters`, `share`) and `static/adjust.js` (`combine`, `curves`, `matrix`).
- **Data / Cache / Compatibility Impact:** None (test-only).
- **New Automated Tests Required:** All existing tests in `test_mcfx_writer.py` and `test_server.py` running unskipped + initial `tests/layouts.test.mjs`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  # Must show 0 skipped (except if node absent, which is present), 0 failed.
  node --test tests/*.test.mjs
  ```

---

### Batch 1 — P0 Blockers: Pango Thread-Safety, Persistence Safety, Backup Caps, Docker Fonts & Security — ✅ Done
- **Goal & Findings Addressed:** Eliminate C crashes in JPG export (`F-01`), crash-corrupted/racy saves (`F-03`), backup disk-exhaustion DoS (`F-04`), broken Docker SVG `<text>` (`F-05`), DNS-rebinding SSRF + proxy auth bypass + missing rate limits (`F-14`), and vulnerable Pillow / malicious SQLite `.mcfx` (`F-15`).
- **Dependencies:** Batch 0.
- **Exact File & Symbol Changes:**
  - `pdf_writer.py` (`F-01`):
    - Change `_lock = threading.Lock()` (line 73) to `_lock = threading.RLock()`.
    - Acquire `_lock` inside `_Text.__init__`, `_Text.draw`, and `_Text.__exit__` (or hold `_lock` across `with _Text(...) as laid: laid.draw(...)` in `Sheets._draw_text` and `Sheets.add_text`).
  - `safekeeping.py` (`F-03`, `F-04`):
    - Rewrite `write(path, data)` to create a unique temp file via `tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix=f'.{path.name}.', suffix='.part', delete=False)`, write JSON, call `f.flush(); os.fsync(f.fileno())`, close, `os.replace(tmp_name, path)`, and `os.fsync` the parent directory descriptor (cleaning up `tmp_name` on exception).
    - Add `MAX_TOTAL_UNPACK = 4 * 1024 * 1024 * 1024` and `MAX_ZIP_ENTRIES = 10_000` in `unpack(source, target)`: check `len(infolist) > MAX_ZIP_ENTRIES` upfront and track cumulative `total_size += len(chunk)`, raising `ValueError('Backup is too large')` if exceeded.
  - `server.py` (`F-03`, `F-04`, `F-14`):
    - Add `_layouts_lock = threading.RLock()`, `_locks_guard = threading.Lock()`, `_project_locks = {}`, and helper `_project_lock(project_id: str) -> threading.RLock`.
    - Wrap all project-state mutations (`save`, `go_back`, `delete`, `untrash`, `erase`, `share`, `unshare`, `mark_comment`, `delete_comment`, `comment`, `export` job registration, `run_export` final file swap + `export.json` write via `safekeeping.write`, and `backup` per-folder packing) in `_project_lock(str(project))` (never holding the lock across `await`).
    - Wrap `layouts`, `add_layout`, `delete_layout`, and the `layouts.json` merge in `bring_back` with `_layouts_lock`.
    - In `projects()` (`GET /api/projects`), catch `(OSError, json.JSONDecodeError, KeyError)` per album so one corrupt `project.json` logs a warning and is skipped instead of crashing the home screen.
    - In `restore()` (`POST /api/backup`), enforce `MAX_BACKUP_UPLOAD = 2 * 1024 * 1024 * 1024` while reading `request.stream()`, raising `HTTPException(413, 'That backup is too large')`.
    - In `guard()` (`server.py:224-256`):
      - Refuse blank `APP_PASSWORD` with `503` if `request.headers.get('x-forwarded-for')` or `request.headers.get('forwarded')` is present (unless `os.environ.get('ALLOW_UNAUTHENTICATED_PROXY') == '1'`).
      - Add a lightweight in-memory sliding-window rate limiter (`_rate_limit(bucket, key, limit, window)`) keyed on client IP (`request.client.host`): max 20 failed Basic Auth attempts per 60 s (`429 Retry-After: 60`) and max 20 `POST /share/.../comments` per 60 s (`429`).
  - `artwork.py` (`F-03`, `F-14`):
    - Use `safekeeping.write(folder / f'{key}.json', record)` in `keep()` (line 215), and write `.preview.webp` / `.thumbnail.webp` via temp file + `replace`.
    - Implement `_PublicOnlyBackend(httpcore.AsyncNetworkBackend)` wrapping `httpcore._backends.anyio.AnyIOBackend`: resolve `host` once via `loop.getaddrinfo`, verify all resolved IPs satisfy `ipaddress.ip_address(...).is_global` (raising `httpx.ConnectError` / `HTTPException(502)` otherwise), and call `super().connect_tcp(verified_ip, port, ...)`. Attach to `web = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(network_backend=_PublicOnlyBackend()), ...)` (preserving Wikimedia/Openverse API calls which resolve to public IPs; allow tests to swap transport cleanly).
  - `mcfx_writer.py` (`F-15`):
    - Add `_validate_sqlite(db)` in `Album.__init__`: execute `PRAGMA trusted_schema = OFF`, query `SELECT type, name FROM sqlite_master`, and raise `ValueError` if any `trigger` or `view` exists or any non-internal table other than `Files` exists. Execute `PRAGMA trusted_schema = OFF` in `Album.save` as well.
  - `requirements.txt` (`F-15`):
    - Update `pillow==13.0.0` → latest patched `pillow==13.x` (`>=13.1.0`, fixing CVE-2026-137940).
  - `Dockerfile` & `svg.py` (`F-05`):
    - In `Dockerfile:2`, add `fontconfig` to `apt-get install`, copy `static/fonts/print/*.ttf` to `/usr/local/share/fonts/noodle-pixum/`, and run `fc-cache -f`.
    - In `svg.py`, before calling `cairosvg.svg2png`, register `Path(__file__).parent / 'static' / 'fonts' / 'print'` via `cffi`/`ctypes` `libfontconfig.so.1` `FcConfigAppFontAddDir` (non-fatal if already in system cache).
- **Data / Cache / Compatibility Impact:** Fully backward-compatible with all existing `/data` layouts and backups. New `ALLOW_UNAUTHENTICATED_PROXY` env var documented in `.env.example`.
- **New Automated Tests Required:**
  - `test_pdf_writer.py`: `test_multithreaded_jpg_export_with_text` (20+ spreads with text, `workers=8`).
  - `test_server.py`: `test_safekeeping_write_fsyncs_and_uses_unique_temp`, `test_concurrent_restore_and_layouts_no_race`, `test_concurrent_delete_and_export_serialized`, `test_corrupt_project_json_does_not_break_listing`, `test_backup_upload_and_zip_bomb_limits`, `test_proxy_header_requires_password`, `test_auth_and_comment_rate_limiting`, `test_rejects_mcfx_with_sqlite_trigger_or_view`.
  - `test_artwork.py`: `test_svg_text_renders_visible_pixels`, `test_public_only_backend_pins_verified_ip`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  docker build -t noodle-pixum:batch1 .
  docker run --rm noodle-pixum:batch1 sh -c 'fc-list : family | sort -u && python3 -c "import PIL, packaging.version as v; assert v.parse(PIL.__version__) >= v.parse(\"13.1.0\")"'
  ```

> ### STOP & VERIFY — Checkpoint 1 (Docker Clean Build & Font/SVG Smoke Check — `AUDIT.md` §5.1)
> Run §5.1 inside the `noodle-pixum:batch1` container: confirm all 10 print font families appear in `fc-list`, render an SVG with `<text font-family="sans-serif">Hello 123</text>` via `python /app/svg.py` and verify non-blank glyphs, confirm Pillow codecs (`JPEG`, `PNG`, `WEBP`, `HEIF`, `TIFF`, `ImageCms`), and verify `docker compose kill` mid-export does not corrupt `project.json`.

---

### Batch 2 — Unified Geometry Contract (Bleed, Cover Spine, Faces, Preflight & Product Reflow) — ✅ Done
- **Goal & Findings Addressed:** Implement one canonical coordinate/zone model shared across Python and JS to fix `inner=True` white bleed stripes (`F-02`), cover spine cropping/offset (`F-06`), face bleed/rotation/spine blind spots (`F-09`), inaccurate preflight DPI/gutter/Pango glyph checks (`F-10`), and cover spine shifting on product change (`F-13`).
- **Dependencies:** Batch 1.
- **Exact File & Symbol Changes:**
  - `geometry.py` *(new)* & `static/geometry.js` *(new)*:
    - Define identical pure functions:
      - `spine_width(book) -> float`: `max(0.0, book['coverWidth'] - 2 * book['width'])`.
      - `cover_zones(book)`: returns `back=(0, w)`, `spine=(w, cw - w)`, `front=(cw - w, cw)`.
      - `page_area(book, key, side)`: for `key == 'cover'`, `'left'` returns back cover `[0, w]`, `'right'` returns front cover `[cw - w, cw]`, `'both'` returns `[0, cw]`; for interior spreads, unchanged `[0, w]` / `[w, 2*w]` / `[0, 2*w]`.
      - `bled_box(box, sheet, bleed)` and `single_page_inner_bleed(box, side, fold_x, inner, allow_bleed)` (extends single-side items ending flush within `0.5 mm` of `fold_x` by `inner` mm for that page only; leaves spread-crossing items continuous; identifies strictly opposing-page items to exclude from the page's inner bleed).
      - `face_metrics(item, faces, book, key, bleed, aspect)`: transforms face corners through `rotation` into sheet space, clips visibility `seen` against **trimmed** sheet `[0, sheet_w] × [0, sheet_h]` (not bled box!), and computes `on_fold` against `[w - 1, w + 1]` (interior) or full cover spine `[w, cw - w]` (cover).
      - `text_zone_warnings(bounds, book, key, safe)`: checks **independently** (no `else if` suppression) for (a) outer-edge proximity `< safe - 0.1`, (b) interior fold/gutter safe-zone encroachment `[w - safe + 0.1, w + safe - 0.1]`, and (c) cover spine + safe-zone encroachment `[w - safe + 0.1, cw - w + safe - 0.1]`.
  - `pdf_writer.py` (`F-02`, `F-06`, `F-10`):
    - In `Sheets._views()` and `Sheets._draw()`: pass page side metadata (`'left'`, `'right'`, `'both'`, `'cover-front'`, `'cover-back'`, `'cover'`) into `_draw()`. When `inner > 0` on single-page views (including `cover-front`/`cover-back`), skip strictly opposing-side items/backgrounds and extend flush-to-fold/flush-to-spine items/backgrounds by `inner` mm using `geometry.single_page_inner_bleed()`.
    - Add helper `inspect_text(data, art=())` running `fitted(data, art)` (if `data.get('print')`) and measuring every text item through `_Text` (under `_lock`) to return `{page, item, unknown, overflows}` (comparing `laid.lines * LINE_HEIGHT * size > h * MM + 1` or max line width > `w * MM + 1`).
  - `resize.py` (`F-13`):
    - Update `fit()` for `key == 'cover'`: classify each item against `geometry.cover_zones(old)` (`back`, `spine`, `front`, or `wrap` if spanning across spine into both halves) and map piecewise into `geometry.cover_zones(new)`, preserving aspect-aware scaling and scaling cover backgrounds cleanly.
  - `server.py` (`F-10`, `F-13`):
    - In `change_product()` (line 516), set `'print': None` on the new Pixum product copy.
    - Add `GET /api/projects/{project}/preflight` returning Pango text checks (`unknown` glyphs and Pango overflow at actual `project.print` dimensions when set) alongside `fitted` target DPI warnings if `project.print` is set.
  - `static/draw.js`, `static/app.js`, `static/style.css` (`F-06`, `F-09`, `F-10`):
    - Import `static/geometry.js` into `draw.js` and `app.js`.
    - On `cover`, draw a subtle shaded `.spine` band from `width` to `coverWidth - width` (instead of a single 50% line), and draw safe-area dotted boxes inside `[safe, width - safe]` (back) and `[coverWidth - width + safe, coverWidth - safe]` (front).
    - Update `facesIn()`, `better()`, `onFold()`, and `problems()` to use `geometry.face_metrics()` (including `background.images` faces!) and `geometry.text_zone_warnings()`.
    - In `askExport()`, call `api('projects/${project.id}/preflight')` in parallel with `/light`, merge Pango unprintable-glyph/overflow warnings, and evaluate photo DPI using `project.print` target dimensions when set.
- **Data / Cache / Compatibility Impact:** Existing saved covers load unchanged (no auto-shift on open); the new `.spine` visual guide makes any prior spine overlap immediately visible.
- **New Automated Tests Required:**
  - `tests/geometry.test.mjs` + `test_geometry_parity.py`: Python-vs-JS parity tests for cover zones, inner bleed, trimmed rotated face visibility, cover spine fold detection, and text gutter/spine warnings.
  - `test_pdf_writer.py`: pixel tests for Photoweb & `own` (`inner=True`) verifying non-white inner bleed on Page 1, last page, contrasting Pages 2–3, spread-crossing item continuity, and `cover='ends'` centered front/back covers.
  - `test_resize.py`: cover spine expansion (10 mm → 30 mm) keeps back-cover and front-cover items off the spine.
  - `test_server.py`: `GET /api/projects/{id}/preflight` detects emojis (`unknown > 0`), Pango overflow, and larger `project.print` low-DPI before export; `change_product` resets `print` to `None`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  ```

---

### Batch 3 — Color Pipeline, EXIF Normalization, Noodle Resilience & Export Memory — ✅ Done
- **Goal & Findings Addressed:** Fix ICC profile corruption (`F-11`), EXIF portrait metadata & thumbnail-size overwrite (`F-08` deterministic part), 8-bit saturation clipping & `/light` gaps (`F-18`), Noodle retries & all-deleted `lost` blind spot (`F-16` deterministic part), export RAM spikes & unwarned JPG overflow (`F-19`), and large-viewBox SVG rejection (`F-21`).
- **Dependencies:** Batch 1 (can run in parallel with Batch 2, or sequentially after Batch 2).
- **Exact File & Symbol Changes:**
  - `exporter.py` (`F-11`, `F-19`):
    - Add `PRINT_CACHE_VER = 2`.
    - Update `printable(source, target_dir, stem, check=True)`:
      - When an image is upright JPEG/PNG *and* RGB/L *and* has no foreign ICC profile (`_is_plain_srgb`), keep fast untouched copy.
      - Otherwise (rotated, HEIC/WebP/TIFF/GIF, CMYK, or foreign ICC like Display P3 / AdobeRGB / Linear sRGB): `ImageOps.exif_transpose`, convert to sRGB via `ImageCms.profileToProfile` (handling `LA` by separating alpha while keeping `L` mode for grayscale ICC transform before converting to `RGB`), and save with embedded `sRGB` ICC profile (`icc_profile=SRGB_BYTES`). Never attach a CMYK/Grayscale ICC to an RGB JPEG.
    - Update `decorate()` stem usage and `workers()` memory budget (e.g., accept optional `per_worker_bytes=400e6` so `pdf_writer._jpg` can request `800e6` per worker).
  - `adjust.py` & `static/adjust.js` (`F-11`, `F-18`):
    - Fix `adjust._srgb()` for `LA` + Grayscale ICC (keep `L` until after `profileToProfile`, separate alpha cleanly).
    - Reorder adjustment stages identically in `adjust._adjusted()` and `static/adjust.js:filter()`:
      1. `tone_curve(a)` (`exposure`, `shadows`, `highlights`, `contrast`)
      2. `matrix(a)` (`saturation`, `bw`) — skipped when `not a['bw'] and not a['saturation']`
      3. `warmth_curves(a)` (`warmth`) — fused with `tone_curve` into a single LUT whenever step 2 is skipped!
    - Embed `SRGB_BYTES` in `adjust.apply()` JPEG/PNG output.
    - In `adjust.lost()` and `server.light()`: include adjusted artwork (read local `art/{id}.thumbnail.webp` instead of Noodle) and also report single-channel saturation clipping (or channel-max clipping threshold).
  - `pdf_writer.py` (`F-11`, `F-19`):
    - Fix `_srgb()` `LA` handling and tighten `_foreign()` so `"linear srgb"` / `"scrgb"` are NOT treated as standard gamma-2.2 sRGB.
    - Optimize `_pixels(image)` to single-step `bytearray(image.convert('RGBa').tobytes('raw', 'BGRa'))` (~60% less peak RAM than `split()`+`merge()`).
    - In `_draw_photo()`, call `surface.finish()` right after `paint_with_alpha` to free the pixel buffer immediately, and cap `_jpg()` threadpool to `exporter.workers(per_worker_bytes=800e6)`.
    - In `_jpg()`, if final JPEG at `quality=70` still exceeds `self.rules['limit']`, append a warning to `self.notes`.
  - `server.py` (`F-08`, `F-11`, `F-16`, `F-19`):
    - In `_facts(asset)`: if using raw `exifImageWidth`/`exifImageHeight` and `int(exif.get('orientation') or 1) in (5, 6, 7, 8)`, swap `w, h`.
    - In `albums()` and `photos()`: catch `ValueError` on `reply.json()` and raise `HTTPException(502, 'Noodle Gallery sent an unreadable answer')`.
    - In `check_photos()`: distinguish `404` or `found.get('isTrashed')` into an explicit `missing: list[str]` field, and track `unreachable: bool` on `502`/`429`/network errors; return `{'facts': facts, 'missing': missing, 'unreachable': unreachable}` (update `static/app.js:readPhotos()` to populate `lost = new Set(reply.missing)` when `!reply.unreachable`, fixing the all-deleted blind spot).
    - In `prepare()`: include `-v{exporter.PRINT_CACHE_VER}` in `prints/` stem; retry `kind == 'original'` up to 3 times with backoff (`0.5 s`, `1.5 s`) on transient `httpx.HTTPError` / `429` / `5xx` before falling back to `fullsize`/`preview`.
    - In `upload_art()` and `artwork.download()`: stream incoming bytes to a temp file on disk instead of buffering up to 100 MB in `bytearray`.
  - `static/draw.js` (`F-08`):
    - In `drawItem` `onload`, if `p.w` is null/missing, store fallback `naturalWidth / naturalHeight` in a transient in-memory `aspectCache` Map instead of overwriting `p.w`/`p.h` with thumbnail pixel dimensions.
    - Attach the same orientation-swap / aspect-detection `onload` handler to background image `<img>` elements in `drawSheet()`.
  - `svg.py` (`F-21`):
    - Parse root SVG `width`/`height`/`viewBox` using `defusedxml.ElementTree` to compute the scale factor directly (capping any fallback draft render via `output_width=LONG_SIDE`/`output_height=LONG_SIDE`), eliminating the uncapped multi-GB draft render.
- **Data / Cache / Compatibility Impact:**
  - `PRINT_CACHE_VER = 2` invalidates stale `prints/` files automatically on next export (old files swept on completion).
  - `/api/photos/check` response shape updates to `{facts, missing, unreachable}` (update `static/app.js` and `test_server.py` together).
  - Existing albums with `p.w`/`p.h` previously overwritten by thumbnail pixels will self-heal on next `checkPhotos()` from Noodle.
- **New Automated Tests Required:**
  - `test_adjust.py`: Python-vs-JS parity with reordered `tone → matrix → warmth`, high-saturation + negative-highlights test, Display P3 / AdobeRGB / CMYK-ICC / `LA`+Grayscale-ICC conversion tests.
  - `test_server.py`: EXIF orientation 6 swap in `_facts()`, `/original` transient 503 retry succeeds without falling back, `404` & `isTrashed` reported in `missing` even when 100% of photos are deleted, `PRINT_CACHE_VER` cache invalidation, `/light` includes artwork.
  - `test_pdf_writer.py`: `_pixels()` `'BGRa'` pixel accuracy, `_jpg()` limit-exceeded warning note, Linear-sRGB detected as foreign.
  - `test_artwork.py`: `width="25000" height="25000"` SVG succeeds cleanly under `RLIMIT_AS`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  ```

> ### STOP & VERIFY — Checkpoint 2 (Live Noodle Gallery Connection — `AUDIT.md` §5.2)
> Run §5.2 against your live Noodle Gallery instance. Capture and record:
> 1. Exact JSON payload of `GET /api/assets/{id}` and `GET /api/faces?id={id}` for an EXIF-6 portrait iPhone photo (confirm whether top-level `width`/`height` is raw or rotated and whether face boxes are upright).
> 2. Exact headers/bytes of `GET /api/assets/{id}/original?edited=true` vs `/thumbnail?edited=true` for an in-Noodle edited photo, plus whether `updatedAt` or `thumbhash` changes after editing in Noodle.
> 3. Confirm `Fill empty pages` places unviewed portrait photos into portrait frames with faces intact, and confirm a 1-photo album with a deleted/trashed photo warns in preflight.
> *(Any divergence feeds directly into Batch 7.)*

---

### Batch 4 — Export Format Compliance (PDF Boxes & Defensive `.mcfx` Hardening) — ✅ Done
- **Goal & Findings Addressed:** Add `/TrimBox`, `/BleedBox`, and sRGB `/OutputIntents` to all PDF exports (`F-12` deterministic part), and ship provably safe `.mcfx` fixes (`F-07` & `F-20` deterministic parts).
- **Dependencies:** Batch 2 (requires unified bleed/trim boxes from `Sheets._views`).
- **Exact File & Symbol Changes:**
  - `pdf_boxes.py` *(new, ~80 LOC pure Python)* (`F-12`):
    - Implement `add_print_boxes(pdf_path: Path, page_boxes: list[tuple[tuple, tuple]], srgb_icc: bytes)` that reads the Cairo PDF 1.4 file, validates classic `xref`/`trailer`, locates each `/Type /Page` object and `/Type /Catalog` object, and appends a valid PDF incremental update adding:
      - `/TrimBox [ x0 y0 x1 y1 ]` and `/BleedBox [ 0 0 W H ]` (in PDF points, origin bottom-left) on every page.
      - `/OutputIntents [ << /Type /OutputIntent /S /GTS_PDFX /OutputConditionIdentifier (sRGB IEC61966-2.1) /DestOutputProfile <icc_obj> 0 R >> ]` on the Catalog with a `FlateDecode`-compressed sRGB ICC stream.
  - `pdf_writer.py` (`F-12`):
    - In `Sheets._pdf(path, views)`, compute each view's exact `TrimBox` (accounting for asymmetric inner vs outer bleed on single-page views!) and call `pdf_boxes.add_print_boxes()` after `surface.finish()`.
  - `mcfx_writer.py` & `static/draw.js` (`F-07`, `F-20`):
    - Clamp corner `radius` to `min(width, height) / 2` in `Album._decorate()` (line 150).
    - Strip single trailing `\n` (`text = text.removesuffix('\n')`) in `Album.add_text()` (line 205) to match CSS and Pango.
    - Use explicit column names `INSERT INTO Files (Filename, Data, LastModified) VALUES (?, ?, ?)` (line 279).
    - Update `LastModified` when updating `data.mcf`: `UPDATE Files SET Data=?, LastModified=? WHERE Filename='data.mcf'` (line 269).
    - When `self.clear` is True, instead of wiping every non-whitelisted row in `Files`, record image filenames referenced by removed `<image>` elements (plus `data.mcf~`) and delete only those rows, preserving any unknown Fotowelt metadata blobs.
    - In `static/draw.js:68`, when `album().print` is null (Pixum mode), set `fontFamily: "${i.font}", "${PRINTED[i.font] || 'Liberation Sans'}", sans-serif` so Linux/macOS/mobile browsers fall back to metric-compatible bundled print fonts rather than generic `sans-serif`.
- **Data / Cache / Compatibility Impact:** None on `/data`; exported PDFs and `.mcfx` files remain backward-compatible with all viewers.
- **New Automated Tests Required:**
  - `test_pdf_writer.py`: verify `/TrimBox`, `/BleedBox`, `/OutputIntents`, and incremental `xref` byte offsets on Flexilivre, Saal, WhiteWall, Blurb, Photoweb-style PDF (`own`), and separate `-cover.pdf` (plus `pdfinfo -box` if installed).
  - `test_mcfx_writer.py`: verify clamped corner `length <= min(w,h)*5`, trailing `\n` does not emit extra `<p>`, extra column in `Files` succeeds, `data.mcf` `LastModified` updates, and unknown metadata row in `Files` survives `clear=True`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  ```

> ### STOP & VERIFY — Checkpoint 3 (Pixum Fotowelt `.mcfx` & External Print-Shop Dry Runs — `AUDIT.md` §5.3 & §5.4)
> Execute §5.3 and §5.4 and capture:
> 1. **Pixum Fotowelt:** Open the 1-spread + cover test `.mcfx` in live Fotowelt. Record whether `gap="10"` causes a 1 mm border gap (fix to `gap="0"` if so), whether `shadowAngle="135"` matches editor bottom-right, whether rotated cutouts align, whether Qt6 reads `textFormat` weights `50`/`75`, whether `line-height: 100%` causes text clipping, and inspect a softcover/booklet template's `pagenr=0` XML type.
> 2. **External Shops:** Run `pdfinfo -box` + `pdffonts` locally; dry-run upload interior + cover PDFs to Saal Digital (check 14 vs 13 spreads), WhiteWall, Blurb (check `/TrimBox` & OutputIntent acceptance), and Flexilivre (check `bleed=0` & 4-page multiple); inspect Photoweb/Photobox JPGs for zero inner white stripes and centered covers.
> *(Capture exact deltas to apply in Batch 7.)*

---

### Batch 5 — Frontend Cross-Browser, Touch, Large-Book Perf & UX Polish — ✅ Done
- **Goal & Findings Addressed:** Fix cross-browser & touch traps (`F-17` deterministic part), large-book DOM/network/autosave bottlenecks (`F-22`), minor typography/preflight polish (`F-25`), and artwork deletion / `#conflict` / clipboard / `.mcfx` path hygiene (`F-26` non-logging parts).
- **Dependencies:** Batch 2 (uses `static/geometry.js` and updated `#canvas`/`problems()`).
- **Exact File & Symbol Changes:**
  - `Dockerfile` (`F-17`):
    - Add `/etc/fonts/conf.d/99-comic-relief-oblique.conf` synthesizing oblique matrix for `Comic Relief` when `slant >= italic` is requested, and run `fc-cache -f`.
  - `pdf_writer.py` (`F-25`):
    - Use `pango_layout_set_alignment()` (adding the 1-line CFFI declaration) in `_Text` so Pango hangs trailing wrap spaces naturally on centered/right-aligned lines instead of manual `room * align` shifts.
  - `mcfx_writer.py` (`F-26`):
    - Line 249: write `id=f'safecontainer:/{name}'` (or `file:///{name}`) in `fotoRelationships` instead of leaking internal `/data/projects/.../prints/...` server paths.
  - `server.py` (`F-26`):
    - Add `DELETE /api/projects/{project}/art/{key}` (guarded by `_project_lock`): refuse with `409` if `key` is referenced in `pictures(load(folder))`, otherwise remove `art/{key}.*`.
  - `static/adjust.js` (`F-17`, `F-22`):
    - Add `edgeMode: 'duplicate'` on `feGaussianBlur` (line 53).
    - Replace nuclear `tidy()` clear-all (which wipes filters still referenced by `#strip`) with an LRU eviction that only removes filter IDs not currently referenced by any `<img>` in the DOM (or uses a separate fixed ID for the active drag preview).
  - `static/draw.js` (`F-22`):
    - Set `loading: size === 'thumbnail' ? 'lazy' : 'eager'` on `<img>` elements in `drawItem()` and `drawSheet()`.
  - `static/style.css` (`F-17`):
    - Add `touch-action: none` to `.ruler` and `.own`, and `isolation: isolate` to `.item .clip`.
  - `static/app.js` (`F-17`, `F-22`, `F-25`, `F-26`):
    - Guard `controls()` (line 1167): `(n.checkVisibility ? n.checkVisibility() : n.offsetParent !== null)`.
    - Use `event.currentTarget.setPointerCapture?.(id)` in `track()` (line 430).
    - Add an explicit **"Crop / pan photo"** toggle button in `itemPanel()` for touch devices (so cropping doesn't require `dblclick`), and add **"Move left" / "Move right"** (or pointer-based drag) controls in `#overview` for touch devices.
    - Add a **Delete** button for unused artwork in the Artwork tray (`DELETE /api/projects/{id}/art/{key}`).
    - In `drawStrip()`: update only changed spread nodes in place (keyed by spread key with per-spread dirty version counters instead of `JSON.stringify` over the entire book + `replaceChildren` on every `commit()`).
    - Throttle `visibilitychange` `checkPhotos()` (line 299) to at most once every 5 minutes.
    - Remove `touch()` from passive `resized` (`app.js:15`) and `readPhotos` (`app.js:223`) callbacks so merely opening/viewing an album never bumps `rev` or causes spurious 409 conflicts in another tab; persist updated `p.w`/`p.h` naturally on the user's next real edit.
    - Clear `wheelTimer` inside `travel()` and `show()` so a pending zoom commit cannot fire after Undo or page switch.
    - Reuse a single offscreen measurement node inside `overflows()` to avoid repeated append/remove reflows during preflight.
    - Call `loadFonts()` when opening an album with `project.print` set and before `caption()` / `fillPages()` sizing (`F-25`).
    - Update `itemPanel()` line 1015 hint conditionally when `project.print` is set, and include `background.images` in `problems()` duplicate-photo tracking (`F-25`).
    - Add `$('conflict').addEventListener('cancel', (e) => e.preventDefault())` so Escape cannot dismiss the conflict modal unresolved (`F-26`).
    - Update `#link-copy` (line 792) to prefer `navigator.clipboard?.writeText()` with `input.setSelectionRange(0, 99999)` + `execCommand('copy')` fallback (`F-26`).
- **Data / Cache / Compatibility Impact:** None; fully compatible with existing Undo/Redo (`state()` unchanged) and optimistic locking (`rev`/`by`).
- **New Automated Tests Required:**
  - `test_pdf_writer.py`: `test_comic_relief_italic_renders_slanted`, `test_centered_multiline_trailing_space_alignment`.
  - `test_mcfx_writer.py`: `test_foto_relationships_omits_server_paths`.
  - `test_server.py`: `test_delete_artwork_checks_usage`.
  - `tests/geometry.test.mjs`: duplicate background-image preflight detection + static assertions verifying `checkVisibility` fallback, `loading: 'lazy'`, and `edgeMode: 'duplicate'`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  docker build -t noodle-pixum:batch5 .
  ```

> ### STOP & VERIFY — Checkpoint 4 (Cross-Browser & Mobile Pass — `AUDIT.md` §5.5)
> Run §5.5 on **macOS Safari**, **Firefox**, **iOS Safari**, and **Android Chrome**. Capture:
> 1. Whether WebKit renders adjusted rotated rounded photos sharply (Retina) with intact clipping and zero edge halos.
> 2. Whether iOS Safari's file picker allows selecting `.mcfx` with `accept=".mcfx"` (if greyed out, record for removal in Batch 7).
> 3. Confirm touch crop button, guide dragging, `#overview` spread reordering, `#link-copy`, and `/share/` viewer work smoothly on phones/tablets.

---

### Batch 6 — Lifecycle Integrity, Backup Validation & Docker/Ops Hardening — ✅ Done
- **Goal & Findings Addressed:** Harden backup schema & binary artwork validation, `go_back` completeness, and redirect safety (`F-23`), add container healthcheck, crash temp cleanup, graceful lifespan, and `--workers 1` enforcement (`F-24`), and redact share secrets from Uvicorn access logs (`F-26` logging part).
- **Dependencies:** Batch 1 (`safekeeping.write` and locks).
- **Exact File & Symbol Changes:**
  - `safekeeping.py` (`F-23`):
    - Add `SCHEMA_VERSION = 1`.
    - Add `'print'` to `DESIGN` (`('name', 'photos', 'adjust', 'guides', 'styles', 'print', 'spreads')`).
    - In `remember(folder, data, always=False)`: if `versions/{ts}.json` already exists, increment `ts` by 1 until unused (preventing same-second overwrite on rapid rollbacks).
  - `server.py` (`F-23`, `F-24`, `F-26`):
    - Stamp `'schemaVersion': safekeeping.SCHEMA_VERSION` in `create()`, `save()`, and `adopt()` (accepting missing `schemaVersion` as `1` for backward compatibility, rejecting unknown future versions `> SCHEMA_VERSION` with `400`).
    - In `adopt()`: validate every `art/*.jpg`, `art/*.png`, and `art/*.webp` file by opening and calling `image.verify()` via Pillow (raising `ValueError` on corrupt/spoofed binary artwork).
    - Add FastAPI `lifespan(app)` context manager:
      - On startup: sweep any orphaned `DATA / 'restore-*'` and `DATA / 'projects/*/work-*'` and `DATA / 'projects/*/export.mcfx.part*'` directories/files left by prior crashes/OOM kills.
      - On shutdown: `await noodle.aclose()` and `await artwork.web.aclose()`.
    - Add `GET /healthz` returning `{'ok': True}` and whitelist `/healthz` in `PUBLIC` regex (`server.py:50`) so Docker/reverse-proxy probes work when `APP_PASSWORD` is set.
    - Add a `logging.Filter` on `uvicorn.access` that replaces `/share/<uuid>/<secret>/` with `/share/<uuid>/[redacted]/` before log emission.
  - `artwork.py` (`F-23`):
    - Line 155: guard `location = reply.headers.get('location')`; if missing, raise `HTTPException(502, 'The image site sent an incomplete redirect')`.
  - `Dockerfile` & `docker-compose.yml` (`F-24`):
    - Add `HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/healthz')"` to `Dockerfile`.
    - Make `--workers 1` explicit in `Dockerfile` `CMD` with a comment explaining process-local state (`jobs`, locks, caches).
    - Document UID 1000 bind-mount permissions in `docker-compose.yml`.
- **Data / Cache / Compatibility Impact:** Older backups and `project.json` files without `schemaVersion` default seamlessly to `schemaVersion = 1`. Startup cleanup only removes transient `work-*`, `restore-*`, and `export.mcfx.part*` files, never touching user albums or `prints/` cache.
- **New Automated Tests Required:**
  - `test_server.py`: `test_backup_schema_version_and_corrupt_art_rejection`, `test_go_back_restores_print_and_handles_same_second`, `test_lifespan_cleans_orphaned_temp_dirs`, `test_healthz_accessible_with_password`, `test_access_log_redacts_share_token`.
  - `test_artwork.py`: `test_redirect_without_location_returns_502`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  docker build -t noodle-pixum:batch6 .
  docker run -d --name np-health -e APP_PASSWORD=secret -p 18095:8095 noodle-pixum:batch6
  sleep 3 && curl -fsS http://127.0.0.1:18095/healthz && docker rm -f np-health
  ```

---

### Batch 7 — Runtime-Gated Calibration & Final Parity Pass
- **Goal & Findings Addressed:** Close all 6 runtime-gated findings (`F-07`, `F-08`, `F-12`, `F-16`, `F-17`, `F-20`) using concrete evidence captured during Checkpoints 2, 3, and 4.
- **Dependencies:** **MUST NOT START** until Checkpoints 2, 3, and 4 have all been executed and their observations recorded.
- **Exact File & Symbol Changes (Conditional on Checkpoint Evidence):**
  - `mcfx_writer.py` (`F-07`, `F-20` — driven by Checkpoint 3):
    - Update `border` `gap='10'` → `'0'` (if Fotowelt showed a 1 mm gap), adjust `shadowAngle`/`shadowIntensity`/`shadowBlurNew` and `textFormat` Qt6 weight (`400`/`700` vs `50`/`75`) or `lineHeight` to match live Fotowelt screenshots.
    - If booklet/softcover templates use a different `pagenr="0"` page type, broaden `_left_page(0)` and `page_size(1)` accordingly.
  - `server.py` (`F-08`, `F-16` — driven by Checkpoint 2):
    - Align `_facts()` with Noodle's actual `width`/`height` orientation behavior and add `checksum`/`fileModifiedAt` to `_facts()['version']` if Noodle edits don't update `updatedAt`/`thumbhash`.
    - Adjust `/original?edited=true` or `/faces` coordinate handling if Noodle's edited originals or face boxes require extra parameters/transforms.
  - `shops.py` & `pdf_writer.py` (`F-12` — driven by Checkpoint 3):
    - Update Saal Digital spread handling (13 spreads vs 14 spreads / single first+last page) and Flexilivre `bleed`/`step: 4` rules per live uploader dry-run feedback.
    - Only if WhiteWall/Blurb preflight rejects the pure-Python PDF 1.4 incremental update, swap `pdf_boxes.py` to `pikepdf` PDF/X-4 output.
  - `static/index.html`, `static/adjust.js`, `static/style.css` (`F-17` — driven by Checkpoint 4):
    - Remove `accept=".mcfx"` from `#create`/`#changing` inputs if iOS Safari greys out `.mcfx` files; apply any Safari-specific SVG filter fallback (e.g., CSS `filter` approximation or explicit Retina filter resolution) if WebKit blurs filtered photos.
- **Data / Cache / Compatibility Impact:** If Noodle cache-version or ICC/PDF rules change in Batch 7, bump `PRINT_CACHE_VER` (e.g., `2` → `3`).
- **New Automated Tests Required:** Lock every empirically confirmed constant/behavior from Checkpoints 2–4 into regression assertions in `test_mcfx_writer.py`, `test_pdf_writer.py`, and `test_server.py`.
- **Verification Gate:**
  ```bash
  pytest -v -rs
  node --test tests/*.test.mjs
  docker compose build --no-cache
  # Re-verify modified export in Pixum Fotowelt / target print shop preview before placing paid order.
  ```

---

## 4. Runtime Verification Checkpoints (Human-in-the-Loop Gates)

```text
Batch 0 (Tests) ─► Batch 1 (P0/Sec/Fonts) ─► [Checkpoint 1: Docker & Fonts]
                                                      │
                   ┌──────────────────────────────────┴───────────────────────────────┐
                   ▼                                                                  ▼
        Batch 2 (Unified Geometry)                                    Batch 3 (Color/EXIF/Noodle/RAM)
                   │                                                                  │
                   ▼                                                       [Checkpoint 2: Live Noodle]
        Batch 4 (PDF Boxes & .mcfx)                                                   │
                   │                                                                  │
        [Checkpoint 3: Fotowelt & Print Shops]                                        │
                   │                                                                  │
                   ▼                                                                  │
        Batch 5 (Cross-Browser/Touch/Perf) ─► [Checkpoint 4: Safari/FF/Mobile]        │
                   │                                                                  │
                   ▼                                                                  │
        Batch 6 (Lifecycle & Docker Ops)                                              │
                   └──────────────────────────────────┬───────────────────────────────┘
                                                      ▼
                                        Batch 7 (Runtime-Gated Final Calibration)
```

| Checkpoint | Placed After | Reference Checklist | Data to Capture | Feeds Into |
|---|---|---|---|---|
| **Checkpoint 1** | Batch 1 | `AUDIT.md` §5.1 | `fc-list` output in container; rendered PNG from `svg.py` with `<text>`; Pillow codec check; post-kill `project.json` integrity | Confirms `F-05` & `F-03` before print/geometry work |
| **Checkpoint 2** | Batch 3 | `AUDIT.md` §5.2 | Live Noodle JSON for EXIF-6 portrait (`/assets/{id}` & `/faces`), `/original?edited=true` vs `/thumbnail?edited=true`, `updatedAt`/`thumbhash` diff after edit, RAW fallback, deleted/trashed photo preflight | Batch 7 (`F-08`, `F-16`) |
| **Checkpoint 3** | Batch 4 | `AUDIT.md` §5.3 & §5.4 | Live Pixum Fotowelt screenshots (bleed, `gap="10"`, rotated shadows, corners, multi-line text, booklet template XML); `pdfinfo -box`/`pdffonts`; live dry-run uploader results from Saal, WhiteWall, Blurb, Flexilivre, Photoweb | Batch 7 (`F-07`, `F-12`, `F-20`) |
| **Checkpoint 4** | Batch 5 | `AUDIT.md` §5.5 | Safari/iOS WebKit screenshots of adjusted rotated rounded photos, `.mcfx` file-picker behavior on iOS, Firefox & mobile touch checklist pass/fail notes | Batch 7 (`F-17`) |
