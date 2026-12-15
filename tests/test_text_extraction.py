"""Text extraction from library and attached files (blue/tools/documents.py).

One function serves both paths since 2026-12-15: chat attachments
(bluetools.extract_text_from_file delegates to it) and library indexing,
which runs it in a throwaway worker process (extract_text_isolated) so a
crashing PDF parser costs one document, not the server. Every file here is
built in tmp_path.
"""

import importlib.util
import subprocess
import types

import pytest

from blue.tools import documents as docs


def make_pdf(path, text):
    """A one-page PDF with `text` in Helvetica, written by hand."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref)
    path.write_bytes(out)
    return path


def test_plain_text_keeps_its_accents(tmp_path):
    for ext in ("txt", "md", "csv"):
        path = tmp_path / f"notes.{ext}"
        path.write_text("Café, naïve; Москва\nline two", encoding="utf-8")
        assert docs.extract_text_from_file(str(path)) == "Café, naïve; Москва\nline two"


def test_html_comes_back_as_text_without_tags(tmp_path):
    path = tmp_path / "page.html"
    path.write_text("<html><body><h1>Week 3</h1><p>Read <b>Reigeluth</b>.</p>"
                    "<script>var x = 1;</script></body></html>", encoding="utf-8")
    text = docs.extract_text_from_file(str(path))
    assert "Week 3" in text and "Reigeluth" in text and "<p>" not in text


def test_json_and_xml_are_read_as_they_are(tmp_path):
    path = tmp_path / "data.json"
    path.write_text('{"course": "DH399"}', encoding="utf-8")
    assert docs.extract_text_from_file(str(path)) == '{"course": "DH399"}'


def test_rtf_loses_its_markup(tmp_path):
    path = tmp_path / "letter.rtf"
    path.write_text(r"{\rtf1\ansi{\fonttbl\f0\fswiss Helvetica;}\f0\pard Dear Alex,\par Thanks.}",
                    encoding="utf-8")
    text = docs.extract_text_from_file(str(path))
    assert "Dear Alex" in text and "Thanks." in text and "\\par" not in text


def test_pdf_text_is_extracted(tmp_path):
    path = make_pdf(tmp_path / "syllabus.pdf", "Week 3 reading Reigeluth")
    assert "Week 3 reading Reigeluth" in docs.extract_text_from_file(str(path))


def test_a_broken_pdf_reports_an_error_instead_of_raising(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nthis is not a pdf at all")
    assert docs.extract_text_from_file(str(path)).startswith("Error extracting PDF")


def test_a_nul_filled_file_is_refused_before_any_parser_runs(tmp_path):
    """An unclean shutdown leaves files of zeros; pypdf crashed the whole
    server on one (2026-07-04)."""
    path = tmp_path / "zeros.pdf"
    path.write_bytes(b"\x00" * 8192)
    assert "NUL-corrupted" in docs.extract_text_from_file(str(path))


def test_word_documents(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("First paragraph.")
    document.add_paragraph("Second, with Reigeluth.")
    path = tmp_path / "essay.docx"
    document.save(path)
    assert docs.extract_text_from_file(str(path)) == "First paragraph.\nSecond, with Reigeluth."


def test_spreadsheets_by_sheet_and_row_skipping_empty_rows(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Grades"
    sheet.append(["Name", "Mark"])
    sheet.append([None, None])
    sheet.append(["Vilda", 92])
    path = tmp_path / "grades.xlsx"
    book.save(path)
    assert docs.extract_text_from_file(str(path)) == "# Sheet: Grades\nName\tMark\nVilda\t92"


def test_an_image_gives_its_size_for_the_vision_model(tmp_path):
    image = pytest.importorskip("PIL.Image")
    path = tmp_path / "photo.png"
    image.new("RGB", (40, 30), "blue").save(path)
    text = docs.extract_text_from_file(str(path))
    assert text.startswith("[IMAGE FILE") and "Dimensions: 40x30" in text


def test_unsupported_and_missing_files_say_so(tmp_path):
    odd = tmp_path / "thing.xyz"
    odd.write_text("x", encoding="utf-8")
    assert docs.extract_text_from_file(str(odd)) == "Unsupported file type: .xyz"
    assert docs.extract_text_from_file(str(tmp_path / "gone.txt")).startswith("Error reading file")


def test_powerpoint_without_its_library_says_what_to_install(tmp_path):
    if importlib.util.find_spec("pptx") is not None:
        pytest.skip("python-pptx is installed here")
    path = tmp_path / "slides.pptx"
    path.write_bytes(b"PK\x03\x04 not really")
    assert "pip install python-pptx" in docs.extract_text_from_file(str(path))


def test_the_chat_path_uses_the_same_extractor(tmp_path, monkeypatch):
    import bluetools as bt
    path = tmp_path / "a.txt"
    path.write_text("same text", encoding="utf-8")
    assert bt.extract_text_from_file(str(path)) == "same text"
    monkeypatch.setattr(docs, "extract_text_from_file", lambda p: "from the one copy")
    assert bt.extract_text_from_file(str(path)) == "from the one copy"


# --- the isolated worker used for library indexing --------------------------

def test_the_worker_process_extracts_the_same_text(tmp_path):
    path = make_pdf(tmp_path / "reading.pdf", "Isolated extraction works")
    assert "Isolated extraction works" in docs.extract_text_isolated(str(path), timeout=120)
    txt = tmp_path / "plain.txt"
    txt.write_text("Café", encoding="utf-8")
    assert docs.extract_text_isolated(str(txt), timeout=120) == "Café"


def test_a_crashing_worker_costs_one_document_not_the_server(monkeypatch):
    def crashed(*a, **k):
        return types.SimpleNamespace(returncode=3221225477, stdout=b"",
                                     stderr=b"Traceback...\nWindows fatal exception: access violation")
    monkeypatch.setattr(docs.subprocess, "run", crashed)
    assert docs.extract_text_isolated("x.pdf") == \
        "Error: text extraction crashed (Windows fatal exception: access violation)"


def test_a_hung_worker_times_out(monkeypatch):
    def hung(*a, **k):
        raise subprocess.TimeoutExpired(cmd="worker", timeout=5)
    monkeypatch.setattr(docs.subprocess, "run", hung)
    assert docs.extract_text_isolated("x.pdf", timeout=5) == \
        "Error: text extraction timed out after 5s"


def test_helpers_for_uploads(tmp_path):
    assert docs.allowed_file("Syllabus.PDF") and not docs.allowed_file("run.exe")
    assert not docs.allowed_file("noextension")
    (tmp_path / "notes.txt").write_text("a", encoding="utf-8")
    assert docs.ensure_unique_path(str(tmp_path), "notes.txt").endswith("notes_1.txt")
    assert docs.ensure_unique_path(str(tmp_path), "new.txt").endswith("new.txt")
    assert docs.get_file_hash(str(tmp_path / "notes.txt")) == "0cc175b9c0f1b6a831c399e269772661"
