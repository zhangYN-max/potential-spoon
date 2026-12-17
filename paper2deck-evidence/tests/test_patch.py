"""Round-trip edits to native objects and test protection against stale plans."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import deck
import review


class PatchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "base.pptx"
        self.dest = self.root / "presentation.pptx"
        doc = Presentation()
        s = doc.slides.add_slide(doc.slide_layouts[6])
        s.notes_slide.notes_text_frame.text = "Preserve these notes"
        box = s.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
        box.name = "summary"
        p = box.text_frame.paragraphs[0]
        p.add_run().text = "Left 23."
        run = p.add_run()
        run.text, run.font.bold = "6% right", True
        box.text_frame.add_paragraph().text = "replace this line"
        tab = s.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(5), Inches(1))
        tab.name = "readings"
        for i, row in enumerate((("x", "y"), ("2", "3"))):
            for j, text in enumerate(row):
                tab.table.cell(i, j).text = text
        p2 = doc.slides.add_slide(doc.slide_layouts[6])
        deck._chart(p2, (Inches(1), Inches(1), Inches(7), Inches(4)),
                    self.data([0, None, 30]), {})
        img = doc.slides.add_slide(doc.slide_layouts[6])
        for name, dims in [("old", (480, 180)), ("new", (180, 360))]:
            Image.new("RGB", dims, "white").save(self.root / (name + ".png"))
        for i in range(2):
            pic = img.shapes.add_picture(str(self.root / "old.png"), Inches(1), Inches(1 + 3*i))
            pic.name = f"picture{i}"
            pic.crop_left = 0.125
        doc.save(self.src)
        self.raw = self.src.read_bytes()
        self.pages = [dict(id=f"s{i}", original=i, preserve_notes=True, evidence=["A"],
                           edits={}, role="result", title="test") for i in (1, 2, 3)]
        self.plan = dict(starter="base.pptx", slides=self.pages,
                         evidence=[dict(id="A", source="paper", page=1, locator="table")])

    def data(self, points):
        return dict(type="column", categories=["a", "b", "c"], unit="ms",
                    series=[dict(name="time", values=points, format="0.0")])

    def build(self):
        self.report = deck.build(self.plan, self.root, self.root)
        self.assertEqual(self.src.read_bytes(), self.raw)
        self.assertEqual(review.compare_starter(self.src, self.dest, self.plan)["errors"], [])
        return Presentation(self.dest)

    def test_text_and_cells(self):
        edits = self.pages[0]["edits"]
        edits.update(summary={"find": "23.6%", "replace": "24.7%"},
                     readings={"cells": [{"cell": [1, 0], "text": "8", "expect": "2"},
                                         {"cell": [1, 1], "text": "7"}]})
        doc = self.build()
        s = doc.slides[0]
        self.assertEqual(s.shapes[0].text, "Left 24.7% right\nreplace this line")
        self.assertTrue(s.shapes[0].text_frame.paragraphs[0].runs[-1].font.bold)
        self.assertEqual([c.text for c in s.shapes[1].table.rows[1].cells], ["8", "7"])
        self.assertEqual(s.notes_slide.notes_text_frame.text, "Preserve these notes")
        self.assertFalse(doc.slides[1].has_notes_slide)
        with ZipFile(self.src) as a, ZipFile(self.dest) as b:
            for name in a.namelist():
                if name.startswith(("ppt/notesSlides/", "ppt/slideMasters/", "ppt/slides/slide2.",
                                    "ppt/slideLayouts/", "ppt/theme/", "ppt/embeddings/")):
                    self.assertEqual(a.read(name), b.read(name), name)
        edits["summary"] = dict(paragraph=1, expect="replace this line", text="updated")
        self.assertEqual(self.build().slides[0].shapes[0].text, "Left 23.6% right\nupdated")

    def test_chart_preserves_format_and_blanks(self):
        data = self.data([12.5, 3, None])
        self.pages[1]["edits"] = {"P2D.chart": {"chart": data}}
        doc = self.build()
        ch = doc.slides[1].shapes[0].chart
        self.assertEqual(list(ch.series[0].values), [12.5, 3, None])
        self.assertEqual(ch.value_axis.axis_title.text_frame.text, "ms")
        change = self.report["slides"][1]["edits"][0]
        self.assertNotEqual(change["before_xlsx_sha256"], change["after_xlsx_sha256"])
        self.assertEqual(review._workbook(ch, data), change["after_xlsx_sha256"])
        old = Presentation(self.src).slides[1].shapes[0].chart
        with ZipFile(BytesIO(old.part.chart_workbook.xlsx_part.blob)) as a, \
                ZipFile(BytesIO(ch.part.chart_workbook.xlsx_part.blob)) as b:
            for entry in a.namelist():
                if entry != "xl/worksheets/sheet1.xml":
                    self.assertEqual(a.read(entry), b.read(entry), entry)

    def test_serializer_only_changes_are_reverted(self):
        # Simulate a producer with different line endings and XML declarations.
        names = {"ppt/slideMasters/slideMaster1.xml", "ppt/slideLayouts/slideLayout7.xml",
                 "ppt/notesSlides/notesSlide1.xml", "ppt/slides/slide3.xml"}
        buf = BytesIO()
        with ZipFile(self.src) as src, ZipFile(buf, "w") as out:
            for name in src.namelist():
                blob = src.read(name)
                if name in names:
                    blob = blob.replace(b"?>", b"?>\r\n")
                out.writestr(name, blob)
        self.raw = buf.getvalue()
        self.src.write_bytes(self.raw)
        self.pages[0]["edits"] = {"summary": {"find": "Left", "replace": "Updated"}}
        self.assertIn("Updated", self.build().slides[0].shapes[0].text)
        self.assertTrue(names.issubset(self.report["preserved_xml_parts"]))
        with ZipFile(self.src) as a, ZipFile(self.dest) as b:
            for name in names:
                self.assertEqual(a.read(name), b.read(name), name)

    def test_replace_image_leaves_shared_picture_alone(self):
        self.pages[2]["edits"] = {"picture0": dict(image="new.png", evidence="A", caption="Fig. A")}
        a, b = self.build().slides[2].shapes
        self.assertAlmostEqual(a.width / a.height, 0.5, places=5)
        self.assertEqual((a.crop_left, b.crop_left), (0, 0.125))
        self.assertEqual(a.image.blob, (self.root / "new.png").read_bytes())
        self.assertEqual(b.image.blob, (self.root / "old.png").read_bytes())
        self.assertEqual(a._element.nvPicPr.cNvPr.get("descr"), "Fig. A")

    def test_invalid_target_must_leave_previous_deck(self):
        self.build()
        last = self.dest.read_bytes()
        for page, edit in [
            (0, {"readings": {"cell": [-1, 1], "text": "x"}}),
            (0, {"readings": {"cells": [{"cell": [0, 1], "text": "x"}]*2}}),
            (0, {"summary": {"paragraph": 1, "text": "x", "expect": "stale"}}),
            (0, {"summary": "x", "#2": "second edit"}),
            (0, {"summary": {"find": "e", "replace": "x"}}),
            (1, {"P2D.chart": {"chart": {**self.data([2, 3, 4]), "unit": "s"}}}),
            (1, {"P2D.chart": {"chart": self.data([-1, 3, 4])}}),
            (1, {"P2D.chart": {"chart": {**self.data([2, 3, 4]), "categories": ["b", "a", "c"]}}}),
        ]:
            with self.subTest(edit=edit):
                self.pages[page]["edits"] = edit
                with self.assertRaises(ValueError):
                    self.build()
                self.assertEqual(last, self.dest.read_bytes())
                self.pages[page]["edits"] = {}
        self.pages[0]["replace_notes"] = True
        with self.assertRaisesRegex(ValueError, "preserve_notes"):
            self.build()


if __name__ == "__main__":
    unittest.main()
