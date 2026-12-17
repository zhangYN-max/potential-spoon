"""Tiny synthetic PDFs exercise the actual offline Poppler path. No Office UI needed."""
from contextlib import contextmanager
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import render


def sample_pdf(path):
    """One editable text label and two rectangles in a 300 by 180 pt PDF."""
    stream = (b"BT /F1 14 Tf 20 145 Td (Evidence 12.5%) Tj ET\n"
              b"0.1 0.6 0.5 rg 30 20 100 80 re f 0 0 0 rg 54 50 15 14 re f\n")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 180] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream"]
    pdf = b"%PDF-1.4\n"
    refs = b"0000000000 65535 f \n"
    for index, obj in enumerate(objs, 1):
        refs += b"%010d 00000 n \n" % len(pdf)
        pdf += b"%d 0 obj\n" % index + obj + b"\nendobj\n"
    trailer = b"xref\n0 6\n" + refs + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n" % len(pdf)
    path.write_bytes(pdf + trailer + b"%%EOF\n")


def spec():
    return {"width": 300, "height": 180, "require_previews": False,
            "slides": [{"shapes": [
                {"kind": "title", "name": "claim", "box": [15, 18, 180, 30],
                 "text": "Evidence 12.5%", "font": "Helvetica", "size": 14},
                {"kind": "picture", "name": "plot", "box": [30, 80, 100, 80]}]}]}


@contextmanager
def fixture():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "示例 paper.pdf"
        sample_pdf(path)
        yield path


class RenderChecks(unittest.TestCase):
    def test_mixed_script_multiplicity_and_geometry(self):
        words = [("图２", 2, 2, 18, 12), ("−5%", 30, 2, 48, 12)]
        ok = render._match("图2 -5%", [0, 0, 50, 15], 10, words)
        self.assertEqual((ok["outside_chars"], ok["missing_chars"]), (0, 0))
        self.assertEqual(render._match("图2 -55%", [0, 0, 50, 15], 10, words)["missing_chars"], 1)
        bad = render._match("图2 -5%", [0, 0, 34, 15], 10, words)
        self.assertEqual(bad["missing_chars"], 0)
        self.assertGreater(bad["outside_chars"], 0)
        self.assertEqual(render._check_font("微软雅黑", [{"name": "MicrosoftYaHei-Bold"}]), True)

    def test_transposed_digits_and_invisible_text(self):
        report = {"issues": []}
        im = render.Image.new("RGB", (300, 180), "white")
        words = [("Evidence", 20, 22, 60, 35), ("21.5%", 65, 22, 100, 35)]
        render._inspect_page(report, 1, 300, 180, words, [], spec()["slides"][0]["shapes"], im)
        codes = {x["code"] for x in report["issues"]}
        self.assertTrue({"PDF_NUMBER_ORDER", "PDF_TEXT_INVISIBLE"}.issubset(codes))
        self.assertNotIn("PDF_TEXT_MISSING", codes)

    def test_same_page_numbers_different_cells(self):
        frame = render.ET.fromstring(
            "<frame><tbl><tblGrid><gridCol w='1'/><gridCol w='2'/></tblGrid>"
            "<tr h='3'><tc><txBody><p><r><t>12</t></r></p></txBody></tc>"
            "<tc><txBody><p><r><t>21</t></r></p></txBody></tc></tr></tbl></frame>")
        cells = render.table_cells(frame, [20, 30, 180, 35])
        self.assertEqual(cells[1]["box"], [80, 30, 120, 35])
        words = [("12", 28, 38, 43, 52), ("21", 88, 38, 103, 52)]
        report = {"issues": []}
        render._check_cells(report, 1, "t", cells, words)
        self.assertFalse(report["issues"])
        cells[0]["text"], cells[1]["text"] = "21", "12"
        render._check_cells(report, 1, "t", cells, words)
        self.assertEqual([(i["level"], i["code"]) for i in report["issues"]],
                         [("FAIL", "PDF_TABLE_CELL")] * 2)

    def test_failure_does_not_return_old_pdf(self):
        with fixture() as pdf, patch.object(render, "_office", side_effect=RuntimeError("simulated")):
            old = pdf.with_name("presentation.pdf")
            pptx = pdf.with_name("presentation.pptx")
            pptx.write_bytes(b"invalid")
            shutil.copyfile(pdf, old)
            result = render.render(pptx, pdf.parent)
            self.assertIsNone(result["pdf"])
            self.assertEqual(result["issues"][0]["code"], "RENDER_FAILED")
            self.assertEqual(old.read_bytes(), pdf.read_bytes())

    @unittest.skipUnless(all(shutil.which(x) for x in ("pdftoppm", "pdffonts", "pdftotext")), "Poppler")
    def test_real_export_chain_after_office(self):
        def fake_office(directory, report, until):
            sample_pdf(directory / "presentation.pdf")
        with fixture() as pdf, patch.object(render, "_office", side_effect=fake_office):
            pptx = pdf.with_suffix(".pptx")
            pptx.write_bytes(b"mock")
            exported = render.render(pptx, pdf.parent)
            self.assertEqual(exported["issues"], [])
            self.assertEqual(exported["previews"], ["previews/slide_001.png"])
            data = spec()
            data["require_previews"] = True
            audit = render.audit(pdf, data)
            self.assertEqual(audit["metrics"]["pdf_pages"], 1, audit)
            self.assertEqual(audit["pages"][0]["fonts"][0]["name"], "Helvetica")
            self.assertEqual({i["code"] for i in audit["issues"]}, {"PDF_FONT_UNEMBEDDED"})
            # Alter a stored preview only. The read-only check must catch it.
            (pdf.parent / exported["previews"][0]).write_bytes(b"broken")
            self.assertIn("PNG_INVALID", {x["code"] for x in render.audit(pdf, data)["issues"]})

    @unittest.skipUnless(all(shutil.which(x) for x in ("pdftoppm", "pdffonts", "pdftotext")), "Poppler")
    def test_wrong_count_size_glyph_font_and_picture(self):
        with fixture() as pdf:
            data = spec()
            data["width"] += 10
            data["slides"].append({"shapes": []})
            title, image = data["slides"][0]["shapes"]
            title.update(text="Evidence 99.9%", font="MissingFace")
            image["box"][0] = 180
            original = pdf.read_bytes()
            issues = render.audit(pdf, data)["issues"]
            self.assertTrue({"PDF_PAGE_COUNT", "PDF_SIZE", "PDF_TEXT_MISSING",
                             "PDF_FIGURE_BLANK", "PDF_FONT_SUBSTITUTION"}.issubset(
                                 {i["code"] for i in issues}), issues)
            self.assertEqual(pdf.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
