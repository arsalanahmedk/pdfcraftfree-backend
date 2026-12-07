"""Create real test input files for the PDFCraftFree backend tests.

Run:  .venv/bin/python tests/make_fixtures.py
Outputs land in tests/fixtures/ (real .docx/.xlsx/.pptx/.pdf/.png/.jpg/
.txt/.csv/.rtf, plus .odt/.ods/.odp made by LibreOffice itself).
"""

import csv
import subprocess
from pathlib import Path

from docx import Document
from docx.shared import Pt
from openpyxl import Workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

FIX = Path(__file__).resolve().parent / "fixtures"
FIX.mkdir(parents=True, exist_ok=True)


def make_docx():
    doc = Document()
    doc.add_heading("PDFCraftFree Test Document", level=1)
    p = doc.add_paragraph()
    p.add_run("This is bold text. ").bold = True
    p.add_run("This is italic text.").italic = True
    doc.add_paragraph("Second paragraph with a list below:", style="List Bullet")
    doc.add_paragraph("Item one", style="List Bullet")
    doc.add_paragraph("Item two", style="List Bullet")
    table = doc.add_table(rows=3, cols=3)
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row.cells):
            cell.text = f"R{r+1}C{c+1}"
    doc.add_paragraph("End of test document.")
    doc.save(FIX / "test.docx")


def make_xlsx():
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws.append(["Product", "Qty", "Price"])
    ws.append(["Pen", 10, 1.5])
    ws.append(["Book", 4, 12.0])
    ws.append(["Total", None, "=SUM(C2:C3)"])
    wb.save(FIX / "test.xlsx")


def make_pptx():
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "PDFCraftFree Test Slides"
    slide.placeholders[1].text = "Slide one subtitle"
    slide2 = prs.slides.add_slide(prs.slide_layouts[1])
    slide2.shapes.title.text = "Second Slide"
    slide2.placeholders[1].text = "Bullet A\nBullet B"
    tx = slide2.shapes.add_textbox(Inches(1), Inches(4), Inches(4), Inches(1))
    tx.text_frame.text = "Footer text here"
    prs.save(FIX / "test.pptx")


def make_pdf():
    c = canvas.Canvas(str(FIX / "test.pdf"), pagesize=A4)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(72, 750, "PDFCraftFree Test PDF")
    c.setFont("Helvetica", 12)
    c.drawString(72, 720, "Hello World — page one content.")
    c.drawString(72, 700, "Invoice 12345")
    c.showPage()
    c.drawString(72, 750, "Second page content here.")
    c.save()


def make_images():
    img = Image.new("RGB", (640, 480), (30, 60, 120))
    d = ImageDraw.Draw(img)
    d.rectangle([50, 50, 590, 430], outline=(255, 200, 0), width=6)
    d.ellipse([200, 120, 440, 360], fill=(255, 200, 0))
    d.text((220, 220), "TEST IMAGE", fill=(255, 255, 255))
    img.save(FIX / "test.png")
    img.save(FIX / "test.jpg", quality=92)
    img.save(FIX / "test.webp", quality=90)


def make_text_files():
    (FIX / "test.txt").write_text(
        "Hello from PDFCraftFree\nSecond line of text\nThird line here\n"
    )
    with open(FIX / "test.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Name", "Age", "City"])
        w.writerow(["Ali", 25, "Lahore"])
        w.writerow(["Sara", 30, "Karachi"])
    (FIX / "test.rtf").write_text(
        r"{\rtf1\ansi\deff0 {\fonttbl {\f0 Arial;}}"
        r"\f0\fs24 This is an \b RTF test document\b0  with bold text.\par "
        r"Second line of RTF content.\par}"
    )


def make_office_open_formats():
    """odt/ods/odp via LibreOffice itself, from the real docx/xlsx/pptx."""
    out = FIX / "oo"
    out.mkdir(exist_ok=True)
    for src in ("test.docx", "test.xlsx", "test.pptx"):
        target = {"docx": "odt", "xlsx": "ods", "pptx": "odp"}[src.split(".")[1]]
        subprocess.run(
            ["soffice", "--headless", "--convert-to", target,
             "--outdir", str(out), str(FIX / src)],
            capture_output=True, timeout=120, check=True,
        )
    for f in out.iterdir():
        f.rename(FIX / f.name)
    out.rmdir()


if __name__ == "__main__":
    make_docx()
    make_xlsx()
    make_pptx()
    make_pdf()
    make_images()
    make_text_files()
    make_office_open_formats()
    print("fixtures written to", FIX)
    for f in sorted(FIX.iterdir()):
        print(f"  {f.name:12s} {f.stat().st_size:>8,} bytes")
