# Noodle Pixum

Design photo books with the photos in your own [Noodle Gallery](https://github.com/open-noodle/gallery) (or Immich), and order them from Pixum or another shop. You run it yourself, next to Noodle.

![The editor with a page of an album](docs/editor.webp)

This is not an official product of Pixum, Noodle Gallery or Immich.

## What it does

- **Free page design:** place photos, text, colour blocks and artwork anywhere, with snapping, guides, rulers and layouts you can save.
- **Automatic start:** fill the empty pages with your photos, with chapters by place and date. Faces stay in view where possible.
- **Photo adjustments:** exposure, contrast, shadows, highlights, warmth, saturation, sharpness, and black and white. Your photos in Noodle are never changed.
- **Artwork:** upload your own, or search Wikimedia Commons and Openverse.
- **A check before you order:** photos that are not sharp enough, text that does not fit, faces that are cut off, empty pages and more.
- **Sharing:** a link that lets others look through an album and leave comments, without a password.
- **Safety nets:** undo, earlier versions, a trash and backups.

## Install

You need a Noodle Gallery or Immich server, and Docker with Docker Compose.

1. In Noodle, make an API key with only these permissions: `album.read`, `asset.read`, `asset.view`, `asset.download` and `face.read`. The app also works without `face.read`, but then it cannot keep faces in view.
2. Get the app and its settings file:

   ```bash
   git clone -b main https://github.com/mulderdj/noodle-pixum.git
   cd noodle-pixum
   cp .env.example .env
   ```

3. Fill in `.env`:

   | Setting | What to fill in |
   |---|---|
   | `NOODLE_URL` | The address of Noodle as seen from the container, such as `http://192.168.1.10:2283`. Not `localhost`. |
   | `NOODLE_API_KEY` | The key from step 1. |
   | `APP_PASSWORD` | The password for this app. Needed unless you only use it on the same computer. |
   | `LISTEN` | `127.0.0.1` for this computer only, or `0.0.0.0` to reach the app from other devices. |

   The other settings are optional and explained in the file.

4. Start it with `docker compose up -d --build`, and open `http://localhost:8095` or the address of your server. When it asks you to log in, any user name works.

### Behind a proxy

If you reach the app through a proxy such as Caddy or nginx, set `APP_PASSWORD`; the app refuses to work without it. Only if the proxy asks for a login itself, you can set `ALLOW_UNAUTHENTICATED_PROXY=1` instead. Use https if the app can be reached from the internet.

## Make an album for Pixum

1. In Pixum Fotowelt, choose the size, paper and number of pages, and save the empty book as `.mcfx`.
2. In the app, create an album with that file.
3. Click **Add photos** and choose them from Noodle.
4. Click **Fill empty pages** for a first version, or design each page yourself.
5. Click **Export** and go through the list of things to check.
6. Download the new `.mcfx`, open it in Fotowelt, check every page, and order there.

Line breaks can differ a little in Fotowelt. Text on the spine is best edited there too.

To move an album to another product, use **Change product** in the list of albums. It makes a copy that fits the new book and leaves the old one as it is.

### Good to know in the editor

- Select something to get a small toolbar beside it. Point at an icon to see what it does.
- Click **Layouts** to arrange the photos on a page; your own are at **My layouts**.
- Double-click a photo, or click the crop icon beside it, to choose which part is shown. Scroll to zoom.
- Drag over empty space to select several items. Hold Alt to ignore snapping.
- Drag a guide out of a ruler to line things up on all pages.
- Keep text and faces inside the dotted line. The page is cut on the red line.

## Export for other shops

You still need an empty `.mcfx` book to start an album. Under **Export**, choose the shop and the sizes:

| Shop | What you get |
|---|---|
| Flexilivre | One PDF with the cover as first and last page |
| Saal Digital, WhiteWall, Blurb, another printer | A PDF of the pages and a PDF of the cover |
| Photobox or Albelli, Photoweb | A ZIP with a JPG of every page, to place on their site |

The app says which sizes to copy from the shop's site. Always check the shop's own preview before you pay. PDF and JPG files use free fonts that look like Arial, Georgia and so on; the editor shows the same ones.

## Work with Claude

Claude can arrange pages, choose photos and write texts. It always works in a copy of your album, and everything is off until you switch it on.

1. Open an album and click **Claude**. Switch on **Let Claude work on this album**. Switch on **Also share small photos** too if Claude may look at the pages and photos; without it Claude only gets the layouts, texts, dates and places.
2. Click **Make a key** and copy it. Then click **Download the extension**, open that file with Claude Desktop, and paste the key.
3. Ask, for example, “Look at my album Rome and make the first ten pages calmer”. The result appears in your list of albums as “Rome (Claude)”.

The key only opens albums that are switched on. Claude cannot delete, share or export with it, or change anything in Noodle. What you share goes to Anthropic under the terms of your Claude account.

For Claude Code, with Node 22 or newer and a copy of this repository:

```bash
claude mcp add album-maker -e ALBUM_URL=http://localhost:8095 -e ALBUM_KEY=your-key -- node /path/to/noodle-pixum/claude/server.mjs
```

If a proxy with a login of its own is in front of the app, let it pass `/claude/`, which is protected by the key.

## Back up, restore and update

- **Backup:** click **Download a backup** under the list of albums. It holds all albums, their artwork, comments, earlier versions and saved layouts. Your photos are not in it; they stay in Noodle. The key and the switches for Claude are not in it either.
- **Restore:** choose that file at **Restore a backup**. Albums that still exist are kept, and the restored ones are added next to them.
- **Earlier versions:** the app keeps one for every hour you work, and after a day one a day, for 30 days. Deleted albums stay in the trash for 30 days.
- **Update:** make a backup first, then run `git pull` and `docker compose up -d --build`. Your albums are in the Docker volume `album-data` and stay there.

## What has not been tested yet

The app is tested automatically, and in Chromium against an imitation of Noodle. Not yet tested are a real Noodle server, the Claude apps, opening the result in Fotowelt, uploading to the shops, Safari, Firefox, and real phones. [`CHECKLIST.md`](CHECKLIST.md) lists what to look at. Until then, check every page extra carefully before you order.

## For developers

The server is Python with FastAPI, and the editor is plain JavaScript without a build step. To run the tests:

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest
node --test tests/*.test.mjs
```

The tests need the Cairo, Pango and Fontconfig libraries on your system; the `Dockerfile` shows the Debian packages.

## Licence

[MIT](LICENSE). The fonts in `static/fonts` have licences of their own, which are in the same folders.
