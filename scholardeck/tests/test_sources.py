"""Offline public-interface tests. All materials are synthetic, created in memory."""
import json
from pathlib import Path
import shutil
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sources import check, extract, crop_pdf


def tiny_pdf():
    # The two pages deliberately use different content streams.
    items = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
        *(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] "
          b"/Resources << /Font << /F1 5 0 R >> >> /Contents %d 0 R >>" % n
          for n in (6, 7)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for text in [b"Control: 32 trials", b"Figure 1: 78.5% observed"]:
        stream = b"BT /F1 14 Tf 20 145 Td (" + text + b") Tj ET\n"
        items.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
    pdf = b"%PDF-1.4\n"
    xref = b"xref\n0 8\n0000000000 65535 f \n"
    for n, item in enumerate(items, 1):
        xref += b"%010d 00000 n \n" % len(pdf)
        pdf += b"%d 0 obj\n" % n + item + b"\nendobj\n"
    return pdf + xref + b"trailer\n<< /Size 8 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % len(pdf)


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.d = Path(folder.name)

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "Needs Poppler")
    def test_real_pdf_text_and_crop(self):
        pdf = self.d / "实验 data.pdf"
        pdf.write_bytes(tiny_pdf())
        pages = extract(pdf, self.d)
        self.assertEqual(len(pages), 2)
        self.assertIn("78.5%", pages[1])
        out = crop_pdf(pdf, 2, [0, 0, 1, .5], self.d / "panel.png")
        width, height = struct.unpack(">II", out.read_bytes()[16:24])
        self.assertAlmostEqual(4, width / height, places=2)
        with self.assertRaises(ValueError):
            crop_pdf(pdf, 1, [0, -.1, .6, .8], out)

    def test_utf8_bom_and_json_escapes(self):
        path = self.d / "material.json"
        path.write_text(json.dumps({"论文": "结论"}), encoding="utf-8-sig")
        self.assertIn("结论", extract(path, self.d)[0])
        txt = self.d / "run.csv"
        txt.write_text("a,b\n水,3", encoding="utf-8-sig")
        self.assertEqual(extract(txt, self.d), ["a,b\n水,3"])

    def test_docx_rows(self):
        docx = self.d / "doc.docx"
        with ZipFile(docx, "w") as z:
            z.writestr("word/document.xml",
                       '<document xmlns="w"><body><p><r><t>Table 3</t></r></p>'
                       '<tbl><tr><tc><p><r><t>A</t></r></p></tc><tc><p><r>'
                       '<t>−0.85</t></r></p></tc></tr></tbl></body></document>')
        self.assertEqual(extract(docx, self.d), ["Table 3\nA\t−0.85"])

    def test_pptx_slide_order_and_notes(self):
        ppt = self.d / "deck.pptx"
        with ZipFile(ppt, "w") as z:
            z.writestr("ppt/presentation.xml",
                       '<presentation xmlns:r="r"><sldIdLst><sldId r:id="r2"/>'
                       '<sldId r:id="r1"/></sldIdLst></presentation>')
            z.writestr("ppt/_rels/presentation.xml.rels",
                       '<rel><r Id="r1" Target="slides/slide1.xml"/>'
                       '<r Id="r2" Target="/ppt/slides/slide2.xml"/></rel>')
            for num in [1, 2]:
                z.writestr(f"ppt/slides/slide{num}.xml", f"<sld><p><t>S{num}</t></p></sld>")
            z.writestr("ppt/slides/_rels/slide2.xml.rels",
                       '<rel><r Id="r9" Target="../notesSlides/notesSlide9.xml"/></rel>')
            z.writestr("ppt/notesSlides/notesSlide9.xml",
                       '<notes><sp><ph type="body"/><p><t>First!</t></p></sp>'
                       '<sp><ph type="sldNum"/><p><t>Ignore</t></p></sp></notes>')
        self.assertEqual(extract(ppt, self.d), ["S2\n[Speaker notes]\nFirst!", "S1"])

    def test_sheet_cell_positions(self):
        file = self.d / "data.xlsx"
        with ZipFile(file, "w") as z:
            z.writestr("xl/workbook.xml", '<book xmlns:r="r"><sheets><sheet name="s" r:id="id"/></sheets></book>')
            z.writestr("xl/_rels/workbook.xml.rels", '<rel><r Id="id" Target="worksheets/sheet5.xml"/></rel>')
            z.writestr("xl/sharedStrings.xml", '<sst><si><t>Test</t></si></sst>')
            z.writestr("xl/worksheets/sheet5.xml", '<ws><sheetData><row>'
                       '<c r="A2" t="s"><v>0</v></c><c r="C2"><v>7.2</v></c>'
                       '</row></sheetData></ws>')
        self.assertIn("A2=Test\tC2=7.2", extract(file, self.d)[0])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.corpus = {"folder/paper.txt": ["Figure 2(a)\nA   64%\nB 56%\n偏差 −3.2 mg"]}
        self.e = [{"id": "E1", "source": "paper.txt", "page": 1, "locator": "Fig. 2(a)",
                   "quote": "Figure 2(a)\nA 64%\nB 56%"},
                  {"id": "E2", "source": "paper.txt", "page": 1, "locator": "偏差",
                   "quote": "偏差 -3.2 mg"}]
        self.slide = {"kind": "result", "title": "两组结果", "claim": "结果有差异",
                      "notes": "比较两组。", "body": ["图2(a) 中 A 组为 64%", "偏差 −3.2 mg"],
                      "refs": ["E1", "E2"], "bindings": {"body.1": ["E2"]}}

    def result(self):
        report = check({"evidence": self.e, "slides": [self.slide]}, self.corpus)
        json.dumps(report, allow_nan=False)
        return report

    def codes(self):
        return {issue["code"] for issue in self.result()["issues"]}

    def test_quote_page_and_explicit_bindings(self):
        report = self.result()
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["pages"][0]["evidence"][0]["lines"], [1, 3])
        self.assertEqual(report["metrics"]["binding_coverage"], 1)
        self.slide["body"][1] = "56%"
        self.assertIn("VALUE_OR_UNIT", self.codes())

    def test_signed_qty_unit_and_figure_panel(self):
        for t in ("3.2 mg", "−3.2 kg", "−3.8 mg"):
            self.slide["body"][1] = t
            self.assertIn("VALUE_OR_UNIT", self.codes())
        self.slide["body"][0] = "图2(b) 结果"
        self.assertIn("FIGURE_TABLE_MISMATCH", self.codes())
        self.slide["body"][0] = "图3 结果"
        self.assertIn("FIGURE_TABLE_MISMATCH", self.codes())

    def test_misquoted_or_ambiguous_evidence(self):
        self.e[0]["quote"] = "A 54%"
        self.assertIn("QUOTE_MISMATCH", self.codes())
        self.e[0]["page"] = 2
        self.assertIn("SOURCE_PAGE", self.codes())
        self.corpus["other/paper.txt"] = ["A 54%"]
        self.assertIn("SOURCE_NOT_UNIQUE", self.codes())

    def test_row_swaps_and_chart_order(self):
        self.slide["table"] = {"ref": "E1", "rows": [["组", "占比"], ["A", "56%"], ["B", "64%"]]}
        self.assertIn("ROW_VALUE", self.codes())
        self.slide.pop("table")
        self.slide["chart"] = {"ref": "E1", "categories": ["B", "A"],
                               "series": [{"name": "占比", "values": ["64%", "56%"]}]}
        self.assertIn("ROW_VALUE", self.codes())
        self.slide["chart"]["series"][0]["values"].reverse()
        self.assertEqual(self.codes(), set())

    def test_recomputable_pp_and_relative(self):
        calc = {"op": "pp", "operands": [{"ref": "E1", "value": "64%"}, {"ref": "E1", "value": "56%"}],
                "value": "8个百分点"}
        self.slide["calculations"] = [calc]
        self.slide["claim"] = "A 高 8 个百分点"
        self.assertEqual(self.codes(), set())
        calc.update(op="relative_pct", digits=1, value="14.3%")
        self.slide["claim"] = "A 相对高 14.3%"
        self.assertEqual(self.codes(), set())
        calc["value"] = "14.2%"
        self.assertIn("BAD_CALCULATION", self.codes())

    def test_prevent_unmatched_number_suffix(self):
        self.e[0]["quote"] = "4%"
        self.assertIn("QUOTE_MISMATCH", self.codes())
        self.e[1]["quote"] = "3.2 mg"
        self.assertEqual(sum(i["code"] == "QUOTE_MISMATCH" for i in self.result()["issues"]), 2)

    def test_target_unit_headers(self):
        self.slide["chart"] = {"ref": "E1", "categories": ["A", "B"], "unit": "%",
                               "series": [{"name": "占比", "values": [64, 56]}]}
        self.slide["table"] = {"ref": "E1", "rows": [["组", "占比（%）"], ["A", 64], ["B", 56]]}
        self.assertEqual(self.codes(), set())
        self.slide["chart"].pop("unit")
        self.assertIn("UNIT_CONTEXT", self.codes())
        self.slide["chart"]["series"][0]["name"] = "占比 (%)"
        self.assertEqual(self.codes(), set())

    def test_source_percentage_column(self):
        quote = "Group\tAccuracy (%)\nA\t64\nB\t56"
        self.corpus["folder/paper.txt"][0] += "\n" + quote
        self.e[0]["quote"] = quote
        self.assertEqual(self.codes(), set())
        self.e[0]["quote"] = "A\t64\nB\t56"
        self.assertIn("UNIT_CONTEXT", self.codes())

    def test_bad_input_keeps_checking_other_parts(self):
        self.slide.update(chart={"series": []}, table={"rows": [["a"], []]})
        self.slide["body"][1] = "5 kg"
        self.assertTrue({"INVALID_CHART", "INVALID_TABLE", "VALUE_OR_UNIT"} <= self.codes())
        self.assertIn("NO_SLIDES", [i["code"] for i in check({}, {})["issues"]])


if __name__ == "__main__":
    unittest.main()
