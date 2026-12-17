"""Exercise saved artifacts, not the builder's in-memory status. Offline fixtures only."""
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

from PIL import Image
from pptx import Presentation

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "scripts"))
import deck
import review


def shape(slide, name):
    return next(s for s in slide.shapes if s.name == "P2D." + name)


class SavedDeck(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.out = Path(t.name)
        self.ppt = self.out / "presentation.pptx"
        self.plan = json.loads((BASE / "examples/plan.json").read_text(encoding="utf-8"))
        self.pages = self.plan["slides"]

    def read(self):
        return review.review(self.plan, self.out, render=False, root=self.out)

    def build(self):
        deck.build(self.plan, self.out, self.out)
        result = self.read()
        self.assertEqual(result["errors"], [])
        return result

    def test_native_text_and_locator(self):
        self.pages[0]["uncertainty"] = ["pending\ncheck"]
        self.build()
        doc = Presentation(self.ppt)
        s = doc.slides[0]
        shape(s, "title").text += "!"
        shape(s, "source").text = "p.9"
        frame = s.notes_slide.notes_text_frame
        frame.text = frame.text.replace("p. 1", "p. 9")
        shape(doc.slides[2], "caption").text = "Table 99"
        doc.save(self.ppt)
        errors = " ".join(self.read()["errors"])
        for key in ("title", "source", "native notes", "P2D.caption"):
            self.assertIn(key, errors)

    def test_dual_picture_and_flow(self):
        for color in ("red", "blue"):
            Image.new("RGB", (640, 320), color).save(self.out / (color + ".png"))
        self.pages[0].update(image=dict(path="red.png", caption="panel A", evidence="A"),
                             image2=dict(path="blue.png", caption="panel B", evidence="B"))
        self.pages[1].update(flow=["A", "B", "C"], caption="Diagram")
        a, b = self.build()["slides"][:2]
        self.assertEqual(a["image2_sha256"], hashlib.sha256((self.out / "blue.png").read_bytes()).hexdigest())
        self.assertEqual((b["flow_nodes"], b["flow_connectors"]), (3, 2))
        doc = Presentation(self.ppt)
        shape(doc.slides[0], "caption2").text = "wrong"
        shape(doc.slides[1], "flow.0").text = "wrong"
        shape(doc.slides[1], "connector.1").element.xpath(".//a:endCxn")[0].set("id", "999")
        doc.save(self.ppt)
        (self.out / "blue.png").write_bytes((self.out / "red.png").read_bytes())
        errors = " ".join(self.read()["errors"])
        for key in ("caption2", "flow.0", "connector 1", "image2"):
            self.assertIn(key, errors)

    def test_chart_workbook_and_axis_independent_of_cache(self):
        self.pages[2].pop("table")
        self.pages[2].update(chart=dict(type="line", unit="ms", categories=["A", "B", "C"],
                                       series=[dict(name="scan", values=[18, None, 39])]))
        self.build()
        doc = Presentation(self.ppt)
        chart = shape(doc.slides[2], "chart").chart
        chart.value_axis.axis_title.text_frame.text = "s"
        part = chart.part.chart_workbook.xlsx_part
        buffer = io.BytesIO()
        with ZipFile(io.BytesIO(part.blob)) as src, ZipFile(buffer, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    data = data.replace(b">18<", b">81<")
                dst.writestr(name, data)
        part.blob = buffer.getvalue()
        doc.save(self.ppt)
        result = self.read()
        self.assertEqual(result["slides"][2]["chart_values"][0]["values"], [18, None, 39])
        self.assertIn("workbook", " ".join(result["errors"]))
        self.assertIn("axis unit", " ".join(result["errors"]))

    def test_template_and_starter_changes(self):
        template = self.out / "template.pptx"
        Presentation().save(template)
        self.plan["template"] = template.name
        self.pages[0].update(layout=1, slots={"title": 0, "body": 1})
        self.build()
        path = self.ppt.rename(self.out / "starter.pptx")
        self.plan["starter"] = path.name
        for n, page in enumerate(self.pages, 1):
            page.update(original=n)
        self.pages[0].update(relayout=True, edits={"#2": {"find": "日志", "replace": "记录"}})
        self.pages[2].pop("table")
        self.pages[2].update(edits={"P2D.table": {"cell": [1, 1], "text": "16 ms"}})
        self.build()
        self.assertEqual(review.compare_starter(path, self.ppt, self.plan)["errors"], [])
        doc = Presentation(self.ppt)
        doc.slides[0].slide_layout.name = "changed"
        doc.slides[0].shapes.title.text += "!"
        shape(doc.slides[2], "table").table.cell(2, 1).text = "99"
        doc.save(self.ppt)
        self.assertIn("layout differs", " ".join(self.read()["errors"]))
        delta = review.compare_starter(path, self.ppt, self.plan)
        for key in ("outside replacement", "beyond requested"):
            self.assertIn(key, " ".join(delta["errors"]))

    def test_no_signature_only_render(self):
        self.build()
        (self.out / "presentation.pdf").write_bytes(b"%PDF-1.7\n%%EOF")
        self.assertFalse(self.read()["rendered"])
        detail = review._page_detail(100, 80, [(5, 4, 98, 77, "ok"), (2, 4, 101, 20, "cut")])
        self.assertEqual(detail["pdf_edge_text"], [{"text": "cut", "margin_pt": -1}])

    def test_blank_raster_and_pdf_order(self):
        # A plausible page count and extractable text do not prove visible content.
        expected = [["Shared footer", "First observation"], ["Shared footer", "Second observation"]]
        self.assertEqual(review._page_order(expected, ["First observation", "Second observation"]), [])
        self.assertEqual(review._page_order(expected, ["Shared footer", "Shared footer"]), [])
        def fixture(pdf, folder, details):
            paths = [folder / f"p{n}.png" for n in range(2)]
            for path in paths:
                Image.new("RGB", (160,90), "white").save(path)
            return ["Second observation", "First observation"], set(), paths, "synthetic test", set()
        report = dict(slides=[{"font_names":[]}, {"font_names":[]}], warnings=[], errors=[], size_pt=[160,90])
        with patch.object(review, "_read_pdf", fixture):
            review._compare_pdf(self.out / "sample.pdf", report, expected, None)
        errors = " ".join(report["errors"])
        self.assertIn("order mismatch", errors)
        self.assertIn("blank raster", errors)

    def test_logo_bytes_checked_even_if_template_xml_is_identical(self):
        from pptx.opc.constants import RELATIONSHIP_TYPE as RT
        from pptx.oxml.ns import qn
        from pptx.util import Pt
        from copy import deepcopy
        for color in ("red", "blue"):
            Image.new("RGB", (12, 12), color).save(self.out / (color + ".png"))
        doc = Presentation()
        slide = doc.slides.add_slide(doc.slide_layouts[6])
        logo = slide.shapes.add_picture(str(self.out/"red.png"), Pt(2), Pt(2))
        xml = deepcopy(logo.element)
        blip = xml.xpath("./p:blipFill/a:blip")[0]
        media = slide.part.related_part(blip.get(qn("r:embed")))
        blip.set(qn("r:embed"), doc.slide_master.part.relate_to(media, RT.IMAGE))
        doc.slide_master.shapes._spTree.append(xml)
        self.plan["template"] = "template.pptx"
        doc.save(self.out / self.plan["template"])
        self.build()
        doc = Presentation(self.ppt)
        rel = next(r for r in doc.slide_master.part.rels.values() if r.reltype == RT.IMAGE)
        rel.target_part.blob = (self.out / "blue.png").read_bytes()
        doc.save(self.ppt)
        self.assertIn("master or theme", " ".join(self.read()["errors"]))


if __name__ == "__main__":
    unittest.main()
