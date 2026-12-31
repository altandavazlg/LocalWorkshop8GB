"""Stage 0 PDF test. Run it with the PDF environment's Python:

%LOCALAPPDATA%\\LocalAIWorkshop\\pdf\\env\\Scripts\\python.exe workspace/run_pdf.py [--ocr MODEL]

Pages containing text go to Docling without OCR, scanned pages to Docling with OCR, or with
--ocr to a local Ollama vision model.
"""
import argparse
import base64
import io
import sys
import time
from pathlib import Path

import pypdfium2
from docling.datamodel.base_models import DocumentStream, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

from stage0 import pdf_files, pdf_grade, system
from stage0.clients import Ollama, Stage0Error
from stage0.runlog import RunLog

ROOT = Path(__file__).resolve().parent.parent
PROMPT = ("Transcribe this scanned page exactly as Markdown. Write tables as Markdown tables with "
          "| between cells. Do not add, translate, correct or describe anything.")


def one_page(pdf, index):
    new, out = pypdfium2.PdfDocument.new(), io.BytesIO()
    new.import_pages(pypdfium2.PdfDocument(pdf), [index])
    new.save(out)
    return out.getvalue()


def docling(ocr):
    # The ONNX models are used because PyTorch rejects the other ones as possibly unsafe files.
    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True,
                                 ocr_options=RapidOcrOptions(backend="onnxruntime"))
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    return lambda pdf: converter.convert(
        DocumentStream(name="page.pdf", stream=io.BytesIO(pdf))).document.export_to_markdown()


def vision(model):
    def read(pdf):
        picture = io.BytesIO()
        pypdfium2.PdfDocument(pdf)[0].render(scale=2).to_pil().save(picture, "PNG")
        r = Ollama().chat(model, PROMPT, think=False,
                          images=[base64.b64encode(picture.getvalue()).decode()])
        return r["message"]["content"]
    return read


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ocr", default="docling", help="docling, or an Ollama vision model")
    p.add_argument("--only", help="run only files whose name contains this")
    p.add_argument("--turkish", action="store_true", help="read the extra Turkish scans instead")
    a = p.parse_args()
    out = ROOT / "logs" / "stage0"
    log, folder = RunLog(out), out / "samples" / "pdf"
    folder.mkdir(parents=True, exist_ok=True)
    step = f"pdf:{a.ocr}" + (":turkish" if a.turkish else "") + (f":{a.only}" if a.only else "")
    files = pdf_files.make_turkish() if a.turkish else pdf_files.make()

    def run():
        digital = docling(False)
        scan = docling(True) if a.ocr == "docling" else vision(a.ocr)
        rows = []
        with system.PeakSampler(system.used_mb) as vram, \
                system.PeakSampler(system.ram_used_mb) as ram:
            for name, (pdf, paragraphs, tables, scans) in files.items():
                if a.only and a.only not in name:
                    continue
                (folder / f"{name}.pdf").write_bytes(pdf)
                t0, texts, detected = time.monotonic(), [], []
                for i, page in enumerate(pypdfium2.PdfDocument(pdf)):
                    is_scan = len(page.get_textpage().get_text_bounded().strip()) < 20
                    detected.append(is_scan)
                    texts.append((scan if is_scan else digital)(one_page(pdf, i)))
                text = "\n\n".join(texts)
                (folder / f"{name}-{a.ocr.replace(':', '_').replace('/', '_')}.md").write_text(
                    text, encoding="utf-8")
                row = {"file": name, "seconds": round(time.monotonic() - t0, 1),
                       "scans_detected": detected == scans,
                       **pdf_grade.grade(paragraphs, tables, scans, text)}
                row["passed"] = row["passed"] and row["scans_detected"]
                rows.append(row)
                log.event(step, "file", **row)
        if a.ocr != "docling":
            Ollama().unload_all()
        return {"ocr": a.ocr, "files": rows, "vram_peak_mb": vram.peak, "ram_peak_mb": ram.peak,
                "passed": bool(rows) and all(r["passed"] for r in rows)}
    try:
        return 0 if log.run(step, run)["passed"] else 1
    except (Stage0Error, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
