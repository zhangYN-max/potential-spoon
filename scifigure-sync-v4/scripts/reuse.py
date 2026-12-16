"""Portable asset book and contract paths. Reopen using only the last delivery."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import re
import struct
from xml.etree import ElementTree as ET

from compose import require, read_json, SVG, XL


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inside(root, rel):
    require(isinstance(rel,str) and rel.strip() and "\\" not in rel and ":" not in rel
            and not Path(rel).is_absolute() and ".." not in Path(rel).parts, f"invalid relative path {rel!r}")
    p=(root/rel).resolve()
    require(root.resolve() in p.parents, f"outside directory {rel}")
    return p


def write(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data if isinstance(data,bytes) else (json.dumps(data,ensure_ascii=False,indent=2,
                     allow_nan=False)+"\n").encode("utf8"))


def validate_svg(data):
    require(b'<!DOCTYPE' not in data.upper() and b'\0' not in data,'static UTF-8 SVG only')
    root=ET.fromstring(data)
    require(root.tag in ('svg','{'+SVG+'}svg'),'SVG root missing')
    ids=set()
    for el in root.iter():
        name=el.tag.split("}")[-1]
        require(name not in ('script','foreignObject','set','animate','animateTransform','animateMotion'),
                'require static vector or flattened safe copy')
        if el.get('id'):
            require(el.get('id') not in ids,'duplicate SVG id '+el.get('id'))
            ids.add(el.get('id'))
        for k,v in el.items():
            key=k.split("}")[-1]
            require(not key.lower().startswith('on') and not key=='base','active SVG not allowed')
            if key in ('href','src'):
                require(v.startswith('#') or (name=='image' and re.fullmatch(
                    r'data:image/(?:png|jpeg);base64,[A-Za-z0-9+/=\s]+',v)), 'inline local image or #id expected')
        for value in list(el.attrib.values())+([el.text or ''] if name=='style' else []):
            if value.startswith('data:image/'):
                continue
            require(not re.search(r'@import|url\s*\(\s*(?![\s"\x27]*#)',value,re.I),'resolve external CSS first')
    return root


def load_asset(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        w,h=struct.unpack(">II",data[16:24])
        require(0<w*h<100_000_000,"bad image size")
        try:
            from PIL import Image
            from io import BytesIO
            Image.open(BytesIO(data)).verify()
        except ImportError:
            pass
        doc=ET.Element('{'+SVG+'}svg',{'viewBox':f'0 0 {w} {h}'})
        ET.SubElement(doc,'{'+SVG+'}image',{'width':str(w),'height':str(h),
              '{'+XL+'}href':'data:image/png;base64,'+base64.b64encode(data).decode('ascii')})
        return ET.tostring(doc,encoding='utf-8')
    validate_svg(data)
    data.decode('utf-8')
    return data


def lookup_asset(book,stage):
    item=book['assets'][book['stages'][stage]]
    data=item['svg_utf8'].encode('utf-8')
    require(sha(data)==item['sha256'],f"{stage}: asset checksum mismatch")
    validate_svg(data)
    return data


def register(book,stage,data,source,replace=False):
    vector=load_asset(data)
    if stage in book['stages']:
        old=lookup_asset(book,stage)
        require(old==vector or replace,f"{stage}: conflicts with accepted asset, explicitly replace affected figures")
        if old==vector:
            return
    key="a_"+sha(vector)[:20]
    book['stages'][stage]=key
    book['assets'].setdefault(key,dict(svg_utf8=vector.decode(),sha256=sha(vector),
                            source=source,source_sha256=sha(data),format='png' if data!=vector else 'svg'))


def new_book(case_id):
    return dict(version=3,case_id=case_id,style='style.json',assets={},stages={},figures={},terms=[],
                units="Local SVG coordinates in each target's frame",
                reuse="Open this delivery with engine.py inspect --previous DIR. Use the same stage key for each new instance. Assets are embedded, verify sha256 before use.")


def reopen(folder,mapping):
    book=read_json(inside(folder,mapping))
    require(book.get('version')==3 and isinstance(book.get('figures'),dict),'Use the portable V3 mapping, or adapt the prior approved mapping first')
    for stage in book['stages']:
        lookup_asset(book,stage)
    for key,item in book['figures'].items():
        for ext in ('svg','png'):
            if item.get(ext):
                require(sha(inside(folder,item[ext]).read_bytes())==item[ext+'_sha256'],f"{key}: prior {ext} changed")
        for inst in item.get('instances',[]):
            if inst.get('asset'):
                require(inst['asset']==book['stages'][inst['stage']],f"{key}: inconsistent prior asset")
    style=read_json(inside(folder,book['style']))
    require(sha(inside(folder,book['style']).read_bytes())==book['style_sha256'],'prior style changed')
    return copy.deepcopy(book),style


def resolve_template(value,book,mapping):
    """Exact substitutions only, so nested output types survive. No eval."""
    rows=[{k:item[k] for k in ('id','svg','png') if item.get(k)} for item in book['figures'].values()]
    env={"$case_id":book["case_id"],"$figures":rows,"$mapping":mapping,"$style":book["style"],
         "$svgs":[x["svg"] for x in rows],"$pngs":[x["png"] for x in rows if x.get("png")]}
    def visit(x):
        if isinstance(x,dict):
            return {k:visit(v) for k,v in x.items()}
        if isinstance(x,list):
            return [visit(v) for v in x]
        if isinstance(x,str):
            if x in env:
                return env[x]
            m=re.fullmatch(r'\$(svg|png|id):(.+)',x)
            if m:
                return book['figures'][m[2]][m[1]]
        return x
    obj=visit(value)
    require(isinstance(obj,dict) and obj.get("case_id")==book["case_id"],"result must carry exact case_id")
    return obj
