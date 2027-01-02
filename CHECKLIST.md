# Checklist for checkpoints 2–4

Tick these off and note the result of each line, with a screenshot where something looks wrong. Skip any shop or device you don't use. Batch 7 of [`PLAN.md`](PLAN.md) starts once all three checkpoints have results.

First update the server: pull `main`, then run `docker compose up -d --build`.

## Checkpoint 2: your real Noodle

Put these in one Noodle album: a portrait iPhone photo with a face near the top, a photo you cropped or rotated in Noodle, a RAW photo, and a photo you can delete.

- [ ] Add the album's photos, and **don't open any page yet**. Click **Fill empty pages**. Is the portrait in a portrait frame, with the face whole?
- [ ] Export. Does the edited photo appear as edited, sharp and in the right colours? Does the RAW photo export with a warning?
- [ ] Edit the same photo again in Noodle and return to the album tab. Does the new version appear there, and also in a new export?
- [ ] Move the spare photo to the trash in Noodle, then click **Export**. Does the check say it is no longer in Noodle?
- [ ] Repeat that with an album whose only photo is in the trash.
- [ ] Run the commands below with your own address, key and photo ID (the ID is in the photo's web address). Run the first two for the portrait, and the last three for the edited photo. Run `assets` once before and once after an extra edit.

```bash
N=https://your-noodle/api; K=your-key; ID=photo-id
curl -s -H "x-api-key: $K" "$N/assets/$ID"
curl -s -H "x-api-key: $K" "$N/faces?id=$ID"
curl -s -H "x-api-key: $K" -D - -o original.jpg "$N/assets/$ID/original?edited=true"
curl -s -H "x-api-key: $K" -D - -o thumb.jpg "$N/assets/$ID/thumbnail?edited=true"
```

Remove your key, any cookies, the location and people's names before you share the output. The `faces` command needs `face.read` on the key.

## Checkpoint 3a: Pixum Fotowelt

Make a small test album with the items below, export it for Pixum and open it in Fotowelt. Compare it with a screenshot of the editor.

- [ ] **Edges:** a full-page photo and a page colour on page 1, pages 2–3 and the cover. Are there any white lines?
- [ ] **Border:** 3 mm red around a photo. Is there a 1 mm gap between photo and border?
- [ ] **Shadow and rotation:** three photos with a shadow, at 0°, 35° and 180°. Are the direction, crop and shadow side the same?
- [ ] **Corners:** one photo with 15 mm corners and 60% opacity, and one 60 × 60 mm photo with 200 mm corners. Do they look the same?
- [ ] **Text:** several lines in Arial, Georgia, Calibri and Comic Sans MS, with bold, italic, centred, right, middle and bottom, plus `é € & < >`. Are the line breaks the same, and is anything cut off?
- [ ] **Colour:** one untouched iPhone photo, one adjusted photo and one transparent PNG or SVG. Do they look the same?
- [ ] Does Fotowelt's own check before ordering show any warnings?
- [ ] Save an empty softcover or booklet as `.mcfx` and create an album from it. Does that work? If not, keep the file.

## Checkpoint 3b: other shops (stop before you pay)

Use an album of at least 26 pages with text on every spread.

- [ ] **All PDFs:** run `pdfinfo -box export.pdf` and `pdffonts export.pdf`, and keep the output.
- [ ] **Saal Digital:** does it accept the number of pages (13 or 14 spreads) and the sizes? Is the spine in the right place?
- [ ] **WhiteWall and Blurb:** are there errors or warnings about the PDF?
- [ ] **Flexilivre:** does it want a multiple of 4 pages? Does the preview show white edges?
- [ ] **Photoweb and Photobox (JPG):** look at `001`, `002`, `003`, `026` and both covers at 100%. Is there a white stripe on the inner edge, and is the cover centred?
- [ ] Do iPhone photos look dull in any shop's preview?

## Checkpoint 4: browsers and phones

Do this in Safari on a Mac, Firefox, Safari on an iPhone or iPad, and Chrome on Android.

- [ ] Rotate a photo, give it round corners and a border, then change exposure, saturation and sharpness. Is it sharp, with clean corners and no light or dark rim?
- [ ] On the computer, do Tab, Enter, Escape and Ctrl/Cmd+Z work on the page and in the side panel?
- [ ] **iPhone:** can you choose an `.mcfx` file when you create an album, or is it greyed out?
- [ ] Does uploading a HEIC and an SVG as artwork work?
- [ ] **Touch:** move, resize and rotate an item, drag a guide out of a ruler, use **Move in the frame**, and use the arrows in **All pages**. Does each one work?
- [ ] Does **Copy** work for the share link?
- [ ] Change the same album in two windows. Does a choice appear, and does it stay open when you press Escape?
- [ ] Open the share link in a private window on a phone. Do all pages look like the editor, and can you send a comment?
