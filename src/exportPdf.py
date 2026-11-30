from pathlib import Path
from tempfile import NamedTemporaryFile
import logging

from PIL import Image
from pica_ids import number_for


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def export_book_pdf(cid, pages):
    import img2pdf

    destination = Path("comics_pdf") / f"{number_for(cid)}.pdf"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as output:
        temporary = Path(output.name)
    try:
        with temporary.open("wb") as output:
            img2pdf.convert(*map(str, pages), outputstream=output)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def export_comic_to_pdf(chapter_dir, pdf_path):
    image_files = sorted(
        path for path in chapter_dir.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )
    if not image_files:
        logging.warning("No images found in %s", chapter_dir)
        return False

    if pdf_path.is_file():
        pdf_time = pdf_path.stat().st_mtime_ns
        if all(path.stat().st_mtime_ns <= pdf_time for path in image_files):
            return True

    images = []
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        for path in image_files:
            with Image.open(path) as source:
                images.append(source.convert("RGB"))
        with NamedTemporaryFile(dir=pdf_path.parent, suffix=".tmp", delete=False) as output:
            temp_path = Path(output.name)
            images[0].save(output, "PDF", save_all=True, append_images=images[1:])
        temp_path.replace(pdf_path)
        print(f"[PDF] exported: {pdf_path}")
        return True
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)
        for image in images:
            image.close()


def scan_and_export_comics_to_pdf(comic_dir=None):
    comics_root = Path("comics")
    if not comics_root.is_dir():
        logging.warning("comics directory not found")
        return False

    comics = [comic_dir] if comic_dir is not None else [
        comic for author in comics_root.iterdir() if author.is_dir()
        for comic in author.iterdir() if comic.is_dir()
    ]
    exported = []
    for comic in comics:
        if not comic.is_dir():
            return False
        destination = Path("comics_pdf") / comic.relative_to(comics_root)
        merged = any(path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES for path in comic.iterdir())
        chapters = [comic] if merged else [path for path in comic.iterdir() if path.is_dir()]
        for chapter in chapters:
            try:
                exported.append(export_comic_to_pdf(chapter, destination / f"{chapter.name}.pdf"))
            except Exception:
                logging.exception("Failed to export PDF for %s", chapter)
                exported.append(False)
    return bool(exported) and all(exported)
