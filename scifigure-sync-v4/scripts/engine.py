"""Inspect, build and independently recheck a scientific vector series."""
import argparse
import collections
import copy
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import math
import re
from xml.etree import ElementTree as ET

import matching
import standards
from compose import read_json, preview, require
from inspect_case import table, text, tag
from reuse import (sha,inside,write,register,reopen,lookup_asset,resolve_template,
                   validate_svg,new_book)

HERE=Path(__file__).resolve().parent
DEFAULT={"case_id":"$case_id","figures":"$figures","style":"$style","mapping":"$mapping"}


def first(row,keys,default=None):
    return next((row[k] for k in keys if row.get(k) not in (None,"")),default)


def unwrap(record,keys):
    return first(record,keys,record) if isinstance(record,dict) else record


def key(s):
    return str(s).strip().casefold()


def sources(manifest,base,root,warnings):
    obj=unwrap(manifest,['stages','stage_map','assets_map','mapping','bindings','stage_to_asset','assets','items'])
    library=manifest.get("assets",{}) if isinstance(manifest,dict) else {}
    def ref(v):
        return first(v,["file","filename","path","svg","asset","icon","src","asset_file","asset_path"]) if isinstance(v,dict) else v
    if isinstance(obj,list):
        pairs=[(first(v,["stage","name","id","object","label","role"]),ref(v)) for v in obj if isinstance(v,dict)]
    else:
        pairs=list(obj.items()) if isinstance(obj,dict) else []
    result={}
    for name,v in pairs:
        v=ref(v)
        if isinstance(v,str) and isinstance(library,dict) and v in library:
            v=ref(library[v])
        if not name or not isinstance(v,str) or not v.lower().endswith((".svg",".png")):
            warnings.append(f"Review asset entry {name!r} in source map.")
            continue
        file=(base/v).resolve()
        if root not in file.parents or not file.is_file():
            file=inside(root,v)
        require(file.is_file(),f"missing approved asset {name}: {v}")
        stage=key(name)
        require(stage not in result,f"duplicate stage {stage}")
        result[stage]=file.relative_to(root).as_posix()
    return result


def terms_from(f,previous,notes):
    rules={(x['stage'],x['old']):x for x in previous}
    if f:
        cols,rows=table(f)
        for item in rows:
            d={k.strip().lower():v for k,v in item.items()}
            old=first(d,["old","before","source","source_term","original","from","variant","alias","原词","原术语"])
            new=first(d,["new","after","target","target_term","standard","canonical","preferred","to","replacement","标准词","标准术语"])
            if (not old or not new) and len(cols)==2:
                old,new=map(item.get,cols)
                notes.append(f"Confirm terminology direction {cols[0]} → {cols[1]}")
            if not old or not new:
                notes.append("Review unrecognized term row "+str(cols))
                continue
            s=key(first(d,["stage","role","阶段"],"*"))
            require((s,old) not in rules or rules[s,old]["new"]==new,f"ambiguous term {old} in {s}")
            rules[s,old]=dict(stage=s,old=old,new=new)
    return list(rules.values())


def get_previous(a):
    if a.previous:
        require(a.previous!=a.out,"write a new delivery, never overwrite the prior directory")
        return reopen(a.previous,a.prior_map)
    return new_book(a.case["case_id"]),{}


def inspect(a):
    prior,style=get_previous(a)
    notes=[]
    all_files=sorted(f for f in a.root.rglob("*") if f.is_file() and a.root in f.resolve().parents)
    def one(names):
        matches=[f for f in all_files if f.name.lower() in names]
        if len(matches)>1:
            notes.append("Several inputs match "+str(names)+": confirm "+str(matches[0].relative_to(a.root)))
        return next(iter(matches),None)
    file=one(["style.json","styles.json","style_config.json","style-guide.json"])
    if file:
        updated=read_json(file)
        require(isinstance(updated,dict),"translate style into an object")
        if a.previous and any(k in style and style[k]!=v for k,v in updated.items()):
            notes.append("New style differs from prior. Confirm differences and reissue affected panels.")
        style={**style,**updated}
    m=one(["assets_map.json","asset_map.json","assets-map.json","asset_mapping.json","mapping.json"])
    assets=sources(read_json(m),m.parent,a.root,notes) if m else {}
    if not m and isinstance(a.case.get('assets'),dict):
        assets=sources(a.case['assets'],a.root,a.root,notes)
    terms=terms_from(one(["terms.csv","terms.tsv","terminology.csv"]),prior.get('terms',[]),notes)
    candidates=[f for f in all_files if f.suffix.lower()==".svg" and f.relative_to(a.root).as_posix() not in assets.values()]
    if a.sources:
        candidates=[inside(a.root,p) for p in a.sources]
    require(candidates,"No editable SVG found. Prepare authorized vector panels in a working input copy first.")
    figures=[]
    for f in candidates:
        raw=f.read_bytes()
        validate_svg(raw)
        digest=matching.scan(raw)
        slots=digest.pop('slots')
        for slot in slots:
            slot['stage']=key(slot.get('stage',''))
            slot['use']=bool(slot['stage'] and slot.get('confidence')=='high')
            if not slot['use']:
                notes.append(f"{f.name}: confirm stage and target {slot.get('target')}, left unbound")
        figid=f.stem
        require(not any(x['id']==figid for x in figures),"duplicate source stems, select --sources")
        figures.append(dict(id=figid,source=f.relative_to(a.root).as_posix(),sha256=sha(raw),
                            svg=figid+'.svg',png=figid+'.png',png_scale=style.get("png_scale",1),
                            slots=slots,options={},assertions={}))
        write(a.work/'inventory'/(figid+'.json'),digest)
        notes.extend(f"{f.name}: {w}" for w in digest.get("warnings",[]))
        if not slots:
            notes.append(f"{f.name}: no automatic icon slots. Check inventory, add manual slots if applicable.")
    for f in figures:
        for item in (a.case.get("figures") or []) if isinstance(a.case.get("figures"),list) else []:
            if isinstance(item,dict) and (item.get("file")==f["source"] or item.get("id")==f["id"]):
                if standards.positive(item.get("width_mm")):
                    f["options"]["width_mm"]=item["width_mm"]
                by_id={s['target']:s for s in f['slots']}
                for obj in item.get("objects",[]) or []:
                    if isinstance(obj,dict) and obj.get("id") in by_id:
                        slot=by_id[obj["id"]]
                        if obj.get("label_id"):slot['label']=obj["label_id"]
                        if obj.get("state"):slot["variant"]=str(obj["state"])
        if "width_mm" not in f["options"] and standards.positive(style.get("print_width_mm")):
            f["options"]["width_mm"]=style["print_width_mm"]
    p=dict(case_id=a.case['case_id'],style=style,terms=terms,assets=assets,masters={},figures=figures,
           mapping=prior.get('mapping',a.prior_map),style_file=prior.get('style','style.json'),
           prior_stages=prior['stages'],prior_panels=list(prior['figures']),result=DEFAULT.copy(),
           model_uses=[],notes=notes)
    p['mapping']=a.prior_map if a.previous else 'mapping.json'
    p['copy_assets']={}
    import editorial
    editorial.propose(p,a.root,a.work,notes)
    fields=a.case.get('output_contract',{})
    if isinstance(fields,dict):
        names=fields.get('required_fields') or fields.get('required') or []
        if isinstance(names,dict): names=list(names)
        if isinstance(names,list) and all(isinstance(n,str) for n in names):
            if "mapping" not in names and "asset_mapping" in names:
                p["result"]["asset_mapping"]=p["result"].pop("mapping")
            if "style" not in names and "style_config" in names:
                p["result"]["style_config"]=p["result"].pop("style")
            missing=[n for n in names if n not in p["result"]]
            if missing: notes.append("Set plan.result from output_contract; required keys "+str(missing))
    require(a.force or not a.plan.exists(),"plan exists; edit it or use --force to regenerate")
    write(a.plan,p)
    write(a.work/'contract.json',fields)
    print('Plan:',a.plan,'| panels:',len(figures),'| assets:',len(assets),'| terms:',len(terms))
    for f in figures:
        print(f["id"],[(s['target'],s['stage'],s['use']) for s in f["slots"]])
    for s in notes: print('REVIEW',s)
    print('Confirm correspondence, styles, model use, replacements and contract BEFORE build.')


def read_plan(a):
    p=read_json(a.plan)
    require(p['case_id']==a.case['case_id'],'case mismatch')
    panels=p['figures']
    require(panels and len(set(f['id'] for f in panels))==len(panels),'empty or duplicate panel id')
    return p


def render_preview(target,root,png,scale,work):
    """Render the original vectors again at the requested size, never stretch a bitmap."""
    factor=float(scale)
    require(0<factor<=16,"invalid png_scale")
    dims=[]
    for axis in ('width','height'):
        v=root.get(axis,"")
        dims.append(float(v.removesuffix('px')) if re.fullmatch(r"\d+\.?\d*(?:px)?",v) else None)
    if not all(dims) and root.get("viewBox"):
        dims=list(map(float,root.get("viewBox").replace(',',' ').split()))[2:]
    if all(dims):
        require(0<math.prod(dims)*factor**2<=80000000,'check requested raster size')
    if factor==1:
        preview(target,png)
        return
    require(all(dims) and len(dims)==2,"supply a pixel size or viewBox for scaling")
    large=copy.deepcopy(root)
    if not large.get("viewBox"):
        large.set("viewBox","0 0 %g %g"%tuple(dims))
    for k,size in zip(("width","height"),dims):
        large.set(k,str(round(size*factor)))
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        src=Path(tmp)/'scale.svg'
        ET.ElementTree(large).write(src,encoding='utf-8',xml_declaration=True)
        preview(src,png)


def master(a,p,book,raws,notes):
    options=collections.defaultdict(list)
    for f in p['figures']:
        for slot in f['slots']:
            if slot.get('use',True):
                s=slot['stage']
                require(s and isinstance(s,str),'assign stage before reuse')
                options[s].append((f,slot))
    for stage,name in p['assets'].items():
        file=inside(a.work,name[5:]) if name.startswith("work:") else inside(a.root,name)
        register(book,stage,file.read_bytes(),name,stage in p.get('replace_assets',[]))
        if stage not in options:
            notes.append(f"Unused supplied asset {stage}. Check whether a binding is missing.")
    for s,rows in options.items():
        variants={o.get('variant') or '' for _,o in rows}
        require(len(variants)<=1 or s in p.get("shared_variants",[]),
                f"{s}: distinct states need separate stage keys and the original semantic label")
        if s in book['stages']:
            continue
        if s in p.get('masters',{}):
            choice=p['masters'][s]
            rows=[(f,slot) for f,slot in rows if [f['id'],slot['target']]==choice]
            require(rows,'invalid master for '+s)
        if len(rows)>1 and s not in p.get('masters',{}):
            require(p.get("master_policy")=="first_approved",
                    f"Select masters[{s!r}] as [panel_id, target_id] from art-direction.json; "
                    "set master_policy to first_approved only if source order is authoritative.")
        f,slot=rows[0]
        try:
            data=matching.extract(raws[f['id']],slot,p['style'],f.get('options',{}))
            register(book,s,data,f["source"]+"#"+slot["target"])
        except (KeyError,ValueError,ET.ParseError) as e:
            raise ValueError(f"{s}: cannot extract master ({e}); provide approved asset or set use=false and review") from e
    for stage in book['stages']:
        lookup_asset(book,stage)

def approved_facts(root,rule,name):
    index={e.get("id"):e for e in root.iter() if e.get("id")}
    for id_,token in rule.get("texts",{}).items():
        require(id_ in index and text(index[id_])==token,f"{name}/{id_}: wrong approved text")
    for id_,attrs in rule.get("attrs",{}).items():
        for k,v in attrs.items():
            require(id_ in index and index[id_].get(k)==str(v),f"{name}/{id_}: {k} differs from approved fact")
    for name_,n in rule.get('counts',{}).items():
        require(sum(1 for e in root.iter() if e.get('data-stage')==name_ and e.get('data-asset'))==n,
                f"{name}/{name_}: unexpected number of bound instances")
    for token in rule.get('keep',[]):
        require(any(token in text(e) for e in root.iter() if tag(e)=='text'),f"{name}: lost {token}")


def bindings(f,book):
    slots=copy.deepcopy(f['slots'])
    seen=set()
    for slot in slots:
        t=slot['target']
        require(t not in seen,"duplicate slot "+t)
        seen.add(t)
        slot['asset']=book['stages'].get(slot['stage']) if slot.get("use",True) else None
    return slots


def fit_labels(payload,opts,work,notes):
    """Opt-in translation of specified text only. Read actual ink on a padded canvas."""
    fit=opts.get("fit_labels",{})
    if not fit:
        return payload
    import visual_audit as va
    from geometry import frames
    from proof import isolate, padded
    require(va.Image is not None and isinstance(fit,dict),"fit_labels requires Pillow and per-label limits")
    root=validate_svg(payload)
    all_nodes=list(root.iter())
    parent={c:n for n in all_nodes for c in n}
    positions=frames(root)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        path=Path(tmp)
        w,h=va._render(root,path).size
        view=list(map(float,root.get("viewBox",f"0 0 {w} {h}").replace(","," ").split()))
        def bounds(index):
            solo=copy.deepcopy(root)
            isolate(solo,list(solo.iter())[index])
            margin=padded(solo,w,h)
            require(margin>0,"relative units or aspect ratio need explicit positions")
            ink=va._render(solo,path).getchannel("A").getbbox()
            require(ink and min(ink[:2])>0 and ink[2]<w+2*margin and ink[3]<h+2*margin,
                    "ink beyond measurement range, reposition explicitly")
            return [v-margin for v in ink]
        for name,rule in fit.items():
            idx=next((i for i,e in enumerate(all_nodes) if e.get('id')==name),None)
            require(idx is not None and tag(all_nodes[idx])=='text',f"{name}: fit a standalone text label")
            el=all_nodes[idx]
            prev=parent.get(el)
            anc=el
            while anc is not None:
                require(anc.get("id") not in opts.get('locked',[]) and not anc.get("data-asset"),
                        f"{name}: cannot move protected or internal text")
                anc=parent.get(anc)
            require(not any(v.get('id') in opts.get("locked",[]) or tag(v)=='textPath' for v in el.iter()),
                    f"{name}: protected or path-bound text")
            x,y,r,b=bounds(idx)
            box=rule.get('rect',[4,4,w-4,h-4])
            l,t,right,bottom=map(float,box)
            require(0<=l<right<=w and 0<=t<bottom<=h and r-x<=right-l and b-y<=bottom-t,
                    f"{name}: label will not fit; review approved layout")
            dx=max(l-x,min(0,right-r))
            dy=max(t-y,min(0,bottom-b))
            if not dx and not dy:
                continue
            require((not dx or 'x' in rule.get('axis','x')) and (not dy or 'y' in rule.get('axis','x'))
                    and math.hypot(dx,dy)<=float(rule.get("max_px",28)),f"{name}: movement beyond approval")
            m=positions[prev]
            require(m is not None,"nested viewport requires explicit positioning")
            a,c,d,e=m[:4]
            det=a*e-c*d
            require(abs(det)>1e-10,'singular transform')
            u=(e*dx-d*dy)/det*view[2]/w
            v=(a*dy-c*dx)/det*view[2]/w
            el.set('transform',f'translate({u:.9g} {v:.9g}) '+el.get("transform",""))
            p,q,s,z=bounds(idx)
            require(p>=l and q>=t and s<=right and z<=bottom,f"{name}: verify label in parent space")
            notes.append(f"{name}: fitted {dx:g},{dy:g} pixels. Confirm association and neighboring clearance.")
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)


def compile_series(a,p,dest):
    """Rebuild from input, declared assets and plan; never derive expectations from output."""
    book,prior_style=get_previous(a)
    book.update(case_id=p['case_id'],style=p['style_file'],terms=p['terms'])
    notes=[]
    raws={}
    model_uses=p.get('model_uses') or []
    if not model_uses:
        notes.append("No image-model provenance supplied. Follow the task; record actual use or an honest limitation.")
    for rec in model_uses:
        require(isinstance(rec,dict) and rec.get("tool") and rec.get("use"),"model_uses requires tool and use")
        if rec.get('file'):
            require(rec.get('sha256')==sha(inside(a.work,rec["file"]).read_bytes()),'model artifact digest mismatch')
    book['generation_history']=book.get('generation_history',[])+[
        {k:v for k,v in x.items() if k in ('tool','use','sha256','stage','status')} for x in model_uses]
    for f in p['figures']:
        path=inside(a.root,f["source"])
        raw=path.read_bytes()
        require(f["sha256"]==sha(raw),"source changed; reinspect "+f["source"])
        validate_svg(raw)
        raws[f["id"]]=raw
    changing=set(raws).intersection(book['figures'])
    require(changing==set(a.replace or []),'confirm exactly the IDs being replaced using --replace: '+str(sorted(changing)))
    prior_order=list(book['figures'])
    for k in changing:
        book['figures'].pop(k)
    if book['figures']:
        require(p['style']==prior_style,"retained panels require prior style, resupply all panels for a new shared style")
    import editorial
    editorial.author(p,a.work,notes)
    master(a,p,book,raws,notes)
    used=set()
    def path(rel):
        file=inside(dest,rel)
        token=str(file).casefold()
        require(token not in used,f"duplicate delivery path {rel}")
        used.add(token)
        return file
    for k,old in book['figures'].items():
        require(k==old['id'],'inconsistent retained id')
        for item in old['instances']:
            require(not item.get('asset') or item['asset']==book['stages'][item['stage']],
                    "changed asset in retained panel "+k)
        for ext in ('svg','png'):
            if old.get(ext):
                write(path(old[ext]),inside(a.previous,old[ext]).read_bytes())
    for f in p['figures']:
        name=f['id']
        panel=dict(id=name,source=f['source'],source_sha256=f['sha256'],svg=f['svg'],png=f.get('png'),
                   png_scale=float(f.get('png_scale',1)))
        require(f['svg'].lower().endswith('.svg'),"expected .svg destination")
        slots=bindings(f,book)
        active={s['stage']:lookup_asset(book,s['stage']) for s in slots if s['asset']}
        opts=copy.deepcopy(f.get('options',{}))
        for s in slots:
            if not s['asset'] and not s.get("preserve"):
                notes.append(f"{name}/{s['target']}: unbound, verify intentional preservation")
        payload,issues=matching.apply(raws[name],[s for s in slots if s['asset']],active,p['style'],p['terms'],opts)
        notes.extend(f"{name}: {w}" for w in issues)
        payload=fit_labels(payload,opts,a.work,notes)
        root=validate_svg(payload)
        approved_facts(root,f.get('assertions',{}),name)
        index={e.get('id'):e for e in root.iter() if e.get('id')}
        for slot in slots:
            if slot['asset']:
                require(slot["target"] in index and index[slot["target"]].get("data-asset")==slot["asset"],
                        f"{name}: missing actual binding {slot['target']}")
            if slot.get('label') in index:
                slot['text']=text(index[slot['label']])
        panel.update(instances=slots,svg_sha256=sha(payload),viewBox=root.get("viewBox"),overrides=opts,
                     texts=[text(x) for x in root.iter() if tag(x)=='text'],
                   edges=[dict(start=e.get("data-from") or e.get("data-source"),
                               end=e.get("data-to") or e.get("data-target"),target=e.get("id")) for e in root.iter()
                            if (e.get("data-from") and e.get("data-to")) or (e.get("data-source") and e.get("data-target"))])
        panel["preserved_sources"]={q["target"]:{"stage":q["stage"],"source":f["source"],
            "source_sha256":f["sha256"],"variant":q.get("variant","")} for q in slots if not q.get("asset")}
        if 'connections' in f:
            panel['connections']=f['connections']
        if 'direction' in f:
            panel['direction']=f['direction']
        target=path(f['svg'])
        write(target,payload)
        if panel['png']:
            require(panel['png'].lower().endswith('.png'),"expected .png preview")
            png=path(panel['png'])
            png.parent.mkdir(parents=True,exist_ok=True)
            render_preview(target,root,png,panel['png_scale'],a.work)
            panel['png_sha256']=sha(png.read_bytes())
        book['figures'][name]=panel
    book.setdefault("drawing_choices",{}).update(p.get("studies",{}))
    book['assets']={ref:book['assets'][ref] for ref in dict.fromkeys(book['stages'].values())}
    if prior_order:
        book['figures']={k:book['figures'][k] for k in dict.fromkeys(prior_order+list(book['figures']))}
    for f in p.get('order',[]):
        require(f in book['figures'],f"unknown panel {f}")
    if p.get('order'):
        require(set(p['order'])==set(book['figures']),"order must cover all panels")
        book['figures']={k:book['figures'][k] for k in p['order']}
    for stage,rel in p.get('copy_assets',{}).items():
        require(rel.lower().endswith('.svg'),"copy_assets paths must be .svg")
        write(path(rel),lookup_asset(book,stage))
    style=path(book["style"])
    write(style,p["style"])
    book['style_sha256']=sha(style.read_bytes())
    obj=resolve_template(p['result'],book,p['mapping'])
    write(path(p["mapping"]),book)
    write(path("result.json"),obj)
    reopen(dest,p['mapping'])
    return book,notes


def check_all(a,p,ref,book,notes):
    import visual_audit
    errors=[]
    metrics={}
    def include(name,v):
        errors.extend(name+": "+x for x in v['errors'])
        notes.extend(name+": "+x for x in v['warnings'])
        metrics[name]=v['metrics']
    require(a.out.is_dir(),"build a delivery before verification")
    expected={f.relative_to(ref).as_posix() for f in ref.rglob("*") if f.is_file()}
    actual={f.relative_to(a.out).as_posix() for f in a.out.rglob("*") if f.is_file()}
    if actual!=expected:
        errors.append(f"missing {sorted(expected-actual)}, extras {sorted(actual-expected)}")
    for name in (p["mapping"],book["style"],"result.json"):
        if read_json(inside(ref,name))!=read_json(inside(a.out,name)):
            errors.append(f"{name}: differs from endorsed plan and sources")
    try:
        reopen(a.out,p['mapping'])
    except (OSError,KeyError,ValueError,TypeError) as ex:
        errors.append("Reopen: "+str(ex))
    svgs=[]
    proofs=[]
    styles={}
    for i,(name,row) in enumerate(book['figures'].items()):
        target=inside(a.out,row['svg'])
        image=inside(a.out,row['png']) if row.get('png') else None
        if target.is_file():
            final=validate_svg(target.read_bytes())
            opts=row.get("overrides",{})
            checked=standards.analyse(final,p['style'],opts,matching.role_attrs)
            styles[name]=checked
            for issue in checked["issues"][:12]:
                notes.append(f"{name}: confirm style {issue}")
            if checked["issues"] and opts.get("strict_style"):
                errors.append(name+": unresolved applied styles, read style-audit.json")
            if image is not None and image.is_file():
                proofs.append(dict(id=name,svg=target,png=image,width_mm=opts.get("width_mm"),slots=row["instances"]))
            svgs.append(target)
            custom=row.get("png_scale",1)!=1
            if image is not None and custom:
                from PIL import Image
                with Image.open(inside(ref,row['png'])) as orig, Image.open(image) as test:
                    if orig.size!=test.size or orig.convert('RGBA').tobytes()!=test.convert('RGBA').tobytes():
                        errors.append(f"{name}: scaled PNG differs from expected vector render")
            include(name,visual_audit.check(inside(ref,row['svg']),target,None if custom else image,a.work/'proof'/str(i)))
    if svgs:
        include('series',visual_audit.series(svgs,p['style'],a.work))
    write(a.work/"style-audit.json",styles)
    if proofs:
        import print_proof
        try:
            paper=print_proof.review(proofs,a.work)
            write(a.work/"print-review.json",paper)
            notes.extend("Print: "+msg for msg in paper["warnings"][:8])
        except (OSError,ImportError,ValueError,TypeError,AttributeError,KeyError) as exc:
            notes.append(f"Print proof unavailable: {exc}. Check column fit separately.")
    cmd=[sys.executable,'-X','utf8','-B',str(HERE/'check_delivery.py'),'--case',str(a.case_file),'--out',str(a.out),
         '--expect',*sorted(expected)]
    if p.get("rules"):
        rules=a.work/'rules-verified.json'
        write(rules,p['rules'])
        cmd+=['--rules',str(rules)]
    proc=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace')
    log=proc.stdout+proc.stderr
    write(a.work/'contract.log',log.encode('utf8'))
    if proc.returncode:
        errors.append("Contract: "+log[-1300:])
    notes.extend(line for line in log.splitlines() if line.startswith("WARN:"))
    report=dict(case_id=a.case['case_id'],errors=errors,warnings=notes,metrics=metrics,
                scope="Mechanical comparison only. Review the source, model output, visible meaning and contract.")
    write(a.work/'review.json',report)
    for kind,rows in [('ERROR',errors),('REVIEW',notes)]:
        for issue in rows: print(kind,issue)
    print(len(errors),"errors,",len(notes),"review items.",a.work/"review.json")
    return int(bool(errors))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command',choices=['inspect','build','verify'])
    for flag,default in [('input','/input'),('work','/app/work'),('out','/app/output')]:
        ap.add_argument('--'+flag,type=Path,default=Path(default))
    ap.add_argument('--case',type=Path)
    ap.add_argument('--previous',type=Path)
    ap.add_argument('--prior-map',default='mapping.json')
    ap.add_argument('--sources',nargs='+')
    ap.add_argument('--replace',nargs='+')
    ap.add_argument('--force',action='store_true',help='overwrite only the work plan on inspect')
    a=ap.parse_args()
    a.root,a.work,a.out=a.input.resolve(strict=True),a.work.resolve(),a.out.resolve()
    if a.previous:
        a.previous=a.previous.resolve(strict=True)
    for folder in [a.root]+([a.previous] if a.previous else []):
        require(folder not in [a.work,a.out] and folder not in a.work.parents and folder not in a.out.parents,
                'keep work and output outside read-only inputs')
    require(a.work!=a.out and a.out not in a.work.parents and a.work not in a.out.parents,'separate output and work')
    a.work.mkdir(exist_ok=True,parents=True)
    a.case_file=a.case or a.root/'case.json'
    a.case=read_json(a.case_file)
    require(a.case.get("case_id") not in (None,""),"missing case_id")
    a.plan=a.work/"plan.json"
    if a.command=="inspect":
        inspect(a)
        return 0
    p=read_plan(a)
    with tempfile.TemporaryDirectory(dir=a.work,prefix="build-") as tmp:
        ref=Path(tmp)
        book,notes=compile_series(a,p,ref)
        if a.command=="build":
            for f in ref.rglob("*"):
                if f.is_file():
                    file=inside(a.out,f.relative_to(ref).as_posix())
                    data=f.read_bytes()
                    if not file.exists() or file.read_bytes()!=data:
                        write(file,data)
            print("Built",len(book['figures']),"panels in",a.out)
            for note in notes: print("REVIEW",note)
            return 0
        return check_all(a,p,ref,book,notes)


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,ET.ParseError,ImportError,subprocess.SubprocessError) as exc:
        raise SystemExit(f'ERROR {exc}. Check input, plan, dependencies and protected regions.')
