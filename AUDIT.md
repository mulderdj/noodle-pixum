# Noodle Pixum — Read-Only Architectural, Print-Fidelity, Security & Operational Audit

**Audit Scope:** State of `main` at `40fe31f` (PR #11 / `d8a1f18`, superseding the earlier `b4ada73` audit in commit `dbcd0f4`). Full read-only inspection of `mulderdj/noodle-pixum` (~7.3k LOC across backend Python, frontend vanilla JS/CSS/HTML, tests, and Docker config). No code was changed during the audit.

---

## 1. Executive Summary

### Architecture Overview
Noodle Pixum is a lean, single-process, self-hosted photo book designer for **Noodle Gallery** (an Immich fork) that exports to **Pixum/CEWE Fotowelt (`.mcfx`)**, **PDF** (Flexilivre, Saal Digital, WhiteWall, Blurb, custom printers), and **per-page JPG ZIPs** (Photobox/Albelli, Photoweb, custom printers).

```text
Browser (static/index.html, app.js, draw.js, adjust.js, layouts.js, view.js)
   │  HTTP Basic Auth (editor) / 192-bit URL token (read-only /share/)
   ▼
FastAPI + Uvicorn single process (server.py)
   ├── Noodle Gallery HTTP API (httpx) ──► thumbnails, metadata, faces, originals
   ├── External Artwork (artwork.py)   ──► Wikimedia Commons / Openverse + svg.py subprocess
   ├── Persistence (safekeeping.py)    ──► /data/projects/<uuid>/{project.json, template.mcfx,
   │                                       art/, versions/, prints/, comments.json, share.json}
   │                                       /data/trash/<uuid>/, /data/layouts.json
   └── Export Pipeline (exporter.py, adjust.py, resize.py)
          ├── Pixum .mcfx  ──► mcfx_writer.py (SQLite + lxml data.mcf)
          └── PDF / JPG    ──► pdf_writer.py (cairocffi + CFFI libpangocairo + Pillow)
```

### Readiness Assessment for a First Paid Print Order
**Not ready yet without targeted fixes — especially for external print shops (JPG/PDF) and books with borders, SVGs, or rotated/portrait phone photos.**

- **Pixum `.mcfx` path:** Closest to usable because the user opens the `.mcfx` inside Pixum Fotowelt for final visual inspection and ordering. However, Fotowelt-specific XML attributes (`border gap="10"`, `shadowAngle="135"`, `line-height: 100%`, trailing newlines, SQLite row stripping) have **never been verified in live Pixum Fotowelt**, and portrait EXIF orientation, face-bleed clipping, and missing persistence `fsync` pose real print/data risks.
- **External PDF & JPG path:** **Do not order yet.** Multi-page JPG exports with text can crash in C (`Pango` called unsynchronized across worker threads), `inner=True` shops (Photoweb, default custom printer) emit **guaranteed white stripes** on Page 1 and the last page, `cover='ends'` shops (Flexilivre, Photobox, Photoweb) silently crop/shift cover artwork by half the spine width, PDFs emit no `/TrimBox`/`/BleedBox`, and SVG artwork with `<text>` renders blank/tofu in Docker.

### Top 5 Risks
1. **Guaranteed white inner bleed edges & cover spine cropping on external print shops ([`F-02`](#f-02-innertrue-bleed-produces-guaranteed-white-stripes-on-page-1-last-page-and-mismatched-facing-pages), [`F-06`](#f-06-coverends-exports-silently-crop-and-offset-frontback-covers-by-half-the-spine-width)):** Photoweb/custom exports (`inner=True`) leave 1.5–3 mm white stripes on Page 1, the last page, and mismatched facing spreads; Flexilivre/Photobox/Photoweb (`cover='ends'`) silently slice half the spine off front/back cover items placed via editor layout tools.
2. **Multi-threaded PangoCairo crash during JPG exports ([`F-01`](#f-01-unsynchronized-multi-threaded-pangocairo-calls-during-jpg-export)):** [`Sheets.save`](pdf_writer.py#L460-L465) invokes non-thread-safe Pango/Fontconfig concurrently across up to 8 `ThreadPoolExecutor` workers when rendering JPG pages containing text, risking `SIGSEGV` or corrupted glyphs.
3. **Broken SVG `<text>` artwork in Docker ([`F-05`](#f-05-zero-system-fonts-in-docker-and-missing-font-registration-in-svgpy-break-svg-text-artwork)):** [`Dockerfile`](Dockerfile#L2) installs zero system fonts (`--no-install-recommends`) and the isolated [`svg.py`](svg.py#L15-L24) subprocess never registers `static/fonts/print/`, causing any uploaded/Wikimedia SVG containing text to rasterize as empty/tofu boxes.
4. **Silent face/portrait mis-cropping & unverified Noodle/Fotowelt parity ([`F-07`](#f-07-pixum-mcfx-visual-and-text-parity-mismatches-border-gap10-shadow-corners-line-height-trailing-n-runtime-verification-required), [`F-08`](#f-08-noodle-metadata-ignores-exif-orientation-breaking-autofill-suggest-and-preflight-dpiface-crop-confirmed--runtime-required), [`F-09`](#f-09-face-preflight-counts-cut-off-bleed-zones-as-visible-and-skips-rotated-photos-and-cover-spine-width)):** Faces in the 10 mm cover wrap or 3 mm trim bleed pass preflight silently; rotated photos skip fold checks; EXIF-rotated portraits use swapped dimensions during `autofill`/preflight before DOM `onload`; Pixum `.mcfx` borders emit `gap="10"` (1 mm gap).
5. **Data corruption / disk-fill DoS on persistence and backups ([`F-03`](#f-03-non-fsynced-writes-and-shared-part-race-conditions-across-syncasync-endpoints), [`F-04`](#f-04-unbounded-upload-and-multi-file-zip-bomb-on-backup-restore)):** [`safekeeping.write`](safekeeping.py#L23-L26) omits `fsync` and uses a fixed `.part` filename shared across sync threadpool and async event-loop endpoints, while `POST /api/backup` has no upload size cap and no total extracted size cap.

---

## 2. Findings Summary Table

| ID | Severity | Area | Title | Location(s) | Verification Status |
|---|---|---|---|---|---|
| **F-01** | **P0** | Export / Crash | Unsynchronized multi-threaded PangoCairo calls during JPG export | [`pdf_writer.py:460-465`](pdf_writer.py#L460-L465), [`pdf_writer.py:89-139`](pdf_writer.py#L89-L139) | Confirmed |
| **F-02** | **P0** | Print / Bleed | `inner=True` bleed creates white stripes on Page 1, last page & mismatched facing pages | [`pdf_writer.py:286-314`](pdf_writer.py#L286-L314), [`exporter.py:145-156`](exporter.py#L145-L156) | Confirmed |
| **F-03** | **P0** | Persistence | Non-fsynced writes & shared `.part` race conditions across sync/async handlers | [`safekeeping.py:23-26`](safekeeping.py#L23-L26), [`server.py:526,673,1012`](server.py#L526), [`artwork.py:215`](artwork.py#L215) | Confirmed |
| **F-04** | **P0** | Security / DoS | Unbounded upload & multi-file zip bomb on `POST /api/backup` | [`server.py:673-681`](server.py#L673-L681), [`safekeeping.py:97-112`](safekeeping.py#L97-L112) | Confirmed |
| **F-05** | **P0** | Docker / SVG | Zero system fonts in Docker & unregistered fonts in `svg.py` break SVG `<text>` | [`Dockerfile:2`](Dockerfile#L2), [`svg.py:15-24`](svg.py#L15-L24) | Confirmed |
| **F-06** | **P1** | Cover Geometry | `cover='ends'` silently crops/shifts front & back covers by half the spine width; no spine guide | [`pdf_writer.py:294-296,312-313`](pdf_writer.py#L294-L296), [`static/draw.js:28-31`](static/draw.js#L28-L31), [`static/app.js:318-324`](static/app.js#L318-L324) | Confirmed |
| **F-07** | **P1** | Pixum `.mcfx` | `.mcfx` border `gap="10"`, shadow angle/origin, unclamped radius, Qt line-height & trailing `\n` | [`mcfx_writer.py:139-151,200-222`](mcfx_writer.py#L139-L151), [`static/draw.js:68,77-79`](static/draw.js#L68) | Runtime Required |
| **F-08** | **P1** | Noodle / EXIF | `_facts()` ignores EXIF orientation; `onload` overwrites missing dimensions with preview size | [`server.py:281-287`](server.py#L281-L287), [`static/draw.js:86-94,111-112`](static/draw.js#L86-L94) | Confirmed / Runtime Required |
| **F-09** | **P1** | Preflight / Faces | `facesIn()` counts cut-off bleed as visible; `onFold()` skips rotated photos & full cover spine | [`static/app.js:235-254,1385-1388`](static/app.js#L235-L254) | Confirmed |
| **F-10** | **P1** | Preflight / Text | Preflight DPI/overflow ignore `project.print` size, inner fold safe zone & Pango unknown glyphs | [`static/app.js:1359-1403`](static/app.js#L1359-L1403), [`pdf_writer.py:276-277`](pdf_writer.py#L276-L277) | Confirmed |
| **F-11** | **P1** | Color / ICC | `printable()` attaches CMYK/Grayscale ICC to RGB JPEG; `adjust._srgb` fails on `LA`+Gray ICC | [`exporter.py:55-62`](exporter.py#L55-L62), [`adjust.py:48-61`](adjust.py#L48-L61), [`pdf_writer.py:177-199`](pdf_writer.py#L177-L199) | Confirmed |
| **F-12** | **P1** | PDF Compliance | PDFs lack `/TrimBox`, `/BleedBox`, ICC/OutputIntent; Saal 14-spread & Flexilivre 0-bleed unverified | [`pdf_writer.py:297-301,414-423`](pdf_writer.py#L297-L301), [`shops.py:12-35`](shops.py#L12-L35) | Confirmed / Runtime Required |
| **F-13** | **P1** | Product Migration | Spine width change shifts cover items onto spine; `change_product` copies stale `print` config | [`resize.py:57-65`](resize.py#L57-L65), [`pdf_writer.py:224-236`](pdf_writer.py#L224-L236), [`server.py:516-518`](server.py#L516-L518) | Confirmed |
| **F-14** | **P1** | Security | DNS rebinding TOCTOU in SSRF check; reverse-proxy `LISTEN` auth bypass; no brute-force limit | [`artwork.py:133-169`](artwork.py#L133-L169), [`server.py:226-245`](server.py#L226-L245) | Confirmed |
| **F-15** | **P1** | Security / Deps | Pinned `pillow==13.0.0` (CVE-2026-137940); uploaded `.mcfx` SQLite triggers/views not rejected | [`requirements.txt:8`](requirements.txt#L8), [`mcfx_writer.py:49-50,260-281`](mcfx_writer.py#L49-L50) | Confirmed |
| **F-16** | **P1** | Noodle / Cache | No retries on `/original` (silent low-res fallback); all-deleted `lost` blind spot; `?edited=true` unverified | [`server.py:284,324-326,904-933`](server.py#L284), [`static/app.js:212`](static/app.js#L212) | Confirmed / Runtime Required |
| **F-17** | **P1** | Cross-Browser / Fonts | `Comic Relief` lacks Italic TTF; Safari <17.4 `checkVisibility()` crash; WebKit SVG filter & touch traps | [`static/style.css:35-36`](static/style.css#L35-L36), [`static/app.js:328,812-821,1167`](static/app.js#L1167), [`static/adjust.js:40-60`](static/adjust.js#L40-L60) | Confirmed / Runtime Required |
| **F-18** | **P2** | Color / Adjustments | 8-bit matrix before tone LUT risks clipping/banding; `adjust.lost` skips crop, artwork & single-channel clip | [`adjust.py:64-83`](adjust.py#L64-L83), [`server.py:866-893`](server.py#L866-L893) | Confirmed |
| **F-19** | **P2** | Export Memory | `_surface()` allocates full RGBA for passthrough JPEGs; `workers()` under-budgets `_pixels()`; unwarned JPG overflow | [`pdf_writer.py:157-161,333-342,438-444`](pdf_writer.py#L157-L161), [`exporter.py:21-38`](exporter.py#L21-L38), [`artwork.py:161-166`](artwork.py#L161-L166) | Confirmed |
| **F-20** | **P2** | Pixum `.mcfx` | Fragile SQLite `INSERT`, row deletion whitelist, missing `data.mcf` `LastModified`, `emptypage` assumption | [`mcfx_writer.py:108-111,267-280`](mcfx_writer.py#L108-L111) | Runtime Required |
| **F-21** | **P2** | SVG Pipeline | `svg.py` uncapped draft render rejects valid large-viewBox SVGs under 2 GB `RLIMIT_AS` | [`svg.py:21-24`](svg.py#L21-L24) | Confirmed |
| **F-22** | **P2** | Frontend Perf & State | `drawStrip()` full serialization & missing lazy load; `tidy()` mid-drag break; N+1 `visibilitychange`; save-on-open 409 | [`static/app.js:15,223,299,313,566,809-825,1136-1155`](static/app.js#L1136-L1155), [`static/draw.js:84,111`](static/draw.js#L84) | Confirmed |
| **F-23** | **P2** | Lifecycle / Backup | No backup schema version or `art/*` binary validation; `go_back` omits `print` & collides same-second; redirect `KeyError` | [`safekeeping.py:12,41`](safekeeping.py#L12), [`server.py:579-581,630-653`](server.py#L630-L653), [`artwork.py:155`](artwork.py#L155) | Confirmed |
| **F-24** | **P2** | Docker / Ops | No `HEALTHCHECK`/`/healthz`, no startup cleanup of crashed `work-*`/`restore-*`, single-worker undocumented, no lifespan | [`Dockerfile:8-12`](Dockerfile#L8-L12), [`server.py:48,936-942`](server.py#L936-L942) | Confirmed |
| **F-25** | **P3** | Typography / UX | Pango trailing-space alignment; `caption()`/`fillPages()` pre-font sizing; Fotowelt hint in PDF mode; background dupes | [`pdf_writer.py:134-136`](pdf_writer.py#L134-L136), [`static/app.js:276,692,1015,1390-1393`](static/app.js#L1015) | Confirmed |
| **F-26** | **P3** | Privacy / Hygiene | Share tokens in Uvicorn logs; `.mcfx` leaks `/data/...` paths; no artwork deletion; `#conflict` Escape; `execCommand('copy')` | [`Dockerfile:12`](Dockerfile#L12), [`mcfx_writer.py:249`](mcfx_writer.py#L249), [`static/app.js:171,792-795`](static/app.js#L792-L795) | Confirmed |

---

## 3. Detailed Findings

### P0 — Blockers

#### F-01: Unsynchronized multi-threaded PangoCairo calls during JPG export
- **Location:** [`Sheets.save`](pdf_writer.py#L460-L465), [`Sheets._jpg`](pdf_writer.py#L425-L444), [`_Text`](pdf_writer.py#L89-L139)
- **Issue:** When exporting per-page JPGs (Photobox/Albelli, Photoweb, or custom JPG), `Sheets.save` maps `self._jpg` across `ThreadPoolExecutor(self.workers)` (up to 8 threads). Inside `_jpg` -> `_draw` -> `_draw_text` -> `_Text`, multiple threads call `pango_cairo_create_layout`, `pango_context_get_metrics`, and `pango_cairo_show_layout_line` concurrently on the shared default `PangoCairoFontMap` / Fontconfig / FreeType structures without any lock. Pango is explicitly not thread-safe. [`test_pdf_writer.py:138-151`](test_pdf_writer.py#L138-L151) missed this because it only placed text on a single spread.
- **Failure Mode:** Random `SIGSEGV` crashes killing the entire Uvicorn server, heap corruption, or garbled/missing text on printed JPG pages of multi-page books containing captions or titles.
- **Recommended Fix:** Guard all Pango layout/drawing operations (`_Text.__init__`, `_Text.draw`, `_Text.__exit__`) with `_lock` (a `threading.RLock`), or render text layers serially while keeping Pillow/Cairo rasterization parallel.

#### F-02: `inner=True` bleed produces guaranteed white stripes on Page 1, last page, and mismatched facing pages
- **Location:** [`Sheets._views`](pdf_writer.py#L286-L314), [`_bled`](exporter.py#L145-L156), [`build`](exporter.py#L189-L212)
- **Issue:** `_bled()` only extends items/backgrounds past the *outer* edges of the 2-page spread (`x <= 0.5` -> `-bleed`, `x + w >= 2*page_width - 0.5` -> `2*page_width + bleed`). It never extends past the interior fold (`x = page_width`). However, when `goal['inner']` is `True` (Photoweb `bleed=1.5` and default "Another printer" `bleed=3` in [`shops.py:42-51`](shops.py#L42-L51)), `Sheets._views()` shifts the cropped rectangle `inner` mm *across* the center fold:
  - **Page 1 (`key='0'`, right half `[w, 2w]`):** Renders `[w - inner, 2w + bleed]`. The `[w - inner, w]` strip lies in the unprinted inside-cover half, which is always blank white.
  - **Last page (`key=str(pages)`, left half `[0, w]`):** Renders `[-bleed, w + inner]`. The `[w, w + inner]` strip lies in the unprinted inside-back-cover half, always blank white.
  - **Facing pages (e.g., Pages 2–3):** Page 2's inner bleed `[w, w + inner]` pulls content from Page 3 (white or Page 3's contrasting background/photo) instead of extending Page 2's own edge-touching background/photo; same in reverse for Page 3.
  - **Photoweb covers (`cover='ends', inner=True`):** Pulls `1.5 mm` of the spine into front/back cover inner bleed.
- **Failure Mode:** Guaranteed 1.5 mm (Photoweb) or 3 mm (custom printer) white strips or opposing-page color bleed along the binding edge of full-bleed pages if cut/binding tolerance shifts even 0.5 mm.
- **Recommended Fix:** For single-page exports with `inner=True`, when rendering one page (`left` or `right`), extend any item/background that terminates flush against the fold (`x == w` on right pages, `x + w == w` on left pages, and does not already cross the fold) by `inner` mm into the inner bleed during that page's draw pass (while keeping genuinely spread-crossing items continuous across the fold).

#### F-03: Non-fsynced writes and shared `.part` race conditions across sync/async endpoints
- **Location:** [`safekeeping.write`](safekeeping.py#L23-L26), [`server.delete`](server.py#L525-L531), [`server.add_layout`](server.py#L591-L601), [`server.restore`](server.py#L672-L687), [`server.run_export`](server.py#L1012-L1013), [`artwork.keep`](artwork.py#L215)
- **Issue:**
  1. `safekeeping.write` calls `partial.write_text(...)` then `partial.replace(path)` with **no `os.fsync()`** on the file descriptor or parent directory. On power loss or host crash, Linux filesystems/NAS mounts can persist the directory rename before the file data, leaving a 0-byte `project.json` that makes the album unreadable (`JSONDecodeError` on `/api/projects`, breaking the entire home screen!).
  2. `export.json` ([`server.py:1012`](server.py#L1012)) and `art/{key}.json` ([`artwork.py:215`](artwork.py#L215)) are written directly without even temp+replace.
  3. `safekeeping.write` uses a fixed temporary name (`path.name + '.part'`). While `save` and `add_layout` are `async def` without `await`, FastAPI executes sync `def` endpoints (`delete`, `untrash`, `backup`) and `asyncio.to_thread(bring_back, ...)` in worker threads concurrently with the event loop:
     - `restore` (`bring_back` in threadpool) writes `DATA / 'layouts.json.part'` concurrently with `add_layout`/`delete_layout` on the event loop.
     - `delete` (sync `def` in threadpool) reads/writes `project.json.part` and renames the album folder concurrently with `save`, `go_back`, `comment`, or `export` (TOCTOU race on `jobs[project]`).
- **Failure Mode:** Power loss corrupts `project.json` and breaks the entire album list (`GET /api/projects` fails with HTTP 500 for *all* albums if a single `project.json` is truncated); concurrent requests can raise `FileNotFoundError` or clobber `layouts.json` / `project.json`.
- **Recommended Fix:** In `safekeeping.write`, write to a unique temp file (`tempfile.NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}.', delete=False)`), call `f.flush(); os.fsync(f.fileno())`, `os.replace`, and `fsync` the parent directory. Use `safekeeping.write` for `export.json` and `art/{key}.json`. Make mutating endpoints (`delete`, `untrash`, `erase`, `layouts.json` update in `restore`) acquire a per-resource lock (or execute state mutations on the event loop) and skip/quarantine corrupted `project.json` in `GET /api/projects` instead of failing all albums.

#### F-04: Unbounded upload and multi-file zip bomb on backup restore
- **Location:** [`server.restore`](server.py#L672-L687), [`safekeeping.unpack`](safekeeping.py#L97-L112)
- **Issue:**
  1. `POST /api/backup` streams `request.stream()` directly to disk with **no byte limit** (unlike `receive()` at 300 MB and `upload_art()` at 100 MB).
  2. `safekeeping.unpack()` enforces `MAX_FILE = 300 MB` **per individual ZIP member**, with **no total extracted size cap** and **no member count cap**. A 30 MB zip containing 100 valid `art/<uuid>.png` entries of 299 MB of zeroes expands to ~30 GB before `adopt()` ever runs.
- **Failure Mode:** Exhausts the `/data` persistent volume, causing `ENOSPC` failures for all album saves and exports (and potentially filling the Docker host disk).
- **Recommended Fix:** Enforce a configurable upload limit (e.g., 2 GB) during `request.stream()` in `restore()`, and enforce both a cumulative extracted byte cap (e.g., 4 GB) and maximum entry count (e.g., 10,000) inside `safekeeping.unpack()`.

#### F-05: Zero system fonts in Docker and missing font registration in `svg.py` break SVG `<text>` artwork
- **Location:** [`Dockerfile:2`](Dockerfile#L2), [`svg.py:15-24`](svg.py#L15-L24)
- **Issue:** `Dockerfile` runs `apt-get install -y --no-install-recommends libcairo2 libpangocairo-1.0-0`, which skips recommended system font packages, leaving `/usr/share/fonts` empty. While [`pdf_writer._pango`](pdf_writer.py#L76-L86) registers `static/fonts/print/` at runtime via `FcConfigAppFontAddDir`, [`svg.py`](svg.py) executes in a separate Python subprocess and invokes `cairosvg.svg2png()` **without** registering `static/fonts/print/` or any system fonts.
- **Failure Mode:** Any SVG uploaded by the user or imported from Wikimedia Commons/Openverse/Openclipart that includes `<text>` elements (maps, badges, labels, callouts, diagrams) renders missing/blank text or tofu boxes (`□□□`) when deployed in Docker.
- **Recommended Fix:** In `Dockerfile`, copy `static/fonts/print/*.ttf` into `/usr/local/share/fonts/noodle-pixum/`, install `fontconfig` (and optionally `fonts-noto-core` / `fonts-noto-color-emoji` for fallback), and run `fc-cache -f`. Also call `FcConfigAppFontAddDir` in `svg.py` for non-Docker local runs.

---

### P1 — High Severity

#### F-06: `cover='ends'` exports silently crop and offset front/back covers by half the spine width
- **Location:** [`Sheets._views`](pdf_writer.py#L294-L296), [`pdf_writer.py:312-313`](pdf_writer.py#L312-L313), [`artist.area`](static/draw.js#L28-L31), [`draw`](static/app.js#L318-L324)
- **Issue:** On the cover spread (`coverWidth = 2 * width + spine`, e.g., `570 = 2 * 280 + 10`), the editor divides the cover strictly at `50%` (`coverWidth / 2 = 285 mm`): `area('cover', 'left')` is `[0, 285]` and `area('cover', 'right')` is `[285, 570]`, and "Fill left"/"Fill right" and layout tools place front/back cover items into those halves (including half the spine). When exporting to `cover='ends'` shops (Flexilivre, Photobox/Albelli, Photoweb), `Sheets._views()` extracts `cover-back` as `[0, w]` (`[0, 280]`) and `cover-front` as `[coverWidth - w, coverWidth]` (`[290, 570]`). Meanwhile, the editor draws only a 1 px dashed line at `50%` with no visual spine-width band.
- **Failure Mode:** Front-cover photos/text centered in the editor's right half are shifted left by `spine / 2` (2.5–15 mm), and the inner `spine / 2` of front/back cover photos is silently cropped off. Users also have no visual indication of spine boundaries when designing hardcover wraps for Pixum, Saal, WhiteWall, or Blurb.
- **Recommended Fix:** Render the actual spine zone (`[(coverWidth - 2*width)/2]` on each side of center) on the cover canvas, exclude the spine from `area('cover', 'left'|'right')` and safe-area rectangles, and center "Fill left"/"Fill right" on `[0, width]` and `[coverWidth - width, coverWidth]`.

#### F-07: Pixum `.mcfx` visual and text parity mismatches (border `gap="10"`, shadow, corners, line-height, trailing `\n`) `[Runtime Verification Required]`
- **Location:** [`Album._decorate`](mcfx_writer.py#L134-L152), [`Album.add_text`](mcfx_writer.py#L189-L223), [`static/draw.js:68,73-79`](static/draw.js#L68)
- **Issue:** Several `.mcfx` XML properties diverge from both the browser editor and Cairo PDF/JPG output:
  1. **Border gap:** [`mcfx_writer.py:141`](mcfx_writer.py#L141) hardcodes `gap='10'` (1.0 mm in 0.1 mm layout units) on `<border position='outside'>`, whereas browser CSS (`box-shadow`) and Cairo draw borders flush (`0 mm` gap).
  2. **Rounded corners unclamped:** [`mcfx_writer.py:150`](mcfx_writer.py#L150) emits `length=_num(radius * 10)` up to `5000` without clamping to `min(w/2, h/2)`.
  3. **Drop shadow:** [`mcfx_writer.py:144-146`](mcfx_writer.py#L144-L146) emits `shadowAngle='135'`, `shadowIntensity='51'` (~20% opacity vs CSS `#0005` = 33%), `shadowBlurNew='4'`, and Fotowelt shadows likely use page-space angle rather than rotating with the item as CSS/Cairo do.
  4. **Typography:** Browser in Pixum mode (`album().print == null`) uses unbundled OS system fonts (`Arial`, `Calibri`, `Cambria`, `Comic Sans MS`, `Georgia`, `Tahoma`, `Trebuchet MS` — missing on Linux/macOS/mobile) at CSS `line-height: 1.2`, while `.mcfx` writes Qt RichText with `line-height: 100%`, Qt5 `textFormat` weights (`50`/`75`), and does not strip a single trailing `\n` (`text.split('\n')` adds an extra `<p><br /></p>` line, unlike CSS and `pdf_writer.py:117`).
- **Failure Mode:** Bordered photos may print with an unexpected 1 mm gap around every frame; multi-line text boxes that fit cleanly in the editor can wrap/overflow or shift vertically in Fotowelt; shadows may point in a different direction on rotated frames.
- **Recommended Fix:** Verify `gap="0"` vs `gap="10"`, `shadowAngle`, corner `length`, rotation origin/direction, and Qt6 `textFormat` weight in live Pixum Fotowelt (see Section 5.3). Clamp `radius` to `min(width, height) / 2` in `mcfx_writer.py`, apply `text.removesuffix('\n')` before `split('\n')`, and load the metric-compatible bundled print fonts (`PRINTED`) as CSS fallback in Pixum mode too so Linux/macOS/mobile browsers match Windows font metrics.

#### F-08: Noodle metadata ignores EXIF orientation, breaking `autofill`, `Suggest`, and preflight DPI/face-crop `[Confirmed / Runtime Required]`
- **Location:** [`server._facts`](server.py#L281-L287), [`artist.drawItem`](static/draw.js#L86-L94), [`artist.drawSheet`](static/draw.js#L107-L113)
- **Issue:**
  1. `_facts()` returns `asset.get('width') or exif.get('exifImageWidth')` without checking `exif.get('orientation')`. In Immich/Noodle, `exifImageWidth`/`exifImageHeight` are raw sensor dimensions (landscape `4000×3000` for portrait photos with orientation 5–8). `[Runtime Verification Required]` on whether Noodle's top-level `width`/`height` is raw or already rotated, and whether `/api/faces` coordinates match upright orientation.
  2. The frontend relies on `<img>.onload` in [`draw.js:86-94`](static/draw.js#L86-L94) to swap `p.w`/`p.h` lazily. Photos placed via **`Fill empty pages` (`autofill`)** or **Export preflight** on unvisited pages have never fired `onload`, so layout selection, face-aware `keepFaces()`, and DPI checks all use inverted aspect ratios.
  3. If `p.w`/`p.h` is missing (`null`), [`draw.js:91`](static/draw.js#L91) overwrites `p.w = this.naturalWidth; p.h = this.naturalHeight` with the **thumbnail/preview dimensions** (e.g., `1440×1080` or `400×300`), permanently corrupting DPI calculations for that photo.
  4. Background image `<img>` elements ([`draw.js:111-112`](static/draw.js#L111-L112)) omit the `onload` handler entirely.
- **Failure Mode:** `autofill` places portrait phone photos into landscape slots and mis-crops faces; preflight produces false low-DPI warnings; background images render with wrong aspect/crop in the editor.
- **Recommended Fix:** Normalize EXIF orientation (`int(exif.get('orientation') or 1) in (5, 6, 7, 8)`) server-side in `_facts()` when falling back to `exifImageWidth`/`exifImageHeight`. In `draw.js`, never overwrite `p.w`/`p.h` with thumbnail pixel counts (store aspect ratio separately if original pixel dimensions are unknown), and attach the orientation-correction check to background image `<img>` elements as well.

#### F-09: Face preflight counts cut-off bleed zones as visible and skips rotated photos and cover spine width
- **Location:** [`facesIn`](static/app.js#L235-L242), [`better`](static/app.js#L244-L249), [`onFold`](static/app.js#L251-L254), [`problems`](static/app.js#L1385-L1388)
- **Issue:**
  1. `facesIn(i, k)` computes visibility (`seen`) against the **bled** frame `f = bled(i, k)`, which extends `3 mm` past page trim and `10 mm` past cover trim. A face sitting inside the `10 mm` hardcover wrap/bleed zone is scored as `seen = 1.0` (100% visible), so neither preflight nor `Keep faces in view` flags or adjusts it.
  2. `onFold(i, k)` immediately returns `false` if `i.r % 360 !== 0`. Even a `1°` rotated photo bypasses fold/spine detection completely.
  3. On `cover`, `onFold` only checks a 2 mm band `[middle - 1, middle + 1]` instead of the full spine width (`coverWidth - 2 * width`, typically 10–40 mm).
  4. Faces in `background.images` are never checked.
- **Failure Mode:** Faces near the edge of full-bleed covers/pages are physically wrapped onto the inside board or trimmed off at the printer with zero preflight warning; rotated photos or cover photos with faces on the spine pass preflight silently.
- **Recommended Fix:** Clip `facesIn` visibility against the **trimmed** (and optionally safe-margin) sheet bounds `[0, sheet.w] × [0, sheet.h]` rather than the bled box; transform face box corners through `turned(..., i.r)` to check intersection with the center fold (or full cover spine `[width, coverWidth - width]`) for rotated items; include `background.images` in face checks.

#### F-10: Preflight DPI and text checks ignore `project.print` target size, inner gutter safe zone, and Pango unprintable glyphs
- **Location:** [`overflows`](static/app.js#L1359-L1367), [`problems`](static/app.js#L1370-L1404), [`Sheets.add_text`](pdf_writer.py#L269-L277)
- **Issue:**
  1. When exporting to another shop with larger target dimensions (`project.print`), `problems()` computes `dpi(bled(i, k))` and `overflows(i)` at `project.book` dimensions instead of `pdf_writer.fitted()` dimensions. Low-DPI warnings are delayed until *after* the full export finishes ([`server.py:951-952`](server.py#L951-L952)), and only if `width` or `height` grew >2% (missing aspect-ratio-induced DPI drops).
  2. Text edge-proximity checks ([`app.js:1401-1402`](static/app.js#L1401-L1402)) only check the outer sheet perimeter and crossing the exact center line `size.w / 2`. Text placed 0.5 mm from the center binding fold (outside the dotted `safe()` margin drawn by the editor!) or inside the cover spine without crossing the exact midpoint triggers **no warning**. Using `else if` also suppresses the fold-crossing warning whenever text is also near the top/bottom edge.
  3. Pango's `unknown` glyph count (emojis, CJK, symbols absent from `static/fonts/print/`) and Pango's actual line wrapping are never checked in preflight — only during full PDF/JPG export.
- **Failure Mode:** Users receive `"The check found no problems"` on books that print blurry at a larger shop size, trap text inside the book gutter/spine, or print missing-glyph tofu boxes (`□`) for emojis/non-Latin characters.
- **Recommended Fix:** Add a lightweight server-side preflight endpoint (or extend `/light`) using `pdf_writer.fitted()` + `_Text` to check Pango overflow and `unknown > 0` glyphs at the actual export size; evaluate preflight DPI at `project.print` dimensions when set; check text distance to the inner gutter `[w/2 - safe, w/2 + safe]` (and full cover spine + safe margin) independently of outer-edge warnings.

#### F-11: ICC profile corruption in `exporter.printable` and `adjust._srgb`
- **Location:** [`exporter.printable`](exporter.py#L55-L63), [`adjust._srgb`](adjust.py#L48-L61), [`pdf_writer._foreign`](pdf_writer.py#L177-L199)
- **Issue:**
  1. In `exporter.printable()` (executed for HEIC, WebP, TIFF, GIF, or any EXIF-rotated JPEG/PNG), line 62 converts `fixed.convert('RGB')` **without** `ImageCms.profileToProfile` and then saves with the original `icc_profile=profile`. If the input is a **CMYK** or **Grayscale (`L`)** image carrying a CMYK/Grayscale ICC profile, this writes a malformed RGB JPEG tagged with a non-RGB ICC profile (verified live with Pillow 13.0.0: downstream `ImageCms.profileToProfile` fails with `PyCMSError: cannot build transform`).
  2. In [`adjust._srgb`](adjust.py#L53-L58) and [`pdf_writer._srgb`](pdf_writer.py#L192-L194), `LA` (grayscale + alpha) images are converted to `RGB` *before* calling `profileToProfile`, which breaks grayscale ICC transforms (channel-count mismatch caught silently).
  3. [`pdf_writer._foreign`](pdf_writer.py#L181) skips ICC conversion whenever the substring `'srgb'` appears in the profile description — falsely skipping non-standard profiles such as `"Linear sRGB"` or `"scRGB"`.
  4. Upright CMYK JPEGs pass through `printable()` untouched into Pixum `.mcfx` (`[Runtime Verification Required]` on Fotowelt CMYK JPEG handling).
- **Failure Mode:** Inverted, washed-out, or severely shifted colors in printed books for CMYK/grayscale TIFF/JPEG/PNG assets or wide/linear-sRGB assets.
- **Recommended Fix:** Convert CMYK/Grayscale/wide-gamut images to sRGB via `ImageCms.profileToProfile` inside `printable()` (preserving alpha separately, keeping `L` mode when applying a grayscale profile before converting to `RGB`), and embed the sRGB ICC profile explicitly (`ImageCms.ImageCmsProfile(SRGB).tobytes()`) on output JPEGs/PNGs. In `_foreign`, only skip conversion if the profile is standard gamma-2.2 sRGB (or always convert non-empty profiles to sRGB once in `printable()`).

#### F-12: PDF print-shop compliance gaps (missing `/TrimBox`/`/BleedBox`, OutputIntent, Saal & Flexilivre rules) `[Confirmed / Runtime Required]`
- **Location:** [`Sheets._pdf`](pdf_writer.py#L414-L423), [`Sheets._views`](pdf_writer.py#L297-L301), [`shops.py:12-35`](shops.py#L12-L35)
- **Issue:**
  1. **Confirmed:** `cairo.PDFSurface` only writes `/MediaBox` (total bleed size) and emits **no `/TrimBox`, no `/BleedBox`, no PDF/X OutputIntent, and no embedded sRGB ICC profile** (JPEGs go in as untagged `/DeviceRGB`, and `_usable()` strips ICC profiles on re-encoded JPEGs). `[Runtime Verification Required]` on whether WhiteWall, Blurb, and Saal Digital automated PDF preflights reject or mis-trim PDFs lacking `/TrimBox`/`/BleedBox` or OutputIntent.
  2. **`[Runtime Verification Required]` Saal Digital inside-cover spreads:** For a 26-page book, [`pdf_writer.py:297-301`](pdf_writer.py#L297-L301) emits **14 double spreads** (`0`, `2`, …, `26`), with a blank left half on page 1 and a blank right half on page 14. Depending on the Saal layflat product/endpaper option, Saal's Professional Zone may expect 13 double spreads (26 full printed pages) or single-page first/last pages — causing either upload rejection or printed blank half-spreads.
  3. **`[Runtime Verification Required]` Flexilivre bleed & page multiple:** [`shops.py:14`](shops.py#L14) sets `bleed: 0`, `coverBleed: 0`, and does not pad to a multiple of 4 (`step` unset, unlike WhiteWall). If Flexilivre trims full-bleed PDFs, `bleed: 0` risks white edges.
- **Failure Mode:** Print-shop preflight rejection, misaligned trim previews, unintended blank half-spreads at start/end of Saal books, or color-management warnings at pro labs.
- **Recommended Fix:** Post-process generated PDFs (e.g., with `pikepdf` or a minimal PDF trailer/page-dict patcher) to set exact `/TrimBox` and `/BleedBox` on every page and embed an sRGB `OutputIntent`. Verify Saal Digital, WhiteWall, Blurb, and Flexilivre specs against live uploaders (Section 5.4) and expose single-first/last-page or `step: 4` options where required.

#### F-13: Cover spine width changes shift items onto the spine during product migration / cross-shop export
- **Location:** [`resize.fit`](resize.py#L57-L65), [`pdf_writer.fitted`](pdf_writer.py#L224-L236), [`server.change_product`](server.py#L516-L518)
- **Issue:**
  1. `resize.fit` scales the cover spread uniformly by `sx = new['coverWidth'] / old['coverWidth']`. When migrating to a thicker/thinner book (e.g., 26 pages -> 100 pages, or Pixum -> WhiteWall hardcover where spine width changes from 10 mm to 25 mm), back-cover items shift rightward onto the spine and front-cover items shift leftward onto the spine instead of keeping back-cover items anchored to `[0, new.width]` and front-cover items anchored to `[new.coverWidth - new.width, new.coverWidth]`.
  2. When aspect ratio changes (`sx != sy`), `resize.fit` changes photo frame aspect ratios without re-running face-aware cropping.
  3. [`server.change_product`](server.py#L516-L518) copies `data['print']` verbatim onto the newly created Pixum product copy, leaving stale print-shop dimensions attached to the new book.
- **Failure Mode:** Cover titles and photos bleed onto the folded spine crease after changing page count/product or exporting to WhiteWall/Blurb/Saal; new Pixum product copies silently export for the old external shop instead of Pixum.
- **Recommended Fix:** In `resize.fit`, transform cover items piecewise across three zones: back cover (`[0, old_w]`), spine (`[old_w, old_cover_w - old_w]`), and front cover (`[old_cover_w - old_w, old_cover_w]`), scaling full-wrap items across the whole cover. Reset `'print': None` in `change_product`.

#### F-14: DNS rebinding SSRF TOCTOU, reverse-proxy auth-guard bypass, and zero brute-force protection
- **Location:** [`artwork._check_public`](artwork.py#L133-L169), [`server.guard`](server.py#L224-L245)
- **Issue:**
  1. **DNS rebinding SSRF:** `artwork.download` resolves the hostname in `_check_public(url)` to verify `is_global`, then lets `httpx` perform a **second independent DNS lookup** when opening the TCP socket. Because Openverse indexes arbitrary third-party image hosts, a malicious host with TTL=0 can rebind to `127.0.0.1` or `192.168.x.x` (reaching the user's LAN/Noodle/NAS admin interfaces).
  2. **Reverse-proxy auth-guard bypass:** [`server.py:226`](server.py#L226) only requires `APP_PASSWORD` when `LISTEN` is non-loopback. In a standard self-hosted deployment (Caddy/Nginx/Traefik on the same host proxying to `127.0.0.1:8095`), leaving `APP_PASSWORD` blank silently exposes the entire app (and all Noodle photos via `/api/image/{id}`) to the internet with **zero authentication**.
  3. **No brute-force rate limiting:** `guard` performs HTTP Basic Auth with zero rate limiting or exponential backoff on failed logins (and Basic Auth transmits credentials in cleartext on plain-HTTP LAN deployments).
- **Failure Mode:** SSRF into the user's home network via an Openverse result; accidental unauthenticated internet exposure behind a local reverse proxy; rapid online password guessing against `APP_PASSWORD`.
- **Recommended Fix:** Pin the validated IP address in a custom `httpx` transport/socket connector (connecting directly to the verified IP while sending the original `Host`/SNI header) to eliminate DNS rebinding. In `guard`, also refuse blank `APP_PASSWORD` if `X-Forwarded-For` / `Forwarded` headers are present (unless explicitly overridden via an env var), and add per-IP sliding-window rate limiting on `401` Basic Auth failures and `POST /share/.../comments`.

#### F-15: Pinned `pillow==13.0.0` (CVE-2026-137940) and unvalidated SQLite objects in uploaded `.mcfx`
- **Location:** [`requirements.txt:8`](requirements.txt#L8), [`Album.__init__`](mcfx_writer.py#L46-L56), [`Album.save`](mcfx_writer.py#L258-L281)
- **Issue:**
  1. `requirements.txt` still pins `pillow==13.0.0`, which the repo's earlier audit noted has CVE-2026-137940 (fixed in 13.1.0+).
  2. Uploaded `.mcfx` files (via `POST /api/projects`, `POST /api/projects/{id}/product`, or `POST /api/backup`) are opened by `sqlite3` and later mutated with `DELETE`/`UPDATE`/`VACUUM` in `Album.save()` without checking `sqlite_master`. A crafted `.mcfx` containing SQLite triggers or recursive-CTE views on `Files` can trigger CPU/memory DoS or corrupt exported output during `save()`.
- **Failure Mode:** Known vulnerable dependency in production image; DoS or tampered SQLite execution when opening a malicious `.mcfx` template/backup.
- **Recommended Fix:** Upgrade `pillow` in `requirements.txt` to a patched release (`>=13.1.0`). In `Album.__init__`, query `SELECT type, name FROM sqlite_master` and reject any database containing `trigger`, `view`, or unexpected tables (allowing only `Files` table and its indexes), and disable `PRAGMA trusted_schema = OFF`.

#### F-16: Noodle client lacks retries (silent low-res fallback), all-deleted blind spot, and unverified `?edited=true` semantics `[Confirmed / Runtime Required]`
- **Location:** [`server.ask`](server.py#L259-L271), [`server._facts`](server.py#L281-L287), [`server.check_photos`](server.py#L316-L333), [`server.prepare`](server.py#L898-L933), [`static/app.js:212`](static/app.js#L212)
- **Issue:**
  1. **No retries on `/original`:** In `prepare()`, a single transient TCP reset, 502/503, 429, or 60 s timeout while streaming a large original immediately falls through to `fullsize` or `preview` (low-res thumbnail) without retrying `/original`.
  2. **Deleted vs. unreachable ambiguity:** `check_photos` catches *all* `HTTPException`s per photo (404, 429, 502) and omits them, returning `200 OK`. In [`app.js:212`](static/app.js#L212), `Object.keys(facts).length ? ... : []` clears `lost` whenever `facts` is empty — so if **every** photo in a restored or single-photo album is deleted from Noodle, preflight reports **0 missing photos**. Conversely, transient 429/timeouts on a subset of photos falsely report them as deleted. Also, Immich/Noodle `isTrashed: true` assets still return `200 OK` and are not flagged as deleted.
  3. **`[Runtime Verification Required]` `?edited=true` & cache invalidation:** Both [`server.py:354`](server.py#L354) and [`server.py:914`](server.py#L914) pass `edited=true` to Noodle (non-standard Immich parameter). Must verify that `/original?edited=true` actually serves the edited high-res image, that `updatedAt`/`thumbhash` in `_facts()` change on Noodle edits (invalidating `prints/` cache), and that `/api/faces` reflects edited crops/rotations.
  4. `albums()` and `photos()` call `.json()` without catching `ValueError`, turning non-JSON proxy errors into HTTP 500.
- **Failure Mode:** Transient NAS/Wi-Fi hiccup silently degrades a print photo to thumbnail resolution; restored albums pointing at a new Noodle server pass preflight with zero warnings; edited Noodle photos risk preview-vs-export mismatch or stale cached prints.
- **Recommended Fix:** Add bounded retry with exponential backoff (e.g., 2–3 attempts on network error / 429 / 5xx) before falling back from `original` in `prepare()`. In `check_photos`, distinguish `404` / `isTrashed == True` (explicitly returned in a `missing` list) from `502`/`429` errors (returned as `unreachable: true`). Include `checksum` / `fileModifiedAt` in `_facts()['version']` if Noodle does not bump `updatedAt` on all edits.

#### F-17: Cross-browser & mobile breakage (missing `Comic Relief` Italic, Safari `checkVisibility()`, WebKit SVG filters, touch DnD/crop) `[Confirmed / Runtime Required]`
- **Location:** [`static/style.css:35-36`](static/style.css#L35-L36), [`static/app.js:328,812-821,1167`](static/app.js#L1167), [`static/adjust.js:40-60`](static/adjust.js#L40-L60), [`static/style.css:135-144`](static/style.css#L135-L144), [`static/index.html:19,105`](static/index.html#L19)
- **Issue:**
  1. **Confirmed (`Comic Relief` Italic):** `static/fonts/print/` only ships `ComicRelief-Regular.ttf` and `ComicRelief-Bold.ttf` (no Italic/BoldItalic). Browsers synthesize oblique slant, whereas Pango/Fontconfig in fontless Docker may render upright or substitute a fallback font.
  2. **Confirmed (Safari <17.4 crash):** [`app.js:1167`](static/app.js#L1167) calls `n.checkVisibility()` unconditionally — unsupported prior to Safari 17.4 (throws `TypeError` on `Tab`/`Escape` in `#panel` or `Enter` on an item).
  3. **Confirmed (Mobile touch traps):**
     - Page reordering in `#overview` ([`app.js:812-821`](static/app.js#L812-L821)) relies solely on HTML5 Drag-and-Drop (`draggable`, `ondragstart`/`ondrop`), which does not work on iOS Safari or Android Chrome.
     - Double-click crop mode (`ondblclick`, [`app.js:328`](static/app.js#L328)) is suppressed on touch by `touch-action: none` + `onmousedown` `preventDefault()`, and crop zoom relies on `wheel` events with no pinch-to-zoom.
     - `.ruler` and `.own` guides ([`style.css:135-144`](static/style.css#L135-L144)) lack `touch-action: none`, so dragging guides on touch devices scrolls `#stage` instead.
  4. **`[Runtime Verification Required]` Safari/WebKit SVG filter & file picker quirks:** CSS `filter: url(#adjust-N)` referencing `<svg width="0" height="0">` has documented WebKit bugs (blurry 1× rasterization on Retina displays, broken `border-radius` clipping on rotated parents, dark border halos from `feGaussianBlur` without `edgeMode="duplicate"`). Also `accept=".mcfx"` on `<input type="file">` frequently greys out `.mcfx` files in iOS/iPadOS Safari's file picker.
- **Recommended Fix:** Guard `checkVisibility()` with `(n.checkVisibility ? n.checkVisibility() : n.offsetParent !== null)`; add `touch-action: none` to `.ruler`/`.own` and `setPointerCapture` in `track()`; add pointer-based reordering (or move-to-position buttons) in `#overview` and a "Crop photo" button in `#panel`; add `edgeMode="duplicate"` on `feGaussianBlur` and `isolation: isolate` on `.clip`; either disable Italic for Comic Sans MS / ship a font with Italic or verify Fontconfig synthetic oblique in Docker; test `accept=".mcfx"` on iOS Safari and omit `accept` if blocked.

---

### P2 — Medium Severity

#### F-18: 8-bit saturation matrix before tone LUT risks clipping/banding; `adjust.lost()` blind spots
- **Location:** [`adjust._adjusted`](adjust.py#L78-L83), [`adjust.lost`](adjust.py#L64-L75), [`server.light`](server.py#L866-L893)
- **Issue:** While exposure, shadows, highlights, contrast, and warmth are fused in float before building one 256-entry LUT, `result.convert('RGB', matrix)` runs in **8-bit uint8** *before* `result.point(lut)`. High saturation (`+80..+100`) clips channels at 255 before highlights/exposure pull them down, and strong shadow/exposure lifts stretch sparse 8-bit dark values into visible banding. Additionally, `adjust.lost()` runs on the full uncropped Noodle thumbnail (missing heavily zoomed crops or warning on cropped-out sky), skips adjusted artwork (`if asset not in art`), and only detects 3-channel white/black clipping (`min(R,G,B) >= 251` / `max(R,G,B) <= 4`), missing single-channel color clipping (e.g., blown red skin tones).
- **Failure Mode:** Flat clipped highlights or shadow banding in printed photos with combined heavy adjustments; inaccurate clipped-light preflight warnings.
- **Recommended Fix:** Apply the saturation matrix *after* or fused with the tone curve in float32 (or via 16-bit/float NumPy/Pillow pipeline when both `matrix` and `curves` are active); include artwork in `/light` and optionally check per-channel clipping.

#### F-19: Export memory spikes in `_surface()`/`_pixels()` and silent JPG size-limit overflow
- **Location:** [`pdf_writer._pixels`](pdf_writer.py#L157-L161), [`Sheets._surface`](pdf_writer.py#L333-L342), [`Sheets._jpg`](pdf_writer.py#L438-L444), [`exporter.workers`](exporter.py#L21-L38), [`artwork.download`](artwork.py#L161-L166), [`server.upload_art`](server.py#L717-L724)
- **Issue:**
  1. `Sheets._surface()` allocates a full 32-bit `cairo.ImageSurface(FORMAT_RGB24, *image.size)` (192 MB for a 48 MP photo) solely to attach passthrough JPEG MIME bytes (`set_mime_data`) that Cairo embeds without reading pixel data.
  2. `_pixels()` chains `convert('RGBA').convert('RGBa').split()` -> `Image.merge(...)` -> `.tobytes()` -> `bytearray(...)` -> `ImageSurface`, holding ~5 full RGBA copies simultaneously (~650 MB per thread for a 33 MP 600 DPI full-page photo). `exporter.workers()` only budgets 400 MB/worker (`free // 400e6`), risking OOM kills during parallel JPG exports on 1–2 GB NAS containers.
  3. `Sheets._jpg()` loops `quality in (95, 90, 80, 70)` and silently emits an oversized JPEG with **no warning** if it still exceeds `rules['limit']` (e.g., Photoweb's 15 MB limit).
  4. `artwork.download` and `server.upload_art` buffer up to 100 MB in RAM (`bytearray` + `bytes()` = 200 MB) instead of streaming to a temp file.
- **Failure Mode:** Container OOM kills on large high-megapixel books (80–150+ pages) or 48 MP phone photos; silent rejection by Photoweb if a complex 300 DPI page exceeds 15 MB at Q70.
- **Recommended Fix:** For PDF JPEG passthrough, use a 1×1 `ImageSurface` (or Cairo `RecordingSurface` / minimal placeholder if supported by `cairocffi` — verify JPEG PDF bbox scaling) or explicitly call `surface.finish()` immediately after `paint()`. Lower `_jpg()` worker concurrency or budget `>=800 MB/worker` and convert BGRA via Pillow `raw` `'BGRa'` mode in one step (`image.convert('RGBa').tobytes('raw', 'BGRa')`). Emit a `self.notes` warning if `_jpg()` exceeds `rules['limit']`. Stream artwork uploads/downloads directly to disk.

#### F-20: Fragile Pixum `.mcfx` container/XML assumptions `[Runtime Verification Required]`
- **Location:** [`Album._left_page`](mcfx_writer.py#L108-L111), [`Album.save`](mcfx_writer.py#L265-L280)
- **Issue:**
  1. `INSERT INTO Files VALUES (?, ?, ?)` ([`mcfx_writer.py:279`](mcfx_writer.py#L279)) omits column names; any future column added by Fotowelt will crash export.
  2. `DELETE FROM Files WHERE Filename NOT IN ('data.mcf', 'folderid.xml')` ([`mcfx_writer.py:267-268`](mcfx_writer.py#L267-L268)) deletes any other metadata files a newer Fotowelt template might store.
  3. `UPDATE Files SET Data=? WHERE Filename='data.mcf'` ([`mcfx_writer.py:269`](mcfx_writer.py#L269)) does not update `LastModified`.
  4. `_left_page(0)` hardcodes `type='emptypage'`, `pagenr='0'`, and `page_size('cover')` hardcodes `type='fullcover'`; Fotowelt booklets or softcovers with printable inside covers will be rejected at upload with HTTP 400.
- **Failure Mode:** Future Fotowelt updates or non-hardcover templates fail to import or fail to open cleanly in Fotowelt.
- **Recommended Fix:** Specify explicit columns `INSERT INTO Files (Filename, Data, LastModified) VALUES (?, ?, ?)`, update `LastModified` on `data.mcf`, delete only image files referenced by removed `<image>` elements (rather than wiping unknown metadata files), and inspect real booklet/softcover templates for `pagenr=0` types.

#### F-21: `svg.py` uncapped draft render rejects valid large-viewBox SVGs
- **Location:** [`svg.py:21-24`](svg.py#L21-L24)
- **Issue:** `svg.py` first rasterizes the SVG at its intrinsic declared size (`draft = cairosvg.svg2png(bytestring=data)`) solely to measure `image.size`, then rasterizes it a second time at `scale = 4000 / max(image.size)`. Any legitimate vector SVG declaring large dimensions (e.g., `width="20000" height="20000"` or large print units) attempts a multi-GB Cairo allocation on line 21 and crashes against the 2 GB `RLIMIT_AS`.
- **Failure Mode:** Valid Wikimedia/Openclipart/map SVGs fail to import with `"That file is not an image this app can read"`.
- **Recommended Fix:** Parse the SVG's root `width`/`height`/`viewBox` (with `defusedxml`, already installed in [`requirements.txt:20`](requirements.txt#L20)) or pass `output_width`/`output_height` bounds directly to a single `cairosvg.svg2png()` call.

#### F-22: Large-book frontend performance bottlenecks and state/autosave races
- **Location:** [`static/app.js:15,223,299,313,560-568,809-825,1136-1155,1359-1367`](static/app.js#L1136-L1155), [`static/draw.js:84,111`](static/draw.js#L84)
- **Issue:**
  1. **Strip & Overview DOM/Network storm:** On a 150-page book (76 spreads), `drawStrip()` runs `JSON.stringify` over every spread on *every* `commit()` and replaces all 76 strip buttons (`strip.replaceChildren`). Neither `drawItem` nor `drawSheet` sets `loading: 'lazy'` on `<img>`, so opening an album, dragging a book-wide adjustment slider, or opening `#overview` fires hundreds of concurrent thumbnail fetches and DOM builds.
  2. **SVG filter eviction mid-drag:** When `made.size` hits 600 during slider dragging, `tidy()` ([`adjust.js:62-67`](static/adjust.js#L62-L67)) removes all `<filter>` nodes from `<svg>` and clears `stripCache`, but `draw()` does not call `drawStrip()`, leaving all `#strip` thumbnails referencing deleted `url(#adjust-N)` IDs until the mouse is released.
  3. **N+1 Noodle storm on tab switch:** [`app.js:299`](static/app.js#L299) calls `checkPhotos()` on every `visibilitychange`, firing up to 1,000 `GET /assets/{id}` requests to Noodle on every alt-tab back to the browser.
  4. **Silent autosave on album open:** [`app.js:15`](static/app.js#L15) (`resized`) and [`app.js:223`](static/app.js#L223) (`readPhotos`) call `snapshot = state(); touch();`, mutating `rev` merely from *viewing* an album — triggering spurious `409 Conflict` dialogs in another open tab.
  5. **Wheel zoom undo race & synchronous reflows:** A pending 300 ms `wheelTimer` ([`app.js:567`](static/app.js#L567)) can fire after Undo; `overflows(i)` ([`app.js:1359-1367`](static/app.js#L1359-L1367)) forces one synchronous layout reflow per text item across the entire book during preflight.
- **Failure Mode:** Janky editing and slow loads on 100–150+ page books; Noodle server spikes; unexpected conflict dialogs when viewing an album in two tabs.
- **Recommended Fix:** Set `loading: 'lazy'` on thumbnail-sized `drawItem`/`drawSheet` images; update only the modified spread button in `#strip` instead of rebuilding/re-stringifying all spreads; debounce/throttle `visibilitychange` `checkPhotos()` (e.g., at most once per 5 minutes); avoid calling `touch()` from passive metadata refreshes (or keep `p.w`/`p.h` in memory without bumping `rev` until the user edits); clear `wheelTimer` inside `travel()` and `show()`; reuse one hidden measurement container for `overflows()`.

#### F-23: Lifecycle, backup validation, and redirect edge cases
- **Location:** [`safekeeping.py:12,41`](safekeeping.py#L12), [`server.go_back`](server.py#L571-L582), [`server.adopt`](server.py#L630-L653), [`artwork.download`](artwork.py#L154-L156)
- **Issue:**
  1. **Backup lacks schema versioning & binary artwork validation:** Neither `project.json` nor backups include a `schemaVersion` field for forward migrations, and `adopt()` validates `art/*.json` but never verifies that `art/*.jpg`, `art/*.png`, or `art/*.webp` are valid, non-corrupt images.
  2. **Version rollback gaps:** `safekeeping.DESIGN` omits `'print'`, so rolling back an album does not revert print-shop settings; `remember()` keys snapshots by integer second `int(data["saved"])`, silently overwriting a snapshot if two rollbacks/saves occur within the same second.
  3. **Missing `Location` header crash:** `artwork.download` accesses `reply.headers['location']` directly on `reply.is_redirect`, raising an unhandled `KeyError` (HTTP 500) on malformed redirects.
- **Failure Mode:** Corrupted/crafted artwork bytes survive backup restore until export fails; rapid version rollbacks lose a snapshot; broken external redirect yields HTTP 500.
- **Recommended Fix:** Add `schemaVersion: 1` to `project.json`/backups; verify `art/*.jpg`/`.png`/`.webp` headers with Pillow during `adopt()`; include `'print'` in `DESIGN` and append a suffix/increment on timestamp collision in `remember()`; guard `location = reply.headers.get('location')` in `artwork.download`.

#### F-24: Docker and operational readiness gaps
- **Location:** [`Dockerfile:8-12`](Dockerfile#L8-L12), [`docker-compose.yml:14-18`](docker-compose.yml#L14-L18), [`server.py:48,290,936-942`](server.py#L936-L942)
- **Issue:**
  1. **No `HEALTHCHECK` or `/healthz`:** No container healthcheck exists, and when `APP_PASSWORD` is set, every route except `/share/` and static CSS/JS requires Basic Auth, preventing unauthenticated Docker/proxy liveness probes.
  2. **Orphaned crash temp files:** `work-*` and `restore-*` directories left behind by an OOM kill or container restart are never swept on startup (`clean()` only runs when that specific album is exported again; `restore-*` is never cleaned up at all).
  3. **Undocumented single-worker requirement:** `jobs`, `seen_faces`, `artwork.results`, `artwork._token`, `product_of` LRU cache, and the event-loop concurrency model require **strictly 1 worker**. Running Uvicorn with `--workers > 1` breaks exports, artwork downloads, and locking.
  4. **No FastAPI lifespan shutdown:** `noodle` and `artwork.web` `httpx.AsyncClient` instances are never closed cleanly on `SIGTERM`.
  5. **Bind-mount UID friction:** `USER app` (UID 1000) works cleanly with named Docker volumes (`album-data:/data`) but fails with `PermissionError` if a self-hoster bind-mounts a host directory owned by another UID.
- **Failure Mode:** Silent disk leak after crashed exports/restores; broken multi-worker deployments; container orchestrators unable to probe health cleanly.
- **Recommended Fix:** Add a FastAPI `lifespan` handler that sweeps stale `work-*` and `restore-*` directories on startup and closes `noodle`/`artwork.web` on shutdown; expose an unauthenticated `GET /healthz` returning `{"ok": true}` (whitelisted in `PUBLIC`) and wire a `HEALTHCHECK` in `Dockerfile`; document `--workers 1` in `Dockerfile`/README.

---

### P3 — Low Severity

#### F-25: Minor typography, preflight, and UI consistency issues
- **Location:** [`_Text.draw`](pdf_writer.py#L134-L136), [`caption`](static/app.js#L276), [`fillPages`](static/app.js#L692), [`itemPanel`](static/app.js#L1015), [`problems`](static/app.js#L1390-L1393)
- **Issue:**
  1. `pango_layout_line_get_extents` includes trailing wrap spaces in `box.width`, causing centered/right-aligned multi-line text in PDFs/JPGs to nudge slightly left compared to CSS.
  2. `caption()` and `fillPages()` call `overflows()` to auto-size text boxes without first awaiting `loadFonts()`, measuring fallback font metrics in PDF mode.
  3. `itemPanel` always displays `"Use a font that Fotowelt also has..."` even when `project.print` is configured for an external PDF/JPG shop.
  4. Duplicate photo detection in `problems()` ignores `background.images`.
- **Failure Mode:** Minor text alignment/height discrepancies and misleading hint copy.
- **Recommended Fix:** Use `pango_layout_set_alignment()` (let Pango handle trailing-space hanging) instead of manual `room * align` positioning; call `loadFonts()` when opening a `project.print` album; conditionally update the font hint text when `project.print` is set; include `background.images` in the duplicate-photo map.

#### F-26: Privacy, log hygiene, and minor UX hazards
- **Location:** [`Dockerfile:12`](Dockerfile#L12), [`Album.save`](mcfx_writer.py#L249), [`static/app.js:171,792-795`](static/app.js#L792-L795), [`server.py:714-744`](server.py#L714-L744)
- **Issue:**
  1. Default Uvicorn access logs print full request paths including secret share tokens (`/share/<uuid>/<secret>/...`) to stdout/Docker logs.
  2. `mcfx_writer.py:249` writes internal server filesystem URIs (`file:///data/projects/.../prints/...`) into `fotoRelationships` inside exported `.mcfx` XML.
  3. Uploaded/imported artwork in `art/` has no delete endpoint or UI and accumulates indefinitely in albums and backups.
  4. The `#conflict` `<dialog>` can be dismissed with `Escape` without resolving the conflict.
  5. `#link-copy` uses deprecated `document.execCommand('copy')` without `navigator.clipboard.writeText` fallback (unreliable on iOS Safari).
- **Failure Mode:** Share secrets exposed to anyone reading container logs; backup bloat from unused artwork; minor copy/modal UX friction.
- **Recommended Fix:** Disable or redact `/share/` paths in Uvicorn access logs; use synthetic URIs (`safecontainer:/...`) in `fotoRelationships`; add artwork deletion (checking usage first); prevent `cancel` event on `#conflict`; prefer `navigator.clipboard?.writeText()` with `setSelectionRange` fallback.

---

### Test Suite & Verification Gap Analysis

| Test File | What Is Actually Tested | Critical Gaps / Mocked Dependencies |
|---|---|---|
| [`test_adjust.py`](test_adjust.py) | `combine`, curve monotonicity, Python-vs-Node `curves`/`matrix` parity, `apply()` modes, B&W+alpha, sRGB->sRGB round-trip. | No Display P3 / AdobeRGB ICC conversion test; no `LA`/CMYK+ICC test; no `adjust.lost()` unit tests; no sharpening parity test. |
| [`test_artwork.py`](test_artwork.py) | Mocked Commons/Openverse search & license filter, mocked SSRF private IP/redirect blocks, SVG->4000px PNG, SVG `file://` block, transparent WebP. | All HTTP/DNS mocked; no SVG `<text>` rendering in fontless container; no huge-viewBox SVG test; no DNS-rebinding or missing-`Location` redirect test. |
| [`test_mcfx_writer.py`](test_mcfx_writer.py) | **Entirely skipped unless `MCFX_TEMPLATE` env var exists.** Round-trip SQLite/XML, `folderID`, EXIF-6 cutout math, XML/CDATA escaping. | No committed minimal fixture `.mcfx`; borders (`gap`), shadows, corners, opacity, rotation, covers, and live Fotowelt validation completely untested. |
| [`test_pdf_writer.py`](test_pdf_writer.py) | Page counts/MediaBoxes for 5 shops, JPEG passthrough, LAB ICC & EXIF-6 redraw, single-page clipping, border/shadow/opacity pixels, 1-page text wrap, font embedding, `draw.js` font list sync. | Never tests multi-page JPG export with text (misses P0 Pango thread race); never tests `inner=True` bleed pixels on Page 1/last page; never tests `/TrimBox`/`/BleedBox` or `Comic Relief` italic. |
| [`test_resize.py`](test_resize.py) | Proportional scaling, aspect-ratio change, page add/drop. | No cover spine-width change test; no rotated-item non-uniform scaling check. |
| [`test_server.py`](test_server.py) | **Entirely skipped unless `MCFX_TEMPLATE` exists** (even auth, share links, trash, backup, comments). Broad end-to-end API coverage with mocked Noodle. | Zero live Noodle tests (EXIF portraits, `?edited=true`, `isTrashed`); zero concurrency/race tests; zero zip-bomb/upload-cap tests; zero SQLite trigger tests; **zero frontend/browser tests** (no Playwright/JS tests for `app.js`, `draw.js`, `layouts.js`, `view.js`, preflight, Safari/Firefox/mobile). |

**Highest-Leverage Missing Automated Tests:**
1. Committed synthetic `.mcfx` test fixture so `test_mcfx_writer.py` and `test_server.py` run unconditionally in CI.
2. Multi-page, multi-worker JPG export test with text on 20+ pages (`workers=4..8`) to verify Pango thread-safety (`F-01`).
3. Pixel-level inner-bleed test for `photoweb` and `own` (`inner=True`) verifying non-white inner bleed on Page 1, last page, and contrasting facing pages (`F-02`), plus `cover='ends'` front/back centering (`F-06`).
4. EXIF orientation 5–8 + Display P3 + CMYK/Grayscale ICC round-trip tests across `printable()`, `adjust.apply()`, `pdf_writer`, and `_facts()` (`F-08`, `F-11`).
5. Docker-built smoke test verifying SVG `<text>` rendering and all 10 print fonts + italic variants (`F-05`, `F-17`).
6. Security regression tests: backup zip-bomb / upload limit (`F-04`), SQLite trigger `.mcfx` rejection (`F-15`), reverse-proxy header without `APP_PASSWORD` (`F-14`).
7. Lightweight JS unit tests (via `node --test`) for `layouts.js` (`focus`, `divide`, `chapters`), `facesIn`/`onFold`, and `problems()` preflight logic.

---

## 4. Prioritized Remediation Plan

### Phase 1: Security, Data Integrity & Print Blockers (Must complete before any paid print order or network exposure)
1. **Serialize Pango calls with `_lock`** in [`pdf_writer.py`](pdf_writer.py#L89-L139) (`F-01`).
2. **Fix `inner=True` inner-bleed extension** in [`pdf_writer.py`](pdf_writer.py#L286-L314) / [`exporter.py`](exporter.py#L145-L156) (`F-02`).
3. **Make persistence crash-safe & race-free:** unique temp files + `fsync` (file & dir) in [`safekeeping.write`](safekeeping.py#L23-L26), use it for `export.json` and `art/*.json`, and lock/serialize `delete`/`restore`/`layouts` mutations (`F-03`).
4. **Cap backup upload & cumulative extracted size/entry count** in [`server.restore`](server.py#L672-L687) and [`safekeeping.unpack`](safekeeping.py#L97-L112) (`F-04`).
5. **Install bundled print fonts into `/usr/local/share/fonts/` + `fc-cache -f` in `Dockerfile`** and register them in `svg.py` (`F-05`).
6. **Harden security:** upgrade `pillow>=13.1.0`, reject SQLite triggers/views in `.mcfx` (`F-15`), pin validated IP in `artwork.download` against DNS rebinding, block unauthenticated reverse-proxy access (`X-Forwarded-For`), and add Basic Auth / comment rate limiting (`F-14`).

### Phase 2: WYSIWYG Parity & Export Fidelity (Depends on Phase 1 font & bleed fixes)
1. **Fix cover spine geometry:** display actual spine band in editor, exclude spine from `area('cover', 'left'|'right')` (`F-06`), and rescale cover items piecewise across back/spine/front in `resize.fit`; clear `print` on `change_product` (`F-13`).
2. **Fix EXIF orientation & face-aware preflight:** apply EXIF orientation in `_facts()`, stop overwriting missing `p.w`/`p.h` with preview dimensions (`F-08`); clip `facesIn()` to trimmed sheet bounds, rotate face boxes in `onFold()`, and check full cover spine width (`F-09`).
3. **Upgrade preflight accuracy:** evaluate DPI/overflow at `project.print` dimensions, check inner gutter/spine safe margins, and run Pango unknown-glyph + overflow checks before export (`F-10`).
4. **Fix ICC color pipeline:** convert CMYK/Grayscale/wide-gamut images to sRGB in `printable()` and embed sRGB ICC profile; fix `LA`+Grayscale ICC in `adjust._srgb` (`F-11`); consider float/reordered matrix+LUT to prevent 8-bit clipping (`F-18`).
5. **Verify & align Pixum `.mcfx` and PDF boxes:** run Section 5.3 in live Pixum Fotowelt to fix `gap="10"`, `shadowAngle`, corner clamp, trailing `\n`, explicit SQLite column `INSERT` (`F-07`, `F-20`); add `/TrimBox`/`/BleedBox` and sRGB `OutputIntent` to PDF exports (`F-12`).
6. **Harden Noodle client:** add bounded retries on `/original`, separate `404`/`isTrashed` from transient errors in `check_photos`, fix all-deleted `lost` logic (`F-16`).

### Phase 3: Cross-Browser, Performance & Polish (Can run in parallel after Phase 2 geometry changes)
1. **Cross-browser & touch fixes:** `checkVisibility()` fallback, `Comic Relief` italic resolution, `touch-action: none` on rulers/guides, pointer-based page reorder & mobile crop button, `edgeMode="duplicate"` + `isolation: isolate` for Safari SVG filters, `navigator.clipboard` copy (`F-17`, `F-26`).
2. **Large-book performance:** add `loading="lazy"` to strip/overview thumbnails, incremental `#strip` updates, debounce `visibilitychange` `checkPhotos()`, stop auto-saving on passive album open, clear `wheelTimer` on undo, avoid `tidy()` breaking strip filters (`F-22`).
3. **Memory & SVG fixes:** cap `svg.py` initial render size (`F-21`), reduce `_pixels()`/`_surface()` peak RAM, warn when JPG exceeds shop MB limit, stream artwork uploads/downloads to disk (`F-19`), and fix backup `art/*` binary validation + `go_back` `print`/timestamp collision (`F-23`).

### Phase 4: Test Harness & Docker Hardening
1. Commit a minimal synthetic `.mcfx` fixture and implement the 7 high-leverage tests listed in the Verification Gap Analysis.
2. Add FastAPI `lifespan` startup temp cleanup (`work-*`, `restore-*`) and clean `httpx` shutdown, add unauthenticated `/healthz` + Docker `HEALTHCHECK`, redact `/share/` tokens from Uvicorn access logs, and document `--workers 1` (`F-24`, `F-26`).

---

## 5. Real-World Validation Protocol (For Currently Untested Areas)

Execute this checklist sequentially before placing your first paid print order.

### 5.1 Docker Clean Build & Font Verification
1. Build from scratch: `docker compose build --no-cache` and start with `APP_PASSWORD` set.
2. Verify installed fonts and Pango visibility inside the running container:
   - `docker compose exec noodle-pixum fc-list : family style` — confirm all 10 print families appear (and note whether `Comic Relief` has italic or synthetic oblique).
   - Run a one-liner rendering an SVG containing `<text font-family="sans-serif">Hello 123</text>` through `python /app/svg.py` inside the container and inspect the resulting PNG to verify text is visible (not blank/tofu).
3. Verify Pillow codecs inside the container (`JPEG`, `PNG`, `WEBP`, `HEIF`, `TIFF`, `ImageCms` / `liblcms2`).
4. Simulate a crash mid-export (`docker compose kill` while exporting) and verify whether `work-*` temp files remain on `/data` and whether `project.json` opens cleanly afterward.

### 5.2 Live Noodle Gallery Connection (Including Rotated Portraits & Edits)
1. Connect to your real Noodle Gallery instance with a read-only API key (`album.read`, `asset.read`, `asset.view`, `asset.download`, `face.read`).
2. Prepare a test album in Noodle containing:
   - An **iPhone portrait photo** (HEIC or JPEG with EXIF Orientation `6` or `8` and Display P3 ICC profile) with a face near the top edge.
   - A **photo edited inside Noodle** (cropped or rotated via Noodle's editor) to verify whether `/api/assets/{id}/original?edited=true` returns the edited full-resolution image and whether editing it again in Noodle changes `updatedAt`/`thumbhash` enough to bust `prints/` cache.
   - A **RAW photo** (e.g., `.CR2`/`.NEF`/`.DNG`) to confirm graceful fallback to `fullsize` with warning.
   - A **deleted/trashed photo** (and a 1-photo album whose sole photo is deleted) to verify preflight detection.
3. Click **`Fill empty pages`** *before* viewing the portrait photos on the canvas; verify portrait photos are placed in portrait frames and faces are not cut off.
4. Inspect `GET /api/photos/check` response JSON for the rotated portrait: verify `w < h` and that `faces` `[x1, y1, x2, y2]` map to the actual face location in the upright photo.

### 5.3 Opening an Exported `.mcfx` in Pixum Fotowelt
Create a dedicated 1-spread + cover test album with known coordinates and open the exported `.mcfx` in **Pixum Fotowelt** (Windows/macOS). Inspect every one of these elements against the editor screenshot:
1. **Full-bleed edges:** Full-page photo and page background color on Page 1, Spread 2–3, and Cover — verify Fotowelt shows zero white hairline gaps and extends 3 mm (pages) / 10 mm (cover) into bleed.
2. **Borders:** A photo with `borderWidth=3 mm`, `#ff0000` — inspect closely whether Fotowelt renders an unintended **1 mm gap** (`gap="10"`) between the photo and border.
3. **Shadows & Rotation:** Two photos with `shadow=True` — one at `r=0°`, one at `r=35°` and one at `r=180°`. Verify rotation direction (CW), center origin, cropped image alignment inside rotated frame, and shadow direction/intensity.
4. **Rounded corners & Opacity:** Photo with `radius=15 mm`, `opacity=0.6`, and an extreme `radius=200 mm` on a `60×60 mm` frame.
5. **Typography:** Multi-line text boxes (`Arial`, `Georgia`, `Calibri`, `Comic Sans MS`) with `bold`, `italic`, `align=center/right`, `valign=middle/bottom`, special characters (`é € & < > ]]>`), and a trailing newline. Compare exact line breaks and box overflow against the editor.
6. **Color accuracy:** Compare an unadjusted Display P3 iPhone photo, an adjusted photo (`useABK="0"`), and an uploaded transparent PNG/SVG sticker in Fotowelt's preview and order-check preflight (ensure Fotowelt reports zero missing-image or container warnings).

### 5.4 External Print-Shop PDF & JPG Upload Verification
1. **PDF boxes & fonts check (local):** Run `pdfinfo -box export.pdf` and `pdffonts export.pdf` (from `poppler-utils`) to inspect `MediaBox`/`TrimBox`/`BleedBox`, verify all fonts are embedded subsets, and visually inspect rasterized pages with `pdftoppm -png -r 150`.
2. **Multi-page JPG stress test:** Export a 26+ page album with text captions on every spread using **Photoweb** (`inner=True`) and **Photobox** (`inner=False`). Confirm zero server crashes (`F-01`), inspect `001.jpg`, `002.jpg`, `003.jpg`, `026.jpg`, `cover-front.jpg`, and `cover-back.jpg` at 100% zoom for inner-edge white stripes (`F-02`) and cover centering (`F-06`).
3. **Live shop uploader dry run (stop before checkout):**
   - Upload **Saal Digital** interior + cover PDFs to Saal's Professional Zone — verify accepted page count (14 vs 13 spreads), exact mm tolerance, and spine crease alignment.
   - Upload **WhiteWall** / **Blurb** PDFs — check whether missing `/TrimBox` or `/DeviceRGB` triggers preflight errors or warnings.
   - Upload **Flexilivre** PDF — check page-count multiple-of-4 behavior and whether `bleed=0` leaves white trim risk in their 3D preview.
   - Confirm Display P3 iPhone photos match sRGB color vibrancy in the shop previews (no dull/desaturated colors).

### 5.5 Safari, Firefox & Mobile Browser Passes
Test on **macOS Safari**, **Firefox**, **iOS Safari (iPhone/iPad)**, and **Android Chrome**:
1. **Editor core:** Open an album, adjust exposure/saturation/sharpness sliders on a rotated photo with `radius > 0` and `borderWidth > 0`. Verify sharp (Retina) rendering, intact corner clipping, and no dark edge halos around sharpened photos.
2. **Keyboard & accessibility:** Press `Tab`, `Enter`, `Escape`, `Ctrl/Cmd+Z` across canvas items and `#panel` (especially on Safari/WebKit). Verify `#tab-photos` / `#tab-art` active styling and zero console errors.
3. **File pickers & dialogs:** Test uploading `.mcfx` on iOS/macOS Safari (`accept=".mcfx"`), uploading `.heic`/`.svg` artwork, copying the Share link (`#link-copy`), and triggering a 2-window `409 Conflict` modal.
4. **Touch workflows:** On phone/tablet, test moving/resizing/rotating an item, dragging a ruler guide, entering crop/zoom mode, and reordering spreads in "All pages".
5. **Shared link view (`/share/<id>/<secret>/`):** Open in a private/incognito window on mobile Safari & Firefox (without logging in), scroll all spreads, verify fonts/adjustments match the editor, and submit a comment.
