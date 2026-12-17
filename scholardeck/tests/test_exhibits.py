"""Synthetic native exhibits only. No office binary or fixture required."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from exhibits import NS, create_chart, create_table, verify_chart, verify_table


BOX = (31, 47, 528.25, 270.5)
STYLE = {"font": "", "size": 14, "min_size": 12, "ph": {"type": "obj", "idx": "2"}}
CHART = "ppt/charts/chart7.xml"
BOOK = "ppt/embeddings/ScholarChart7.xlsx"


def chart(d):
    return create_chart(d, BOX, 8, "Measurement", STYLE, "rId9", 7)


class ExhibitsTest(unittest.TestCase):
    def test_fixture_inheritance(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
        from make_template import make
        from office import Package, box, ph, shapes, xml
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test.pptx"
            make(p)
            package = Package(p)
            self.assertEqual(package.dims, (960, 540))
            self.assertEqual(len(package.masters), 1)
            self.assertEqual(len(package.layouts), 4)
            for layout in package.layouts:
                self.assertEqual(layout["master_part"], package.masters[0])
                self.assertIn("FIELD LAB", [k["text"] for k in layout["fixed"]])
                if layout["layout"]:
                    self.assertTrue({"ftr", "sldNum", "title"} <= {s["type"] for s in layout["slots"]})
                    title = next(s for s in shapes(xml(package.data[layout["part"]])) if ph(s)["type"] == "title")
                    self.assertIsNone(box(title))
                    inherited = next(s["box"] for s in layout["slots"] if s["type"] == "title")
                    self.assertLess(inherited[0] + inherited[2], layout["fixed"][0]["box"][0])

    def test_table_cells_and_extent(self):
        d = {"rows": [["组别", "x (µm)", "y"], ["A\nPA", 1.2, "-2.50 ± 0.1"], ["B", 0, "—"]]}
        frame, issues = create_table(d, BOX, 3, "Example", STYLE)
        self.assertEqual(issues, [])
        self.assertEqual(verify_table(frame, d), [])
        self.assertEqual(frame.find(".//p:ph", NS).get("idx"), "2")
        self.assertEqual(sum(int(x.get("w")) for x in frame.findall(".//a:gridCol", NS)), round(12700 * BOX[2]))
        self.assertEqual(sum(int(x.get("h")) for x in frame.findall(".//a:tr", NS)), round(12700 * BOX[3]))
        frame.find(".//a:t", NS).text = "edited"
        self.assertEqual(verify_table(frame, d)[0]["level"], "FAIL")

    def test_table_limits_are_visible(self):
        d = {"rows": [["ID", "结果"], ["identifier" * 3, "复核" * 35]]}
        frame, issues = create_table(d, (4, 8, 118, 40), 3, "Example", STYLE)
        self.assertIn("table_fit", [i["code"] for i in issues])
        self.assertEqual(verify_table(frame, d), [])
        self.assertTrue(all(int(p.get("sz")) >= 1200 for p in frame.findall(".//a:rPr", NS)))
        with self.assertRaises(ValueError):
            create_table({"rows": [["x"], ["y", "z"]]}, BOX, 3, "Example", STYLE)
        with self.assertRaises(ValueError):
            create_table({"rows": [["x"]], "widths": [0]}, BOX, 3, "Example", STYLE)

    def test_chart_relationships_formulas_and_cache(self):
        for kind in ("bar", "column", "line"):
            with self.subTest(kind=kind):
                d = {"kind": kind, "categories": ["A组", "B组"], "unit": "%",
                     "series": [{"name": "基准", "values": [0, -1.55]}, {"name": "试验", "values": [15, 0.5]}]}
                frame, parts, types, issues = chart(d)
                self.assertEqual(issues, [])
                self.assertEqual(verify_chart(parts[CHART], parts[BOOK], d), [])
                self.assertEqual(frame.xpath(".//c:chart/@r:id", namespaces=NS), ["rId9"])
                self.assertEqual(set(types), {CHART, BOOK})
                rels = ET.fromstring(parts["ppt/charts/_rels/chart7.xml.rels"])
                self.assertEqual(rels[0].get("Target"), "../embeddings/ScholarChart7.xlsx")
                saved = ET.fromstring(parts[CHART])
                self.assertEqual(saved.xpath(".//c:val/c:numRef/c:f/text()", namespaces=NS),
                                 ["Data!$B$2:$B$3", "Data!$C$2:$C$3"])
                self.assertEqual(saved.xpath(".//c:valAx/c:title//a:t/text()", namespaces=NS), ["%"])
                self.assertEqual(saved.xpath(".//c:numCache/c:pt/c:v/text()", namespaces=NS), ["0", "-1.55", "15", "0.5"])
                self.assertAlmostEqual(float(saved.find(".//c:valAx/c:txPr//a:defRPr", NS).get("sz")), 1400)
                self.assertEqual(parts, chart(d)[1], "Embedded workbook must be reproducible")

    def test_detect_modified_cached_number_or_embedded_cells(self):
        d = {"categories": ["a", "b"], "series": [{"name": "x", "values": [3, 5]}]}
        _, parts, _, _ = chart(d)
        damaged = parts[CHART].replace(b">5</c:v>", b">6</c:v>")
        self.assertIn("B3", verify_chart(damaged, parts[BOOK], d)[0]["detail"])
        d2 = {"categories": ["b", "a"], "series": d["series"]}
        self.assertIn("A2", verify_chart(parts[CHART], chart(d2)[1][BOOK], d)[0]["detail"])
        self.assertEqual(verify_chart(parts[CHART], b"broken", d)[0]["level"], "FAIL")

    def test_chart_gaps_are_not_zero_or_formulas(self):
        d = {"categories": ["=4+1", "3", "甲"], "series": [{"name": "x", "values": [0, None, 2]}]}
        _, parts, _, issues = chart(d)
        self.assertIn("chart_gap", [i["code"] for i in issues])
        self.assertEqual(verify_chart(parts[CHART], parts[BOOK], d), [])
        with zipfile.ZipFile(io.BytesIO(parts[BOOK])) as z:
            sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        self.assertFalse(sheet.xpath("//x:c[@r='B3'] | //x:f", namespaces=NS))
        self.assertEqual(sheet.xpath("//x:c[@r='B2']/x:v/text()", namespaces=NS), ["0"])
        self.assertEqual(sheet.xpath("//x:c[@r='A2']/x:is/x:t/text()", namespaces=NS), ["=4+1"])

    def test_invalid_series_rejected(self):
        for vals in ([1], [True, 0], [float("inf"), 1], [1, "9.3%"], [None, None]):
            with self.subTest(values=vals), self.assertRaises(ValueError):
                chart({"categories": ["x", "y"], "series": [{"name": "a", "values": vals}]})


if __name__ == "__main__":
    unittest.main()
