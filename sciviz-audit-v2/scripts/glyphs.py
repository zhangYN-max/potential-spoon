"""Check final Matplotlib SVG geometry in points, independently of live artist getters."""
import base64
from io import BytesIO
import re
from xml.etree import ElementTree as ET
import numpy as np
from PIL import Image
from case import read, write


def register(a,ax,artist,label,xy,mode="points",color=None):
    if not hasattr(a,"svg"):
        a.svg=[]
    key="sv_mark_"+str(len(a.svg)+1)
    artist.set_gid(key)
    a.svg.append((key,ax,label,np.asarray(xy,float).copy(),mode,color))


def freeze(a,fig):
    rows=[]
    for key,ax,label,data,mode,color in getattr(a,"svg",[]):
        spec=dict(id=key,element=label,mode=mode,color=color,source=data.tolist())
        if mode=="cells":
            spec["expected"]=data.tolist()
        else:
            pt=ax.transData.transform(data)*72/fig.dpi
            pt[:,1]=fig.get_figheight()*72-pt[:,1]
            spec["expected"]=pt.tolist()
        rows.append(spec)
    return rows


def extract(node, mode, shape):
    if mode=="cells":
        img=node if node.tag.endswith("}image") else node.find(".//{*}image")
        href=img.attrib["{http://www.w3.org/1999/xlink}href"]
        with Image.open(BytesIO(base64.b64decode(href.split(",",1)[1]))) as im:
            rgb=np.asarray(im.convert("RGB"))
        if re.search(r"scale\(\s*1[ ,]+-1\s*\)",img.get("transform","")):
            rgb=rgb[::-1]
        h,w=shape[:2]
        yi=((np.arange(h)+.5)*len(rgb)/h).astype(int)
        xi=((np.arange(w)+.5)*rgb.shape[1]/w).astype(int)
        return rgb[yi[:,None],xi[None,:]].astype(float)
    if mode=="points":
        return np.array([[float(p.get("x")),float(p.get("y"))] for p in node.findall(".//{*}use")])
    paths=[p for p in node.findall(".//{*}path") if p.get("d")]
    if not paths:
        raise ValueError("no path")
    vertices=np.array(re.findall(r"[ML]\s*([-+.\deE]+)[ ,]+([-+.\deE]+)",paths[0].get("d")),float)
    return vertices[:shape[0]] if mode=="closed" else vertices


def verify(file,specs):
    root=ET.parse(file).getroot()
    by_id={n.get("id"):n for n in root.iter() if n.get("id")}
    results=[]
    for spec in specs:
        s=dict(spec)
        try:
            node=by_id[spec["id"]]
            exp=np.array(spec["expected"])
            actual=extract(node,spec["mode"],exp.shape)
            if actual.shape!=exp.shape:
                raise ValueError("mark count differs "+str(actual.shape)+" vs "+str(exp.shape))
            delta=float(np.max(np.abs(exp-actual)))
            tol=1 if spec["mode"]=="cells" else .015
            styles=[v.get("style","").lower() for v in node.iter() if v.get("style")]
            color=spec.get("color")
            tested=[re.search(r"(?:^|;)\s*fill:\s*(#[0-9a-f]+)",v) for v in styles]
            fills={m[1] for m in tested if m}
            ok=not color or (fills=={color.lower()})
            s.update(observed=actual.tolist(),max_delta=delta, tolerance=tol,fill_colors=sorted(fills),
                     status="PASS" if ok and delta<=tol else "FAIL")
        except Exception as e:
            s.update(status="FAIL",reason=str(e))
        results.append(s)
    return {"scope":"SVG coordinates in pt or embedded matrix cell-center RGB (8 bit). No PDF pixel equivalence claim.",
            "status":"PASS" if results and all(s["status"]=="PASS" for s in results) else "FAIL","marks":results}


def previews(fig,out):
    """Low-resolution proof images for inspection. Linear-light approximate deutan simulation."""
    fig.canvas.draw()
    rgb=np.asarray(fig.canvas.buffer_rgba())[:,:,:3]/255.
    lin=np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4)
    for key,m in (("gray",[.2126,.7152,.0722]),("deutan",np.array([[.367,.861,-.228],[.280,.673,.047],[-.012,.043,.969]]).T)):
        v=np.clip(lin@np.array(m),0,1)
        p=np.where(v<=.0031308,12.92*v,1.055*v**(1/2.4)-.055)
        Image.fromarray(np.rint(p*255).astype("uint8")).save(out/("proof-"+key+".png"))


if __name__=="__main__":
    import sys
    from pathlib import Path
    f=Path(sys.argv[1])
    check=verify(f,read(f.with_name("svg_checks.json"))["marks"])
    print(check["status"],[s["element"] for s in check["marks"] if s["status"]!="PASS"])
    sys.exit(0 if check["status"]=="PASS" else 2)
