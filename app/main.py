"""
PDFCraftFree backend — file conversion API.

Uploads a file, converts it on the server (LibreOffice headless for
documents, Pillow for images), streams the result back, and deletes
everything. No database, no stored files.

Claimed conversion matrix (only what is tested — see README.md):
  docx, xlsx, pptx, odt, ods, odp, rtf, txt, csv  -> pdf
  pdf -> docx, pptx   (layout is APPROXIMATE — LibreOffice
                       re-flows the PDF; not pixel-perfect)
                       pdf -> xlsx is NOT possible: LibreOffice has no
                       PDF-import filter for Calc, so it is not claimed.
  png, jpg/jpeg, webp -> png, jpg, webp

NOT claimed: audio, video, archives, HEIC, OCR.
"""

import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from PIL import Image

MAX_FILE_SIZE = 50 * 1024 * 1024  # 50 MB
LIBREOFFICE_TIMEOUT = 120  # seconds per conversion

# --- Conversion matrix -------------------------------------------------
# source ext -> {target ext: engine}
_OFFICE_TO_PDF = {"docx", "xlsx", "pptx", "odt", "ods", "odp", "rtf", "txt", "csv"}
_IMAGE_FORMATS = {"png", "jpg", "jpeg", "webp"}

SUPPORTED_SOURCES = sorted(_OFFICE_TO_PDF | {"pdf"} | _IMAGE_FORMATS)

# MIME types for downloads
_MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}

FORMATS = [
    {"source": src, "targets": sorted(targets), "engine": engine, "note": note}
    for src, targets, engine, note in [
        ("docx", ["pdf"], "libreoffice", ""),
        ("xlsx", ["pdf"], "libreoffice", ""),
        ("pptx", ["pdf"], "libreoffice", ""),
        ("odt", ["pdf"], "libreoffice", ""),
        ("ods", ["pdf"], "libreoffice", ""),
        ("odp", ["pdf"], "libreoffice", ""),
        ("rtf", ["pdf"], "libreoffice", ""),
        ("txt", ["pdf"], "libreoffice", ""),
        ("csv", ["pdf"], "libreoffice", ""),
        (
            "pdf",
            ["docx", "pptx"],
            "libreoffice",
            "Layout is approximate — LibreOffice re-flows the PDF; "
            "text is preserved but exact formatting may shift. "
            "PDF to spreadsheet (xlsx) is NOT supported: LibreOffice "
            "has no PDF-import filter for Calc.",
        ),
        ("png", ["jpg", "webp"], "pillow", ""),
        ("jpg", ["png", "webp"], "pillow", ""),
        ("jpeg", ["png", "webp"], "pillow", ""),
        ("webp", ["png", "jpg"], "pillow", ""),
    ]
]

# target -> set of sources that may convert to it
_TARGETS = {}
for row in FORMATS:
    for t in row["targets"]:
        _TARGETS.setdefault(t, set()).add(row["source"])


def _supported_targets(source_ext: str) -> set[str]:
    for row in FORMATS:
        if row["source"] == source_ext:
            return set(row["targets"])
    return set()


# --- App ----------------------------------------------------------------
app = FastAPI(title="PDFCraftFree backend", version="1.0.0")

# CORS: allow * only for local dev. At deploy, set ALLOWED_ORIGINS to the
# real site origin(s), e.g. https://pdfcraftfree.com
_origins = os.environ.get("ALLOWED_ORIGINS", "*")
_allow = ["*"] if _origins.strip() == "*" else [
    o.strip() for o in _origins.split(",") if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allow,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "pdfcraftfree-backend", "version": "1.0.0"}


@app.get("/api/formats")
def formats():
    """Exact supported conversion list — nothing more is claimed."""
    return {
        "max_file_size_mb": MAX_FILE_SIZE // (1024 * 1024),
        "formats": FORMATS,
        "not_supported": ["audio", "video", "archives (zip/rar/7z)", "heic", "ocr"],
    }


# --- Helpers -------------------------------------------------------------
def _safe_ext(filename: str | None) -> str:
    """Extension from the client filename, allowlisted. Never trusted for paths."""
    if not filename or "." not in filename:
        return ""
    return filename.rsplit(".", 1)[-1].lower()


def _convert_libreoffice(src: Path, target: str, workdir: Path) -> Path:
    """Run headless LibreOffice with its own profile dir per request
    (so concurrent requests don't fight over the profile lock)."""
    profile = workdir / "lo-profile"
    profile.mkdir(exist_ok=True)
    env = dict(os.environ, HOME=str(workdir))
    cmd = [
        "soffice",
        "--headless",
        "--norestore",
        f"-env:UserInstallation=file://{profile}",
    ]
    # A PDF opened plainly lands in Draw, which has no export filter to
    # docx/pptx. Force the right import filter so it opens in Writer/Impress.
    if src.suffix.lower() == ".pdf":
        infilter = {"docx": "writer_pdf_import", "pptx": "impress_pdf_import"}.get(target)
        if infilter:
            # NOTE: --infilter needs the = form; as a separate arg soffice
            # rejects it with "Error in option: --infilter".
            cmd += [f"--infilter={infilter}"]
    cmd += [
        "--convert-to",
        target,
        "--outdir",
        str(workdir / "out"),
        str(src),
    ]
    (workdir / "out").mkdir(exist_ok=True)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=LIBREOFFICE_TIMEOUT, env=env
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=504, detail="Conversion timed out (over 120 seconds)."
        )
    out_file = (workdir / "out" / f"{src.stem}.{target}").resolve()
    if proc.returncode != 0 or not out_file.exists() or out_file.stat().st_size == 0:
        detail = (
            f"LibreOffice conversion failed (rc={proc.returncode}). "
            f"stdout: {proc.stdout.strip()[-300:]} "
            f"stderr: {proc.stderr.strip()[-300:]}"
        )
        raise HTTPException(status_code=500, detail=detail)
    return out_file


def _convert_image(src: Path, target: str, workdir: Path) -> Path:
    out_file = workdir / f"converted.{target}"
    try:
        with Image.open(src) as img:
            if target in ("jpg", "jpeg"):
                # JPEG has no alpha — flatten onto white.
                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    if img.mode == "P":
                        img = img.convert("RGBA")
                    bg.paste(img, mask=img.split()[-1])
                    img = bg
                else:
                    img = img.convert("RGB")
                img.save(out_file, "JPEG", quality=92)
            elif target == "png":
                img.save(out_file, "PNG")
            elif target == "webp":
                img.save(out_file, "WEBP", quality=90)
    except Exception as exc:  # invalid image etc.
        raise HTTPException(status_code=400, detail=f"Image conversion failed: {exc}")
    if not out_file.exists() or out_file.stat().st_size == 0:
        raise HTTPException(status_code=500, detail="Image conversion produced no file.")
    return out_file


def _cleanup(path: Path):
    shutil.rmtree(path, ignore_errors=True)


# --- Convert endpoint -----------------------------------------------------
@app.post("/api/convert")
async def convert(
    file: UploadFile = File(...),
    target: str = Form(...),
):
    target = target.lower().lstrip(".")
    source_ext = _safe_ext(file.filename)

    if source_ext not in SUPPORTED_SOURCES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '.{source_ext}'. See GET /api/formats.",
        )
    if target not in _supported_targets(source_ext):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Cannot convert .{source_ext} to .{target}. "
                f"Supported targets for .{source_ext}: "
                f"{sorted(_supported_targets(source_ext))}."
            ),
        )

    workdir = Path(tempfile.mkdtemp(prefix="pdfcraft-"))
    try:
        # Read upload with a hard size cap (50 MB).
        src = workdir / f"input.{source_ext}"
        size = 0
        with open(src, "wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413, detail="File is over the 50 MB limit."
                    )
                fh.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")

        if source_ext in _IMAGE_FORMATS:
            out_file = _convert_image(src, target, workdir)
        else:
            out_file = _convert_libreoffice(src, target, workdir)

        download_name = f"{Path(file.filename).stem}.{target}"
        # Delete input + output only AFTER the file has been streamed.
        resp_bg = BackgroundTasks()
        resp_bg.add_task(_cleanup, workdir)
        return FileResponse(
            out_file,
            media_type=_MIME.get(target, "application/octet-stream"),
            filename=download_name,
            background=resp_bg,
        )
    except HTTPException:
        # Error path: background tasks never run, so clean up here.
        _cleanup(workdir)
        raise
    except Exception as exc:  # pragma: no cover - safety net
        _cleanup(workdir)
        raise HTTPException(status_code=500, detail=f"Conversion failed: {exc}")
