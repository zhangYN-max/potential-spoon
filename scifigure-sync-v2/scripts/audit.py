"""Audit final SVGs against a separate case-derived fact sheet. No rendering or network."""
import argparse
import base64
import csv
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from compose import read_json, require
from inspect_case import parse, tag, text, table, elements, css
import geometry


def inside(base, rel):
    path = (base / rel).resolve()
    require(base in path.parents and path.is_file(), f"file missing or outside root: {rel}")
    return path


def fingerprint(root):
    """Compare actual inline SVG trees allowing size, position and instance ID prefixes."""
    ids = {n.get("id"): "v"+str(i) for i,n in enumerate(root.iter()) if n.get("id")}
    def clean(n):
        attrs = {}
        for k,v in n.items():
            if n is root and k in ("x","y","width","height","preserveAspectRatio"):
                continue
            if k == "id":
                continue
            if k in ("aria-labelledby","aria-describedby"):
                v=" ".join(ids.get(ref,ref) for ref in v.split())
            if k.split("}")[-1]=="href" and v.startswith("#"):
                v="#"+ids.get(v[1:],v[1:])
            v=re.sub(r"""url\(\s*['"]?#([^\s)'"]+)['"]?\s*\)""",
                     lambda m:"url(#"+ids.get(m[1],m[1])+")",v)
            attrs[k]=v
        if n is root:
            for key,val in (("fill","black"),("stroke","none"),("color","black"),("stroke-width","1")):
                attrs.setdefault(key,val)
            if "viewBox" not in attrs:
                attrs["viewBox"]="0 0 "+n.get("width","").removesuffix("px")+" "+n.get("height","").removesuffix("px")
        return (tag(n),attrs,(n.text or "").strip(),(n.tail or "").strip() if n is not root else "",
                [clean(c) for c in n])
    return clean(root)


def match_asset(node, path, digest):
    data=path.read_bytes()
    actual=sha256(data).hexdigest()
    if digest and actual!=digest:
        return False
    if node.get("data-source-sha256",actual)!=actual:
        return False
    if path.suffix.lower()==".svg":
        candidates=[n for n in node.iter() if tag(n)=="svg"]
        return bool(candidates) and fingerprint(parse(path))==fingerprint(candidates[0])
    imgs=[n for n in node.iter() if tag(n)=="image"]
    if len(imgs)!=1:
        return False
    ref=imgs[0].get("href") or imgs[0].get("{http://www.w3.org/1999/xlink}href","")
    return (";base64," in ref and base64.b64decode("".join(ref.split(",",1)[1].split()),validate=True)==data)


def substitutions(spec,base):
    result={}
    if not spec:
        return result
    cols,rows=table(inside(base,spec["file"]),spec.get("delimiter"))
    a,b=spec["from"],spec["to"]
    require(a in cols and b in cols and a!=b,"explicit, distinct vocabulary columns required")
    if spec.get("scope"):
        require(spec["scope"] in cols,"unknown scope column")
    for row in rows:
        if any(row[k]!=val for k,val in spec.get("where",{}).items()):
            continue
        old,new=row[a],row[b]
        key=(row[spec["scope"]] if spec.get("scope") else None,old)
        require(old.strip() and new.strip() and result.get(key,new)==new, f"ambiguous/empty term {old!r}")
        result[key]=new
    return result


def source_texts(src,spec,inputs,fact,review):
    vocab=substitutions(spec,inputs)
    by_id={v.get("label_id"):v["stage"] for v in fact.get("nodes",{}).values()
           if v.get("label_id") and "stage" in v}
    by_id.update(fact.get("scope_by_id",{}))
    scopes={}
    result=[]
    for n,i,p,_,off in elements(src):
        scopes[i]=by_id.get(n.get("id"),n.get("data-stage",scopes.get(p)))
        if not off and tag(n)=="text":
            old=text(n)
            key=(scopes[i] if spec and spec.get("scope") else None,old)
            if spec and spec.get("scope") and key[0] is None:
                candidates={v for (_,t),v in vocab.items() if t==old}
                require(len(candidates)<=1,f"set scope_by_id for ambiguous text {old!r}")
                if candidates:
                    review.append(f"{old!r}: only one matching term but no scope. Verify or set scope_by_id")
                    result.append(next(iter(candidates)))
                    continue
            result.append(vocab.get(key,old))
    return result


def arrow_type(edge, present, ids):
    marks=set()
    for n in edge.iter():
        if n not in present:
            continue
        p=present[n]
        if geometry.triangle(n) and p.get("fill")!="none":
            marks.add("end")
        for side in ("start","end"):
            ref=p.get("marker-"+side,"none")
            if ref!="none":
                m=re.fullmatch(r"""url\(\s*['"]?#([^)'"]+)['"]?\s*\)""",ref)
                if not m or m[1] not in ids or tag(ids[m[1]])!="marker":
                    return "unresolved"
                marks.add(side)
    return "both" if len(marks)==2 else next(iter(marks),"none")


def comparable(v):
    s=re.sub(r"\s*!important\s*$","",str(v),flags=re.I).strip()
    if re.fullmatch(r"#[0-9a-fA-F]{3}",s):
        s="#"+"".join(c*2 for c in s[1:])
    if s.startswith("#"):
        return s.lower()
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:px)?",s):
        return float(s.removesuffix("px"))
    return s


def audit(root,fact,config,inputs):
    errors,review=[],[]
    def check(cond,reason):
        if not cond:
            errors.append(reason)
    nodes={}
    labels={}
    ids={}
    visible={}
    allrows=elements(root)
    for n,_,_,style,hidden in allrows:
        if n.get("id"):
            check(n.get("id") not in ids,"duplicate id "+n.get("id"))
            ids[n.get("id")]=n
        if not hidden:
            visible[n]=style
            for attr,dest in (("data-node",nodes),("data-label-for",labels)):
                if n.get(attr):
                    key=n.get(attr)
                    check(key not in dest,"duplicate "+attr+" "+key)
                    dest[key]=n
    if any(tag(n)=="style" or "font" in css(n.attrib) for n in root.iter()):
        review.append("Check stylesheet/shorthand cascade and actual fonts in renderer")
    if any(tag(n)=="use" for n in visible):
        review.append("Expand referenced instances visually, including text in symbols")
    if any("transform" in n.attrib for n in visible):
        review.append("Check transformed positions, reflections and arrow tips in final image")
    selected={}
    expected=fact.get("nodes",{})
    if expected:
        for key,rule in expected.items():
            n=ids.get(rule["id"]) if "id" in rule else nodes.get(key)
            if n is None or n not in visible:
                errors.append("missing or hidden node "+key)
                continue
            check(n not in selected.values(),"node reused as two instances: "+key)
            selected[key]=n
            check(n.get("data-node",key)==key,key+": incorrect instance marker")
            if "stage" in rule:
                check(n.get("data-stage")==rule["stage"],key+": stage differs")
            asset=rule.get("asset",config.get("stage_map",{}).get(rule.get("stage")))
            if asset is not None:
                target=ids.get(rule["icon_id"]) if "icon_id" in rule else n
                if target is None or target not in visible:
                    errors.append(key+": icon missing or hidden")
                else:
                    check(target.get("data-asset")==asset,key+": asset binding differs")
                    spec=config["assets"][asset]
                    check(match_asset(target,inside(inputs,spec["file"]),spec.get("sha256")),
                          key+": actual asset differs from source")
            if "label" in rule:
                label=ids.get(rule["label_id"]) if "label_id" in rule else labels.get(key)
                check(label is not None and label in visible and tag(label)=="text"
                      and text(label)==rule["label"] and label.get("data-label-for",key)==key,
                      key+": label differs or missing")
        check(not (set(nodes)-set(expected)),f"extra marked nodes {sorted(set(nodes)-set(expected))}")
        check(not (set(labels)-set(expected)),f"orphan labels {sorted(set(labels)-set(expected))}")
    else:
        review.append("No node facts supplied; check all objects manually")
    frames=geometry.frames(root)
    centers={}
    if "size" in fact:
        check([comparable(root.get(k)) for k in ("width","height")]==fact["size"],"SVG dimensions changed")
    for key,n in selected.items():
        icon=ids.get(expected[key].get("icon_id"),n)
        centers[key]=geometry.center(icon,frames)
        if "center" in expected[key] and centers[key]:
            exp=expected[key]["center"]
            check(len(exp)==2 and all(abs(x-y)<0.01 for x,y in zip(centers[key],exp)),key+": center drift")
        elif "center" in expected[key]:
            review.append(key+": center not measurable")
        box=expected[key].get("box",config.get("icon_local_box"))
        if box is not None:
            shape=next((c for c in icon.iter() if tag(c) in ("svg","rect","image")),None)
            if shape is not None:
                check([comparable(shape.get(k,0)) for k in ("x","y","width","height")]==box,key+": box changed")
            else:
                review.append(key+": no simple box")
    if "edges" in fact:
        found=Counter()
        seen={}
        for n in visible:
            if n.get("data-from") or n.get("data-to"):
                found[(n.get("data-from"),n.get("data-to"),arrow_type(n,visible,ids))]+=1
                check(any(tag(p) in ("line","path","polyline") and p in visible for p in n.iter()),
                      "marked edge lacks visible line/path")
                bad,needs=geometry.line_issues(n,visible,frames,centers,seen)
                name=str(n.get("data-from"))+" to "+str(n.get("data-to"))+": "
                errors.extend(name+m for m in bad)
                review.extend(name+m for m in needs)
        expected_edges=Counter(tuple(x) for x in fact["edges"])
        check(expected_edges==found,f"edge or arrow mismatch: expected {expected_edges}, saw {found}")
    # Each comparison is a separately declared chain. Works for rows/columns within branches.
    for direction,*chain in fact.get("order",[]):
        axis,sign={"LR":("x",1),"RL":("x",-1),"TB":("y",1),"BT":("y",-1)}[direction]
        coords=[]
        for key in chain:
            n=selected.get(key)
            if n is None:
                errors.append("order refers to missing node "+key)
                break
            if centers[key] is None:
                review.append(f"{key}: no simple geometry, verify order manually")
                break
            coords.append(sign*centers[key][int(axis=="y")])
        if len(coords)==len(chain):
            ordered=all(a<b for a,b in zip(coords,coords[1:]))
            check(ordered,f"{direction} order mismatch {chain}")
    source=fact.get("source")
    if source:
        src=parse(inside(inputs,source))
        if fact.get("keep_viewBox",True):
            check(src.get("viewBox")==root.get("viewBox"),"viewBox changed")
    expected_texts=fact.get("texts")
    if expected_texts is None and source:
        expected_texts=source_texts(src,fact.get("terms",config.get("terms")),inputs,fact,review)
    if expected_texts is not None:
        actual=Counter(text(n) for n in visible if tag(n)=="text")
        wanted=Counter(expected_texts)
        check(wanted==actual,f"text missing {dict(wanted-actual)}, extra {dict(actual-wanted)}")
    else:
        review.append("No full text inventory supplied")
    for key,value in fact.get("text_by_id",{}).items():
        target=ids.get(key)
        check(target in visible and tag(target) in ("text","tspan") and text(target)==value,
              f"{key}: wrong, hidden or missing scientific annotation")
    for role,props in config.get("roles",{}).items():
        targets=[n for n in visible if n.get("data-role")==role]
        if not targets:
            review.append("role not present: "+role)
        for n in targets:
            for sub in n.iter():
                if sub not in visible or tag(sub) in ("title","desc","metadata","defs"):
                    continue
                if sub is not n and tag(sub)!="tspan":
                    continue
                actual={**sub.attrib,**visible[sub],**css(sub.attrib)}
                for prop,val in props.items():
                    check(comparable(actual.get(prop))==comparable(val),
                          f"{role}/{n.get('id')} {prop}: expected {val}, saw {actual.get(prop)}")
    for key,props in fact.get("attributes",{}).items():
        if ids.get(key) not in visible:
            errors.append("missing visible id: "+key)
            continue
        n=ids[key]
        actual={**n.attrib,**visible[n],**css(n.attrib)}
        for prop,val in props.items():
            check(comparable(actual.get(prop))==comparable(val),f"{key} incorrect {prop}")
    return errors,review


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("facts",type=Path)
    parser.add_argument("--inputs",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    a=parser.parse_args()
    config=read_json(a.facts)
    require(config["figures"],"no figures")
    errors=0
    for filename,fact in config["figures"].items():
        bad,review=audit(parse(inside(a.out.resolve(),filename)),fact,config,a.inputs.resolve())
        print(filename,len(bad),"errors.",len(review),"review items.")
        for msg in bad:
            print("ERROR",msg)
        for msg in review:
            print("REVIEW",msg)
        errors+=len(bad)
    print("Only specified facts checked. Compare rendered positions, visible counts, true arrow geometry and style.")
    return int(errors>0)

if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (OSError,ET.ParseError,ValueError,TypeError,KeyError,csv.Error) as exc:
        raise SystemExit(f"Audit incomplete: {exc}")
