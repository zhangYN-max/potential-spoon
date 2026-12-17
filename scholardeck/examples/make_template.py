"""Generate the synthetic 'Field Lab' template fixture. No input files needed."""
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from office import (A, C, EMU, MIME, NS, PR, X, base_shape, canvas, link, node,
                    pack, q, relpath, rels, xfrm)

MASTER = "ppt/slideMasters/slideMaster1.xml"
THEME = "ppt/theme/theme1.xml"
PALETTE = dict(dk1="132D37", lt1="FFFFFF", dk2="284B58", lt2="E9F3F1",
               accent1="006D62", accent2="BD5528", accent3="3557A5",
               accent4="7B4382", accent5="9B6713", accent6="007592",
               hlink="125B92", folHlink="673A86")
SLOTS = {"title": (48, 24, 728, 64), "body": (48, 110, 864, 366),
         "ftr": (48, 495, 766, 23), "sldNum": (853, 495, 59, 23)}


def fill(parent, color):
    node("a:schemeClr", node("a:solidFill", parent), val=color)


def theme():
    root = X.Element(q("a:theme"), nsmap={"a": A}, name="Field Lab")
    elements = node("a:themeElements", root)
    colors = node("a:clrScheme", elements, name="Tidal")
    for token, color in PALETTE.items():
        node("a:srgbClr", node("a:" + token, colors), val=color)
    fonts = node("a:fontScheme", elements, name="Field Lab Sans")
    for role in ("majorFont", "minorFont"):
        f = node("a:" + role, fonts)
        node("a:latin", f, typeface="Arial")
        node("a:ea", f, typeface="Microsoft YaHei")
        node("a:cs", f, typeface="Arial")
        node("a:font", f, script="Hans", typeface="Microsoft YaHei")
    formats = node("a:fmtScheme", elements, name="Flat")
    fills = node("a:fillStyleLst", formats)
    lines = node("a:lnStyleLst", formats)
    effects = node("a:effectStyleLst", formats)
    backs = node("a:bgFillStyleLst", formats)
    for scale in (1, 2, 3):
        fill(fills, "phClr")
        ln = node("a:ln", lines, w=scale * EMU)
        fill(ln, "phClr")
        node("a:prstDash", ln, val="solid")
        node("a:effectLst", node("a:effectStyle", effects))
        fill(backs, "phClr")
    return root


def typography(parent, points, ink, bold=False, align="l"):
    level = node("a:lvl1pPr", parent, algn=align, marL=0, indent=0)
    node("a:buNone", level)
    props = node("a:defRPr", level, sz=round(points * 100), b=int(bold))
    fill(props, ink)
    for script in ("latin", "ea"):
        node("a:" + script, props, typeface=("+" + ("mj" if bold else "mn") +
                                              ("-lt" if script == "latin" else "-ea")))


def placeholder(tree, kind, idx, box=None, style=None):
    s = base_shape(tree, len(tree), kind, {"type": kind, "idx": idx})
    props = node("p:spPr", s)
    if box:
        xfrm(props, box)
        node("a:avLst", node("a:prstGeom", props, prst="rect"))
    body = node("p:txBody", s)
    node("a:bodyPr", body, lIns=0, rIns=0, tIns=0, bIns=0,
         anchor="t" if kind in ("body", "obj") else "ctr")
    levels = node("a:lstStyle", body)
    if style:
        typography(levels, *style)
    node("a:p", body)


def master():
    root, tree = canvas("p:sldMaster", preserve=1)
    bg = node("p:bg")
    fill(node("p:bgPr", bg), "bg1")
    tree.getparent().insert(0, bg)
    mark = base_shape(tree, 2, "Field Lab wordmark")
    props = node("p:spPr", mark)
    xfrm(props, (790, 29, 122, 36))
    node("a:avLst", node("a:prstGeom", props, prst="rect"))
    node("a:noFill", props)
    body = node("p:txBody", mark)
    node("a:bodyPr", body, anchor="ctr", lIns=0, rIns=0, tIns=0, bIns=0)
    node("a:lstStyle", body)
    p = node("a:p", body)
    node("a:pPr", p, algn="r")
    r = node("a:r", p)
    rp = node("a:rPr", r, sz=1450, b=1, spc=155)
    fill(rp, "accent1")
    node("a:latin", rp, typeface="+mj-lt")
    node("a:t", r).text = "FIELD LAB"
    for key, idx in (("title", 0), ("body", 1), ("ftr", 11), ("sldNum", 12)):
        placeholder(tree, key, idx, SLOTS[key],
                    (12, "dk2", False, "r" if key == "sldNum" else "l") if idx > 1 else None)
    node("p:clrMap", root, bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2",
         **{k: k for k in PALETTE if k.startswith("accent") or k.endswith("link") or k == "folHlink"})
    layouts = node("p:sldLayoutIdLst", root)
    node("p:hf", root, dt=0, hdr=0, ftr=1, sldNum=1)
    styles = node("p:txStyles", root)
    typography(node("p:titleStyle", styles), 31, "accent1", True)
    typography(node("p:bodyStyle", styles), 22, "tx1")
    typography(node("p:otherStyle", styles), 12, "dk2")
    return root, layouts


def layout(kind, name):
    root, tree = canvas("p:sldLayout", type=kind, preserve=1)
    tree.getparent().set("name", name)
    if kind == "title":
        placeholder(tree, "ctrTitle", 0, (52, 142, 856, 140), (43, "accent1", True))
        placeholder(tree, "subTitle", 1, (52, 293, 856, 112), (23, "dk2"))
    else:
        placeholder(tree, "title", 0)
        if kind == "twoObj":
            placeholder(tree, "body", 1, (48, 110, 333, 366), (20, "tx1"))
            placeholder(tree, "obj", 2, (414, 110, 498, 366))
        elif kind == "tx":
            placeholder(tree, "body", 1)
        else:
            placeholder(tree, "obj", 1, SLOTS["body"])
        placeholder(tree, "ftr", 11)
        placeholder(tree, "sldNum", 12)
    node("a:masterClrMapping", node("p:clrMapOvr", root))
    return root


def make(path):
    """Create a deterministic, slide-free PPTX with a 960 × 540 pt canvas."""
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    ct = X.Element(q("c:Types"), nsmap={None: C})
    node("c:Default", ct, Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    node("c:Default", ct, Extension="xml", ContentType="application/xml")
    pres = node("p:presentation")
    root_rs, pres_rs, master_rs = rels(), rels(), rels()
    link(root_rs, "", PR, "officeDocument")
    rid = link(pres_rs, PR, MASTER, "slideMaster")
    node("p:sldMasterId", node("p:sldMasterIdLst", pres), id=2147483648, **{"r:id": rid})
    node("p:sldIdLst", pres)
    node("p:sldSz", pres, cx=960 * EMU, cy=540 * EMU, type="screen16x9")
    node("p:notesSz", pres, cx=540 * EMU, cy=720 * EMU)
    link(pres_rs, PR, THEME, "theme")
    link(master_rs, MASTER, THEME, "theme")
    mr, ids = master()
    nodes = {PR: pres, MASTER: mr, THEME: theme(), relpath(""): root_rs,
             relpath(PR): pres_rs, relpath(MASTER): master_rs, "[Content_Types].xml": ct}
    overrides = {PR: MIME + "presentation.main+xml", MASTER: MIME + "slideMaster+xml",
                 THEME: "application/vnd.openxmlformats-officedocument.theme+xml"}
    for i, (kind, name) in enumerate([("title", "Opening"), ("tx", "Narrative"),
                                       ("twoObj", "Finding and exhibit"), ("obj", "Full exhibit")], 1):
        part = f"ppt/slideLayouts/slideLayout{i}.xml"
        rid = link(master_rs, MASTER, part, "slideLayout")
        node("p:sldLayoutId", ids, id=2147483648 + i, **{"r:id": rid})
        rs = rels()
        link(rs, part, MASTER, "slideMaster")
        nodes[part], nodes[relpath(part)] = layout(kind, name), rs
        overrides[part] = MIME + "slideLayout+xml"
    for part, mime in overrides.items():
        node("c:Override", ct, PartName="/" + part, ContentType=mime)
    with zipfile.ZipFile(path, "w") as z:
        for part, root in sorted(nodes.items()):
            z.writestr(zipfile.ZipInfo(part), pack(root), compress_type=zipfile.ZIP_DEFLATED)
    return path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python examples/make_template.py TEMPLATE.pptx")
    print(make(sys.argv[1]))
