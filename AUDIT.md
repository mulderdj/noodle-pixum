# Audit, 2 January 2027

State of `main` at b4ada73. No code was changed during the audit.

**Main result:** the base is solid and fast, but don't order a book with full-page photos or backgrounds until finding 1 is fixed or ruled out.

## Findings

Size is the expected work: S, M or L.

| # | Severity | Problem | Evidence | Fix | Size |
|---|---|---|---|---|---|
| 1 | Critical | White edges are possible on full-page photos, backgrounds and covers: the export stops exactly at the page edge | Fotowelt's own files run backgrounds 3 mm past the page edge, and cover photos 10 mm | Extend them past the edge and show the cut line | M |
| 2 | High | One damaged photo with an adjustment stops the whole export. Without an adjustment it goes into the book with no warning | Reproduced | Check each photo and name the bad one | S |
| 3 | High | Unsaved work can be lost. After a lost connection, saving is only retried at the next edit. With two windows open, the older one cannot save or return to the album list | Reproduced | Retry automatically; offer "save as copy" | S |
| 4 | High | No backup or older versions; deleting an album is final | Code | Trash, daily versions, backup download | M |
| 5 | Medium | A finished export cannot be downloaded after a restart, though the file still exists | Reproduced | Remember finished exports | S |
| 6 | Medium | Export warnings do not say which photo or link to the page. A full disk is reported as a photo problem | Reproduced | Clickable check before export | M |
| 7 | Medium | Phone layout breaks: album names wrap letter by letter, and the editor is 50 px too wide | Screenshots at 390 px | Fix the layout | S |
| 8 | Medium | Items on the page cannot be selected with the keyboard alone | Tested | Make items focusable | S |
| 9 | Medium | No password is needed unless one is set. By default only the computer running the app can reach it | Code | Require one when `LISTEN` opens the app to the network | S |
| 10 | Low | Package versions are not fixed. Pillow 13.0.0 has CVE-2026-137940 (fixed in 13.1.0), in ImageMath, which the app does not use | pip-audit | Update and pin versions | S |

## Speed

Measured on 4 cores with a stand-in gallery on the same machine, so a home server and network will be slower. Photos were 12 megapixels and 5 MB.

| Test | Result |
|---|---|
| Open an album with 50 / 300 / 1,000 photos | 0.3 / 0.9 / 1.9 s |
| Move the whole-book adjustment slider | 17 ms per step, which is smooth |
| Export 144 photos without / with adjustments | 7 / 27 s |
| Peak server memory during that export | 375 MB |

## Should Pillow be replaced?

No. Each tool read a 12-megapixel JPEG, changed its exposure and saturation, and saved it at quality 95.

| Tool | 1 photo at a time | 2 at a time | 4 at a time | Memory with 4 |
|---|---|---|---|---|
| Pillow (now) | 226 ms | 125 ms | **72 ms** | 553 MB |
| libvips 8.18 | 242 ms | 120 ms | 90 ms | 189 MB |
| Rust (zune-jpeg, jpeg-encoder) | 378 ms | 192 ms | 100 ms | 163 MB |

With sharpening and 4 at a time, Pillow took 175 ms and libvips 202 ms. Rust was not tested with sharpening.

- Pillow's heavy work already runs in compiled C code; Python only gives the orders. About two thirds of the time is reading and writing the JPEG.
- The Rust version was a short test program, not a tuned one. A tuned one could be faster, but would mean rewriting and maintaining the image code.
- The app adjusts 2 photos at a time to save memory. Using 4 would cut that step by roughly 40%, for about 260 MB more memory.
- libvips is the one to switch to if memory becomes the limit, for example on a small NAS or with 50-megapixel photos.

## Photo formats

JPEG (also CMYK, grey and rotated), PNG (also 16-bit and transparent), HEIC, WebP, TIFF and GIF all convert. An unreadable file is rejected.

## Compared with other editors

Based on their websites and reviews, not on using them.

| Feature | Others | This app |
|---|---|---|
| Free placement, snapping, photo adjustments | Common | Yes |
| Photos straight from your own gallery | Not seen | Yes |
| Automatic book | [Mixbook](https://mixbook.com/studio) picks photos, layouts and captions | Basic: fills pages by date |
| Layouts and themes | Mixbook suggests layouts and can swap the theme | 10 fixed layouts, no themes |
| Cut line, rulers, movable guides | [Blurb BookWright](https://downloads.blurb.com/sites/default/files/BookWrightGuide.pdf) | Safe line only |
| Check before ordering | BookWright lists cut-off text and blurry photos | Blurry photos only |
| Text | BookWright flows text between boxes; [Saal](https://saal-digital.com/photo-book) checks spelling | One style per box |
| Spine text, maps, videos | [Pixum Fotowelt](https://pixum.co.uk/photo-book/software) | Add them in Fotowelt |
| Print colour preview | Saal supplies [colour profiles](https://saal-digital.com/service/professional-zone/softproof-and-icc-profile) for Photoshop or Lightroom | No |
| Sharing for feedback | Mixbook; [SmartAlbums](https://albumcrafter.redstonesoftware.dev/blog/best-wedding-album-design-software) has comments and approval | No |

Design services such as Shutterfly's [designer service](https://edutrion.com/blog/best-photo-book-service) and [Align](https://albumcrafter.redstonesoftware.dev/blog/best-wedding-album-design-software) do the work for you: they choose the best photos, make a draft and collect comments. That workflow is worth copying.

## Suggested order

1. **Safe to print:** findings 1, 2, 3 and 5.
2. **Safe to keep:** findings 4, 6, 9 and 10.
3. **Better design:** smarter automatic layouts, your own saved layouts, guides, page overview, text styles.
4. **Sharing and smaller screens:** a read-only link with comments, plus findings 7 and 8.

## Not tested

- Opening an export in Pixum Fotowelt. It may correct the page edges itself; a test export with one full-page photo would show this.
- A real Noodle server. Only some of the calls were compared with its source code.
- Firefox, Safari, RAW photos, wide-colour accuracy, and exporting 1,000 photos.
