"""Offline inventory of SVG sources, style files, CSV vocabularies and output contract."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from compose import read_json

def tag(el):
    return el.tag.split("}")[-1]

def parse(path):
    raw = path.read_bytes()
    if b"<!ENTITY" in raw.upper():
        raise ValueError(f"entity declarations unsupported: {path.name}")
    root = ET.fromstring(raw)
    if tag(root) != "svg":
        raise ValueError(f"expected SVG: {path.name}")
    return root

def text(el):
    # Ignore title/desc metadata. Preserve meaningful spaces, Greek letters and case.
    def body(n):
        s = n.text or ""
        for child in n:
            if tag(child) not in ("title","desc","metadata"):
                s += body(child)
            s += child.tail or ""
        return s
    s = body(el)
    if el.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve":
        return s
    return re.sub(r"[ \t\r\n]+"," ",s).strip(" ")

def css(attrs):
    return {k.strip().lower():v.strip() for item in attrs.get("style","").split(";")
            if ":" in item for k,v in [item.split(":",1)]}

def elements(root):
    """Simple presentation attributes and inline declarations, NOT a browser cascade."""
    pos = {node:i for i,node in enumerate(root.iter())}
    props = {"font-family","font-size","font-style","font-weight","text-anchor","stroke",
             "stroke-width","stroke-dasharray","fill","color","visibility","marker-end","marker-start"}
    def visit(el,parent,inherit,off,defs):
        style = dict(inherit)
        own = {**el.attrib, **css(el.attrib)}
        for k in props:
            if k in own and own[k] != "inherit":
                style[k] = own[k]
        off = off or own.get("display") == "none" or bool(re.fullmatch(r"0(?:\.0+)?%?",own.get("opacity","1")))
        defs = defs or tag(el) in {"defs","symbol","marker","clipPath","pattern","mask"}
        yield el,pos[el],parent,style,off or defs or style.get("visibility") in ("hidden","collapse")
        for child in el:
            yield from visit(child,pos[el],style,off,defs)
    return list(visit(root,None,{},False,False))

def describe(path):
    root = parse(path)
    rows = []
    for el,i,parent,style,off in elements(root):
        r = {"index":i,"parent":parent,"tag":tag(el)}
        if off:
            r["hidden_or_definition"] = True
        for k,val in el.items():
            key = k.split("}")[-1]
            if key in ("id","class","transform","x","y","x1","y1","x2","y2","width","height",
                       "viewBox","cx","cy","href","points","d","r") or key.startswith("data-"):
                r[key] = val if len(val)<=180 else val[:100]+"…"
        if tag(el)=="text":
            r["text"] = text(el)
        if style:
            r["presentation"] = style
        rows.append(r)
    return {"elements":rows, "css_requires_review":any(tag(el)=="style" for el in root.iter())}

def table(path,delimiter=None):
    with path.open(encoding="utf-8-sig",newline="") as f:
        if not delimiter:
            try:
                delimiter = csv.Sniffer().sniff(f.read(8192), delimiters=",;\t").delimiter
            except csv.Error:
                delimiter = ","
            f.seek(0)
        rows = list(csv.reader(f,delimiter=delimiter,strict=True))
    if not rows or not rows[0] or any(not x.strip() for x in rows[0]) or len(rows[0])!=len(set(rows[0])):
        raise ValueError(f"{path.name}: empty/duplicate column. Read the raw table.")
    if any(r and len(r)!=len(rows[0]) for r in rows[1:]):
        raise ValueError(f"{path.name}: irregular table, check delimiter")
    return rows[0],[dict(zip(rows[0],r)) for r in rows[1:] if r]

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory",type=Path)
    ap.add_argument("--out",type=Path,required=True)
    a=ap.parse_args()
    root=a.directory.resolve(strict=True)
    if not root.is_dir() or root in a.out.resolve().parents:
        raise SystemExit("Specify the input directory and a separate work file.")
    index={}
    for f in sorted(root.rglob("*")):
        if not f.is_file() or f.is_symlink() or root not in f.resolve().parents:
            continue
        key=f.relative_to(root).as_posix()
        item={"bytes":f.stat().st_size}
        index[key]=item
        ext=f.suffix.lower()
        try:
            if ext in (".json",".svg",".csv",".tsv",".png",".jpg",".jpeg"):
                item["sha256"]=hashlib.sha256(f.read_bytes()).hexdigest()
            if ext==".svg":
                item.update(describe(f))
                print(key,"texts:",[e["text"] for e in item["elements"] if "text" in e and not e.get("hidden_or_definition")])
            elif ext==".json":
                value=read_json(f)
                if f.name=="case.json" and isinstance(value,dict):
                    item["keys"]=list(value)
                    item["output_contract"]=value.get("output_contract")
                    item["case_id"]=value.get("case_id")
                elif item["bytes"]<=120000:
                    item["content"]=value
                print(key,"keys:",list(value)[:30] if isinstance(value,dict) else type(value).__name__)
            elif ext in (".csv",".tsv"):
                item["columns"],item["rows"]=table(f,"\t" if ext==".tsv" else None)
                print(key,item["columns"],len(item["rows"]),"rows")
            else:
                print(key)
        except (OSError,ValueError,csv.Error,ET.ParseError) as e:
            item["inspect_manually"]=str(e)
            print("REVIEW",key,str(e))
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(index,ensure_ascii=False,indent=2),encoding="utf8")
    print("Read full case/task and actual artwork. Positions are local. CSS, transforms and <use> need review.")

if __name__=="__main__":
    main()
