# PDFCraftFree backend

Server-side file conversion API for PDFCraftFree (formerly FreeDocTools).
The site today converts files 100% in the browser; this backend adds what
the browser cannot do — real Office conversions with proper layout via
headless LibreOffice.

**No database, no stored files.** Every upload goes to a temp dir, is
converted, streamed back as a download, and both input and output are
deleted immediately after the response (or immediately on error).

## Endpoints

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/api/health` | `{"status": "ok", ...}` |
| GET | `/api/formats` | Exact supported conversion list + limits |
| POST | `/api/convert` | Multipart `file` + form field `target` → converted file download |

## Conversion matrix (tested — see "Test results" below)

| From | To | Engine | Note |
| --- | --- | --- | --- |
| docx | pdf | LibreOffice | |
| xlsx | pdf | LibreOffice | |
| pptx | pdf | LibreOffice | |
| odt | pdf | LibreOffice | |
| ods | pdf | LibreOffice | |
| odp | pdf | LibreOffice | |
| rtf | pdf | LibreOffice | |
| txt | pdf | LibreOffice | |
| csv | pdf | LibreOffice | |
| pdf | docx | LibreOffice | Layout approximate — text comes back in text boxes, not flowing paragraphs |
| pdf | pptx | LibreOffice | Layout approximate — one slide per PDF page |
| png | jpg, webp | Pillow | |
| jpg / jpeg | png, webp | Pillow | JPEG output flattens transparency onto white |
| webp | png, jpg | Pillow | |

**NOT supported (and the API refuses them with 400):** pdf → xlsx
(LibreOffice has no PDF-import filter for Calc), audio, video,
archives (zip/rar/7z), HEIC, OCR. The old "any file to any file"
wording must not be used — this is the exact list.

## Limits

- File size cap: **50 MB** (413 over that)
- Extension allowlist; unknown types (e.g. `.exe`) rejected with 400
- LibreOffice call timeout: **120 s** (504 if it runs longer)
- Filenames from the client are never used as paths — temp files use UUIDs
- Each request gets its own LibreOffice profile dir, so parallel
  conversions don't fight over the profile lock
- CORS: `ALLOWED_ORIGINS` env var, comma-separated. Default `*` is for
  local dev only — at deploy set it to `https://pdfcraftfree.com`

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# LibreOffice must be installed: sudo apt install libreoffice
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Test it:

```bash
curl http://127.0.0.1:8001/api/health
curl -F "file=@tests/fixtures/test.docx" -F "target=pdf" \
  http://127.0.0.1:8001/api/convert -o out.pdf
```

Full test suite (needs the server running):

```bash
.venv/bin/python tests/make_fixtures.py   # creates real input files
.venv/bin/python tests/run_tests.py http://127.0.0.1:8001
```

## Test results (2026-12-07, LibreOffice 24.2.7.2, local run)

22/22 checks passed:

- docx/xlsx/pptx/odt/ods/odp/rtf/txt/csv → pdf: all PASS — real PDFs
  produced, page counts checked, expected text found in the output
  (e.g. docx→pdf 35,847 bytes / 1 page, pptx→pdf 2 pages).
- pdf → docx: PASS — 6,135-byte valid docx, text preserved in text boxes.
- pdf → pptx: PASS — 11,405 bytes, 2 slides (one per PDF page).
- png/jpg/webp ↔ each other (6 combos): all PASS — output format and
  640×480 size verified with Pillow.
- Error paths: docx → mp3 rejected (400), `.exe` upload rejected (400),
  pdf → xlsx refused (400, honestly not supported).
- Concurrency: 3 parallel docx→pdf conversions all returned 200 with
  identical output; no temp dirs left behind in /tmp.

Two bugs found and fixed during testing (not hidden): `--infilter`
must be passed as `--infilter=writer_pdf_import` (separate-arg form is
rejected by soffice), and a hand-written RTF fixture was malformed
(`\parSecond` ate the word "Second").

## Deploy (Render)

What is still needed — **not done yet**:

1. A Render account + login (free tier is enough).
2. This folder in a Git repo connected to Render (or push the whole
   project and set the root directory to `pdfcraftfree-backend/`).
3. In Render: New → Web Service → choose Docker. `render.yaml` in this
   folder already declares the service (free plan, Docker).
4. Set env var `ALLOWED_ORIGINS=https://pdfcraftfree.com` (the file
   already contains it; confirm it after the domain is bought and live).
5. First deploy takes several minutes (LibreOffice install in the image).
   Note: the Docker image was **not** built/tested locally — this VM has
   no Docker. Render builds it on first deploy; watch that build log.

After deploy, the frontend site must call `POST {BACKEND_URL}/api/convert`
for the server conversions (the browser-side tools stay as-is for the
conversions they already do well). The backend URL goes in the site's
config — it is not hard-coded here.
