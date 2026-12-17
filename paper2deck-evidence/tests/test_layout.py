"""Build and reopen synthetic decks offline, without Office or external assets."""
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import deck


class LayoutTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.spec = dict(id="s", role="method", title="路径比较", evidence=["A", "B"])
        self.plan = dict(slides=[self.spec], evidence=[
            dict(id=i, source="paper", page=n, locator="panel "+i)
            for n, i in enumerate("AB", 1)])

    def build(self):
        self.report = deck.build(self.plan, self.root, self.root)
        self.slide = Presentation(self.root / "presentation.pptx").slides[0]
        self.shapes = {obj.name: obj for obj in self.slide.shapes}
        return self.report["slides"][0]

    def template(self):
        p = Presentation()
        layout = p.slide_layouts[3]
        layout.placeholders[1].name = "OriginalBody"
        layout.placeholders[2].name = "OriginalVisual"
        p.save(self.root / "base.pptx")
        self.plan.update(template="base.pptx", constraints=dict(strict_layout=True))

    def test_paired_images(self):
        for i, key in enumerate(("image", "image2")):
            src = key+".png"
            Image.new("RGB", [(1400, 700), (700, 1400)][i], ("red", "blue")[i]).save(self.root/src)
            self.spec[key] = dict(path=src, caption="panel "+"AB"[i], evidence="AB"[i])
        self.spec["points"] = ["示例"]
        row = self.build()
        x, y, w, h = row["visual_box_emu"]
        for i, suffix in enumerate(("", "2")):
            pic = self.shapes["P2D.image"+suffix]
            cap = self.shapes["P2D.caption"+suffix]
            self.assertEqual(pic.image.blob, (self.root / self.spec["image"+suffix]["path"]).read_bytes())
            self.assertEqual(pic._element.nvPicPr.cNvPr.get("title"), "AB"[i])
            self.assertEqual(cap.text, "panel "+"AB"[i])
            self.assertGreaterEqual(pic.left, x+i*w/2)
            self.assertLessEqual(pic.left+pic.width, x+(i+1)*w/2)
            self.assertAlmostEqual(pic.width/pic.height, (2, .5)[i], places=4)
            self.assertLess(pic.top+pic.height, cap.top)
            self.assertLessEqual(cap.top+cap.height, y+h)
        self.assertEqual(self.shapes["P2D.caption"].top, self.shapes["P2D.caption2"].top)

    def test_flow_connections(self):
        self.spec.update(flow=["输入", "处理", "输出"], caption="方法示意")
        for width in (.86, .23):
            self.spec["boxes"] = {"visual": [.07, .25, width, .6]}
            self.build()
            for i in range(2):
                a, b = [self.shapes[f"P2D.flow.{j}"] for j in (i, i+1)]
                edge = self.shapes[f"P2D.connector.{i}"]
                self.assertEqual(a.shape_type, MSO_SHAPE_TYPE.AUTO_SHAPE)
                self.assertEqual(a.text, self.spec["flow"][i])
                self.assertEqual(edge.shape_type, MSO_SHAPE_TYPE.LINE)
                self.assertEqual(edge.element.xpath(".//a:stCxn/@id"), [str(a.shape_id)])
                self.assertEqual(edge.element.xpath(".//a:endCxn/@id"), [str(b.shape_id)])
                self.assertEqual(edge.element.xpath(".//a:tailEnd/@type"), ["triangle"])
                self.assertTrue(edge.end_x > edge.begin_x if width > .5 else edge.end_y > edge.begin_y)

    def test_named_slots_and_strict_mode(self):
        self.template()
        self.spec.update(layout=3, points=["示例"], flow=["输入", "输出"],
                         slots={"body": "OriginalBody", "visual": "OriginalVisual"})
        row = self.build()
        self.assertEqual(row["slots"], {"title": 0, "body": 1, "visual": 2})
        self.assertEqual(self.slide.placeholders[1].text, "示例")
        self.spec.update(layout=1, slots={})
        with self.assertRaisesRegex(ValueError, "strict_layout"):
            self.build()
        self.spec["style"] = {"strict_layout": False}
        self.assertTrue(self.build()["split"])

    def test_explicit_accent_contrast(self):
        self.spec.update(style={"accent": "FAF8C3"}, flow=["输入", "输出"])
        self.build()
        node = self.shapes["P2D.flow.0"]
        self.assertEqual(str(node.text_frame.paragraphs[0].font.color.rgb), "142E45")
        self.spec.pop("flow")
        self.spec.update(style={"accent": "102637"}, table=[["名称"], ["条件"]])
        self.build()
        header = self.shapes["P2D.table"].table.cell(0, 0)
        self.assertEqual(str(header.text_frame.paragraphs[0].font.color.rgb), "FFFFFF")

    def test_reject_invalid_inputs(self):
        for kw in [dict(flow=["one"]), dict(flow=["A", " "]), dict(flow=["A", "B"], table=[["T"]]),
                   dict(image2={"path": "B.png"}), dict(table=[["A"], []]), dict(master=-1),
                   dict(style={"body_pt": 0}), dict(boxes={"title": [0, 0, 1, float("nan")]})]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.plan["slides"] = [{**self.spec, **kw}]
                self.build()

    def test_shrink_and_preserve_text(self):
        self.spec.update(title="条件"*22, style=dict(title_pt=36, min_pt=18))
        title = self.build()["text"][0]
        self.assertLess(title["final_pt"], 36)
        self.assertGreaterEqual(title["final_pt"], 18)
        self.assertTrue(title["fits"])
        self.spec["style"]["fixed_size"] = True
        self.assertFalse(self.build()["text"][0]["fits"])
        self.assertEqual(self.shapes["P2D.title"].text, self.spec["title"])


if __name__ == "__main__":
    unittest.main()
