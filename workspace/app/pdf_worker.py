"""Reads a PDF in a separate process, using the PDF environment's Python. No GPU, no network.

pdf_worker.py FILE.pdf OUT_FOLDER MAX_PAGES [--mode MODE] [--skip N,N]
pdf_worker.py --prepare     fetches the layout and CPU OCR models, once, during setup
Modes:
  auto    Docling layout on text pages; scanned pages are left for the vision model
  fast    pypdfium2 plain text only (very fast, CPU only)
  layout  Docling layout & tables on text pages (CPU only, no GPU vision)
  ocr     Docling layout & tables + RapidOCR ONNX on every page (CPU only)
  vision  render page pictures only; the vision model reads every page

Prints one JSON object per line.
"""
import argparse
import io
import json
import os
import sys
from pathlib import Path

import pypdfium2

MIN_TEXT = 20        # fewer characters than this means the page is a scan
LONGEST_SIDE = 1800  # pixels
MODES = ("auto", "fast", "layout", "ocr", "vision")


def say(**fields):
    print(json.dumps(fields), flush=True)


def single(document, index):
    new, out = pypdfium2.PdfDocument.new(), io.BytesIO()
    new.import_pages(document, [index])
    new.save(out)
    return out.getvalue()


def docling_reader(use_ocr=False):
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    opts = PdfPipelineOptions(do_ocr=use_ocr, do_table_structure=True)
    if use_ocr:
        opts.ocr_options = RapidOcrOptions(backend="onnxruntime")
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(
        pipeline_options=opts)})
    return lambda data: converter.convert(DocumentStream(
        name="page.pdf", stream=io.BytesIO(data))).document.export_to_markdown(escape_underscores=False)


def main(path, out, max_pages, mode="auto", skip=()):
    try:
        document = pypdfium2.PdfDocument(path)
        count = len(document)
    except pypdfium2.PdfiumError as e:
        locked = "password" in str(e).lower()
        say(error="This PDF is protected by a password." if locked else
            "This file cannot be opened as a PDF.")
        return
    if not count:
        say(error="This PDF has no pages.")
        return
    if count > max_pages:
        say(error=f"This PDF has {count} pages. The limit is {max_pages}.")
        return
    say(pages=count)
    plain = {}
    for i in range(count):
        page = document[i]
        text = "" if mode == "vision" else page.get_textpage().get_text_bounded().strip()
        picture = Path(out) / f"page-{i + 1:03d}.png"
        if not picture.exists():
            scale = min(2, LONGEST_SIDE / max(max(page.get_size()), 1))
            page.render(scale=scale).to_pil().convert("RGB").save(picture, "PNG")
        if mode == "vision":
            source = "scan"
        elif mode == "fast":
            source = "fast"
            plain[i] = text
        elif mode == "ocr":
            source = "ocr"
            plain[i] = text
        elif mode == "layout":
            source = "text"
            plain[i] = text
        else:  # auto
            if len(text) >= MIN_TEXT:
                source = "text"
                plain[i] = text
            else:
                source = "scan"
        say(page=i + 1, source=source, plain=text)

    if mode == "vision":
        return
    if mode == "fast":
        for i, text in plain.items():
            if i + 1 in skip:
                continue
            say(page=i + 1, text=text, restore=False)
        return

    read = None
    use_ocr = mode == "ocr"
    for i, text in plain.items():
        if i + 1 in skip:
            continue
        if mode == "layout" and len(text) < MIN_TEXT:
            say(page=i + 1, text=text, restore=False)
            continue
        try:
            read = read or docling_reader(use_ocr=use_ocr)
            result = read(single(document, i)).strip()
        except Exception as e:  # any failure of the layout/OCR tool: the plain text is still there
            print(f"page {i + 1}: {type(e).__name__}: {e}", file=sys.stderr)
            result = ""
        say(page=i + 1, text=result or text, restore=True)


def prepare():
    blank = pypdfium2.PdfDocument.new()
    blank.new_page(200, 200)
    sample = single(blank, 0)
    docling_reader(use_ocr=False)(sample)
    docling_reader(use_ocr=True)(sample)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--prepare":
        prepare()
        sys.exit()
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf")
    parser.add_argument("out")
    parser.add_argument("max_pages", type=int)
    parser.add_argument("--mode", choices=MODES, default="auto")
    parser.add_argument("--skip", default="")
    args = parser.parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"  # otherwise Docling asks the internet for updates
    skip = {int(n) for n in args.skip.split(",") if n.strip()}
    main(args.pdf, args.out, args.max_pages, args.mode, skip)
