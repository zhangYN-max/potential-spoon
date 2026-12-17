"""Round-trip independently generated template variants. No installed Office required."""
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "examples")]
from make_template import make
from office import EMU, NS, Package, box, ident, pack, ph, q, shapes, text, xml
from deck import build
from exhibits import verify_chart
from audit import verify


def narrow_format(src, dest):
    """4:3 target with different theme, slot numbers, and physical width."""
    pkg = Package(src)
    size = pkg.pres.find(q("p:sldSz"))
    size.set("cx", str(720 * EMU))
    size.set("type", "screen4x3")
    for part in pkg.masters + [entry["part"] for entry in pkg.layouts]:
        root = xml(pkg.data[part])
        for tag, attr in (("a:off", "x"), ("a:ext", "cx")):
            for elem in root.iter(q(tag)):
                elem.set(attr, str(round(int(elem.get(attr)) * .75)))
        for slot in root.iter(q("p:ph")):
            if slot.get("idx") in ("1", "2"):
                slot.set("idx", str(6 + int(slot.get("idx"))))
        pkg.data[part] = pack(root)
    theme = pkg.layouts[0]["theme"]
    root = xml(pkg.data[theme])
    root.find(".//a:accent1/a:srgbClr", NS).set("val", "243872")
    pkg.data[theme] = pack(root)
    pkg.save(dest)


class TransferTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.wide = make(self.base / "wide.pptx")
        self.target = self.base / "target.pptx"
        narrow_format(self.wide, self.target)

    def compose(self, name, page, template=None, starter=None):
        folder = self.base / name
        folder.mkdir(exist_ok=True)
        plan = dict(slides=[page], template=(template or self.wide).name, evidence=[], sources={})
        if starter is not None:
            plan["starter"] = str(starter.relative_to(self.base))
            if template is not None:
                plan["template"] = str(template.relative_to(self.base))
        spec = build(plan, self.base, folder, folder, {"pages": [{"evidence": []}]})
        path = folder / "presentation.pptx"
        return path, Package(path), spec

    def test_split_run_edit_and_protection(self):
        page = dict(kind="method", layout=1, title="Soil survey", body=["Keep this text"], notes="Original cue.")
        path, src, _ = self.compose("source", page)
        slide = xml(src.data[src.original[0]])
        title, body = shapes(slide)[:2]
        run = title.find(".//a:r", NS)
        run.find(q("a:t")).text = "Soil su"
        run2 = deepcopy(run)
        run2.find(q("a:t")).text = "rvey"
        run.getparent().append(run2)
        src.data[src.original[0]] = pack(slide)
        src.save(path)
        before = path.read_bytes()
        edit = dict(kind="method", original=1, action="edit", title="Soil samples", protect=[ident(body)],
                    preserve_notes=True, edits=[dict(id=ident(title), before="survey", after="samples")])
        _, out, spec = self.compose("edited", edit, path, path)
        self.assertFalse(spec["issues"])
        self.assertEqual(path.read_bytes(), before)
        result = shapes(xml(out.data[out.original[0]]))
        self.assertEqual(text(result[0]), "Soil samples")
        self.assertEqual(text(result[1]), text(body))
        self.assertEqual(out.notes(out.original[0]), "Original cue.")
        _, placed, _ = self.compose("placed", dict(edit, protect=[], object_boxes={ident(body): [40, 125, 800, 294]}), path, path)
        self.assertEqual(box(shapes(xml(placed.data[placed.original[0]]))[1]), [40, 125, 800, 294])
        with self.assertRaisesRegex(ValueError, "protected"):
            self.compose("protectedbox", dict(edit, object_boxes={ident(body): [40, 125, 800, 294]}), path, path)
        with self.assertRaisesRegex(ValueError, "protected"):
            self.compose("protected", dict(edit, protect=[ident(title)]), path, path)
        with self.assertRaisesRegex(ValueError, "unique"):
            self.compose("stale", dict(edit, edits=[dict(id=ident(title), before="absent", after="?")]), path, path)

    def test_picture_and_target_master(self):
        Image.new("RGB", (1200, 480), (12, 81, 65)).save(self.base / "panel.png")
        page = dict(kind="result", layout=2, title="Signal", body=["First run"],
                    figures=[dict(path="panel.png", caption="Panel A", verified_visual=True)], notes="Explain signal.")
        path, src, _ = self.compose("source", page)
        original = shapes(xml(src.data[src.original[0]]))
        mapped = {ident(original[1]): 7, ident(original[2]): 8}
        action = dict(kind="result", layout=2, action="transfer", original=1,
                      map=mapped, title="Signal", preserve_notes=True)
        _, dest, spec = self.compose("moved", action, self.target, path)
        self.assertFalse(spec["issues"])
        self.assertEqual(src.dims, (960, 540))
        self.assertEqual(dest.dims, (720, 540))
        self.assertEqual(dest.layouts[2]["palette"]["accent1"], "243872")
        part = dest.original[0]
        self.assertEqual(dest.related(part, "slideLayout"), dest.layouts[2]["part"])
        self.assertEqual(dest.notes(part), "Explain signal.")
        moved = shapes(xml(dest.data[part]))
        self.assertEqual([ph(s)["idx"] for s in moved[1:3]], ["7", "8"])
        self.assertIsNone(box(moved[1]))
        cap = box(moved[3])
        self.assertEqual(cap[0], dest.layouts[2]["slots"][2]["box"][0])
        self.assertEqual(cap[2], dest.layouts[2]["slots"][2]["box"][2])
        self.assertLessEqual(box(moved[2])[1] + box(moved[2])[3], cap[1])
        for pkg, pic in ((src, original[2]), (dest, moved[2])):
            x, y, w, h = box(pic)
            self.assertAlmostEqual(w/h, 2.5, places=4)
            self.assertLessEqual(x+w, pkg.dims[0])
            self.assertLessEqual(y+h, pkg.dims[1])
            self.assertIn(pkg.related(pkg.original[0], "image"), pkg.data)
        self.assertEqual(src.data[src.related(src.original[0], "image")], dest.data[dest.related(part, "image")])
        with self.assertRaisesRegex(ValueError, "slot"):
            self.compose("badmap", dict(action, map={ident(original[2]): 88}), self.target, path)

    def test_table_grid_and_caption_reflow(self):
        table = dict(rows=[["Code", "Mean", "SD"], ["A", "8.5", "1.6"], ["B", "9.4", "1.1"]],
                     caption="Table A. Mean and standard deviation.", widths=[1, 2, 3])
        page = dict(kind="result", layout=3, title="Means", table=table, notes="Read by row.")
        path, src, _ = self.compose("source", page)
        objs = shapes(xml(src.data[src.original[0]]))
        tab, cap = ident(objs[1]), ident(objs[2])
        move = dict(kind="result", title="Means", action="transfer", layout=3, original=1, preserve_notes=True)
        for idx, override in enumerate([{}, {tab: [45, 120, 603.5, 305]},
                                        {tab: [45, 120, 603.5, 280], cap: [45, 408, 603.5, 28]},
                                        {cap: [36, 110, 648, 26]}]):
            with self.subTest(override=override):
                action = dict(move, object_boxes=override)
                dest, pkg, spec = self.compose("move" + str(idx), action, self.target, path)
                self.assertFalse(spec["issues"])
                self.assertFalse(verify(dest, self.target, {"slides": [action]}, spec)["issues"])
                frame, caption = shapes(xml(pkg.data[pkg.original[0]]))[1:3]
                ext = frame.find("p:xfrm/a:ext", NS)
                self.assertEqual(sum(int(e.get("w")) for e in frame.findall(".//a:gridCol", NS)), int(ext.get("cx")))
                self.assertEqual(sum(int(e.get("h")) for e in frame.findall(".//a:tr", NS)), int(ext.get("cy")))
                self.assertEqual(text(caption), table["caption"])
                if cap in override:
                    self.assertEqual(box(caption), override[cap])
                else:
                    x, y, w, h = override.get(tab, pkg.layouts[3]["slots"][1]["box"])
                    self.assertEqual(box(caption)[0], x)
                    self.assertEqual(box(caption)[2], w)
                    self.assertAlmostEqual(sum(box(caption)[1::2]), y+h)
                    self.assertAlmostEqual(sum(box(frame)[1::2]), box(caption)[1]-4)
        for bad in [{"99": [0, 0, 2, 2]}, {tab: [20, 20, 710, 240]}, {cap: [0, 20, 0, 12]},
                    {tab: [45, 120, 603, 280], cap: [45, 350, 600, 40]}]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "object_boxes"):
                self.compose("bad", dict(move, object_boxes=bad), self.target, path)

    def test_embedded_workbook_survives_move(self):
        chart = dict(categories=["A", "B"], series=[dict(name="Offset", values=[-2, 1])], unit="mm")
        page = dict(kind="result", layout=3, title="Offset", chart=chart)
        path, _, _ = self.compose("source", page)
        move = dict(kind="result", title="Offset", action="transfer", layout=3, original=1)
        _, pkg, spec = self.compose("moved", move, self.target, path)
        self.assertFalse(spec["issues"])
        part = pkg.related(pkg.original[0], "chart")
        book = pkg.related(part, "package")
        self.assertEqual(verify_chart(pkg.data[part], pkg.data[book], chart), [])
        frame = shapes(xml(pkg.data[pkg.original[0]]))[1]
        self.assertEqual(box(frame), pkg.layouts[3]["slots"][1]["box"])

    def test_missing_picture_is_flagged(self):
        page = dict(kind="result", layout=3, title="Missing", figures=[dict(path="gone.png", caption="Panel")])
        _, pkg, spec = self.compose("missing", page)
        self.assertIn(("FIGURE_FAILED", "FAIL"), [(i["code"], i["level"]) for i in spec["issues"]])
        self.assertIsNone(pkg.related(pkg.original[0], "image"))
        self.assertIn("Missing", pkg.inventory()["slides"][0]["objects"][0]["text"])


if __name__ == "__main__":
    unittest.main()
