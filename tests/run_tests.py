"""End-to-end tests for the PDFCraftFree backend.

Run:  .venv/bin/python tests/run_tests.py [base_url]
Default base_url: http://127.0.0.1:8001 (start the server first with
`.venv/bin/uvicorn app.main:app --port 8001`).

Every claimed conversion is exercised with a real input file and the
downloaded output is checked itself (PDF page count, extracted text,
spreadsheet values, image size/format). Results print as PASS/FAIL
per conversion and a summary at the end. Exit code 0 only if all pass.
"""

import io
import sys
import zipfile
from pathlib import Path

import httpx
from PIL import Image
from pptx import Presentation
from pypdf import PdfReader

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
FIX = Path(__file__).resolve().parent / "fixtures"
OUT = Path(__file__).resolve().parent / "outputs"
OUT.mkdir(exist_ok=True)

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}  {detail}")


def convert(client: httpx.Client, src: str, target: str):
    path = FIX / src
    with open(path, "rb") as fh:
        r = client.post(
            f"{BASE}/api/convert",
            files={"file": (src, fh, "application/octet-stream")},
            data={"target": target},
            timeout=180,
        )
    return r


def pdf_pages(data: bytes) -> int:
    return len(PdfReader(io.BytesIO(data)).pages)


def pdf_text(data: bytes) -> str:
    return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)


def main():
    with httpx.Client(trust_env=False) as client:  # ignore VM egress proxy vars
        # --- health + formats ------------------------------------------------
        r = client.get(f"{BASE}/api/health", timeout=10)
        check("GET /api/health", r.status_code == 200 and r.json().get("status") == "ok",
              f"-> {r.status_code}")
        r = client.get(f"{BASE}/api/formats", timeout=10)
        fmts = r.json().get("formats", []) if r.status_code == 200 else []
        check("GET /api/formats lists 14 source rows", len(fmts) == 14,
              f"-> {len(fmts)} rows")

        # --- office -> pdf ---------------------------------------------------
        office_pdf = [
            ("test.docx", "Test Document", "bold text"),
            ("test.xlsx", "Pen", "Book"),
            ("test.pptx", "Test Slides", "Second Slide"),
            ("test.odt", "Test Document", "bold text"),
            ("test.ods", "Pen", "Book"),
            ("test.odp", "Test Slides", "Second Slide"),
            ("test.rtf", "RTF test document", "Second line"),
            ("test.txt", "Hello from PDFCraftFree", "Second line"),
            ("test.csv", "Ali", "Karachi"),
        ]
        for src, *needles in office_pdf:
            r = convert(client, src, "pdf")
            if r.status_code != 200:
                check(f"{src} -> pdf", False, f"HTTP {r.status_code}: {r.text[:200]}")
                continue
            out = OUT / f"{Path(src).stem}-{src.rsplit('.', 1)[-1]}.pdf"
            out.write_bytes(r.content)
            try:
                pages = pdf_pages(r.content)
                text = pdf_text(r.content)
                ok = pages >= 1 and all(n in text for n in needles)
                check(f"{src} -> pdf", ok,
                      f"{len(r.content):,} bytes, {pages} page(s), "
                      f"needles found: {[n in text for n in needles]}")
            except Exception as exc:
                check(f"{src} -> pdf", False, f"output not a valid PDF: {exc}")

        # --- pdf -> office (approximate layout) -------------------------------
        r = convert(client, "test.pdf", "docx")
        if r.status_code == 200:
            (OUT / "test-from-pdf.docx").write_bytes(r.content)
            # NOTE: LibreOffice imports PDF text into text boxes, not
            # flowing paragraphs — so check the raw document XML, which
            # is what a user searching/copying in Word would find.
            z = zipfile.ZipFile(io.BytesIO(r.content))
            xml = z.read("word/document.xml").decode("utf-8", "replace")
            check("test.pdf -> docx", "Hello World" in xml and "Invoice 12345" in xml,
                  f"{len(r.content):,} bytes, text in docx XML (text boxes, "
                  f"not flowing paragraphs — approximate layout)")
        else:
            check("test.pdf -> docx", False, f"HTTP {r.status_code}: {r.text[:200]}")

        r = convert(client, "test.pdf", "pptx")
        if r.status_code == 200:
            (OUT / "test-from-pdf.pptx").write_bytes(r.content)
            prs = Presentation(io.BytesIO(r.content))
            n = len(prs.slides)
            check("test.pdf -> pptx", n >= 1, f"{len(r.content):,} bytes, {n} slide(s)")
        else:
            check("test.pdf -> pptx", False, f"HTTP {r.status_code}: {r.text[:200]}")

        # pdf -> xlsx is deliberately NOT claimed: LibreOffice has no
        # PDF-import filter for Calc. Verify the API refuses it honestly.
        r = convert(client, "test.pdf", "xlsx")
        check("test.pdf -> xlsx refused (400, not supported)", r.status_code == 400,
              f"-> {r.status_code}")

        # --- image conversions -------------------------------------------------
        img_cases = [
            ("test.png", "jpg", "JPEG"),
            ("test.png", "webp", "WEBP"),
            ("test.jpg", "png", "PNG"),
            ("test.jpg", "webp", "WEBP"),
            ("test.webp", "png", "PNG"),
            ("test.webp", "jpg", "JPEG"),
        ]
        for src, target, fmt in img_cases:
            r = convert(client, src, target)
            if r.status_code != 200:
                check(f"{src} -> {target}", False, f"HTTP {r.status_code}: {r.text[:200]}")
                continue
            (OUT / f"{Path(src).stem}-to-{target}.{target}").write_bytes(r.content)
            try:
                with Image.open(io.BytesIO(r.content)) as im:
                    ok = im.format == fmt and im.size == (640, 480)
                    check(f"{src} -> {target}", ok,
                          f"{len(r.content):,} bytes, {im.format} {im.size}")
            except Exception as exc:
                check(f"{src} -> {target}", False, f"output not a valid image: {exc}")

        # --- error paths -------------------------------------------------------
        r = convert(client, "test.docx", "mp3")
        check("docx -> mp3 rejected (400)", r.status_code == 400, f"-> {r.status_code}")
        r = client.post(
            f"{BASE}/api/convert",
            files={"file": ("evil.exe", b"MZ fake", "application/octet-stream")},
            data={"target": "pdf"}, timeout=30,
        )
        check("exe upload rejected (400)", r.status_code == 400, f"-> {r.status_code}")

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} passed")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
