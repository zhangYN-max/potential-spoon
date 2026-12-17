"""Perturb a saved revision, holding its original and plan fixed."""
import sys
import tempfile
import unittest
from pathlib import Path
from copy import deepcopy

from pptx import Presentation
from pptx.util import Pt
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import deck
import review


class RevisionChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        self.final = self.out / "presentation.pptx"
        self.start = self.out / "starter.pptx"
        self.paper = dict(id="M", source="sample", page=1, locator="Table 1")
        self.chart = dict(type="column", unit="ms", categories=["a", "b"],
                          series=[dict(name="algorithm", values=[10, 30])])
        common = dict(evidence=["M"], role="result", notes="Keep the unit in mind.")
        source = [
            dict(id="a", title="Measurements", points=["A", "B"], **common),
            dict(id="b", title="Timings", table=[["specimen", "ms"], ["a", "10"], ["b", "30"]], **common),
            dict(id="c", title="Chart", chart=self.chart, **common),
            dict(id="d", title="Protected", **common)]
        deck.build(dict(evidence=[self.paper], slides=source), self.out, self.out)
        doc = Presentation(self.final)
        chart = next(obj for obj in doc.slides[2].shapes if obj.has_chart)
        chart.name = "Times"
        self.chart_id = chart.shape_id
        doc.save(self.start)
        self.pages = [dict(id=s["id"], title=s["title"], original=i, preserve_notes=True,
                           role="result", evidence=["M"]) for i,s in enumerate(source, 1)]
        self.plan = dict(evidence=[self.paper], slides=self.pages, starter=self.start.name)

    def inspect(self):
        readback = review.review(self.plan, self.out, render=False, root=self.out)
        diff = review.compare_starter(self.start, self.final, self.plan)
        return readback, diff, " ".join(readback["errors"] + diff["errors"])

    def build(self):
        deck.build(self.plan, self.out, self.out)
        readback, diff, errors = self.inspect()
        self.assertEqual(errors, "")
        return readback, diff

    def test_partial_text_and_table_protection(self):
        self.pages[0]["edits"] = {"P2D.body": dict(paragraph=1, expect="B", text="Updated")}
        self.pages[1]["edits"] = {"P2D.table": dict(cells=[
            dict(cell=[1,1], text="11"), dict(cell=[2,1], text="31")])}
        _, diff = self.build()
        self.assertEqual([len(p["edited"]) for p in diff["pages"]], [1, 1, 0, 0])
        doc = Presentation(self.final)
        body = next(o for o in doc.slides[0].shapes if o.name == "P2D.body")
        body.text_frame.paragraphs[0].text = "Other"
        table = next(o.table for o in doc.slides[1].shapes if o.has_table)
        table.cell(0,1).text = "s"
        table.cell(2,1).text = "32"
        doc.save(self.final)
        errors = self.inspect()[2]
        for term in ("paragraph differs beyond", "table differs beyond", "wrong table edit at [2,1]"):
            self.assertIn(term, errors)

    def test_chart_formula_and_bounds(self):
        new = deepcopy(self.chart)
        new["series"][0]["values"] = [11, 31]
        selector = f"#{self.chart_id}"
        self.pages[2]["edits"] = {selector:dict(chart=new)}
        saved, _ = self.build()
        self.assertEqual(saved["slides"][2]["edited_charts"][selector]["chart_values"], new["series"])
        doc = Presentation(self.final)
        chart = next(s.chart for s in doc.slides[2].shapes if s.has_chart)
        chart.value_axis.maximum_scale = 30
        chart._element.xpath(".//c:val/c:numRef/c:f")[0].text = "Sheet1!$C$2:$C$3"
        doc.save(self.final)
        errors = self.inspect()[2]
        for term in ("axis excludes", "workbook mismatch", "chart structure"):
            self.assertIn(term, errors)

    def test_hidden_page_added_shape_master_and_notes(self):
        _, diff = self.build()
        self.assertTrue(all(p["source_xml_sha256"] == p["final_xml_sha256"] for p in diff["pages"]))
        doc = Presentation(self.final)
        page = doc.slides[-1]
        page.notes_slide.notes_text_frame.text += "!"
        page._element.set("show", "0")
        page.shapes.add_textbox(Pt(20),Pt(50),Pt(80),Pt(40)).text = "Extra"
        page.shapes[0].left += Pt(12)
        page.slide_layout.slide_master.shapes[0].name = "Changed"
        doc.save(self.final)
        errors = self.inspect()[2]
        for term in ("master", "protected notes", "added objects", "playback", "unrequested change"):
            self.assertIn(term, errors)

    def test_authorised_addition_and_picture_replacement(self):
        for name, size in (("item", (120,60)), ("revised",(90,120))):
            Image.new("RGB", size, "navy").save(self.out / (name+".png"))
        self.pages[3].update(image=dict(path="item.png", caption="Panel A", evidence="M"),
                             boxes={"visual": [.1,.3,.8,.5]})
        _, diff = self.build()
        self.assertEqual(len(diff["pages"][3]["added"]), 2)
        self.start = self.final.rename(self.out / "with-image.pptx")
        self.plan["starter"] = self.start.name
        self.pages[3].pop("image")
        self.pages[3]["edits"] = {"P2D.image":dict(image="revised.png", evidence="M", caption="Panel A")}
        self.build()
        doc = Presentation(self.final)
        pic = next(s for s in doc.slides[-1].shapes if s.name == "P2D.image")
        pic.crop_top = .2
        pic.width += Pt(10)
        doc.save(self.final)
        errors = self.inspect()[2]
        for term in ("cropped", "aspect ratio", "off centre"):
            self.assertIn(term, errors)


if __name__ == "__main__":
    unittest.main()
