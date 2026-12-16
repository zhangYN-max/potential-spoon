"""Source choices, art direction and optional explicitly approved instrument studies."""
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET
import json
from compose import require
from inspect_case import tag
from reuse import write,inside,sha
import matching
import standards

def propose(plan,root,work,notes):
    choices=defaultdict(list)
    states=defaultdict(set)
    for f in plan['figures']:
        src=matching.prepare(inside(root,f['source']).read_bytes())
        nodes=matching.ids(src)
        for s in f['slots']:
            n=nodes.get(s['target'])
            if n is None:continue
            state=n.get("data-state") or n.get("data-variant") or s.get("variant","")
            if state:
                s["variant"]=state
                states[s["stage"]].add(state)
            if s.get('use'):
                choices[s['stage']].append(dict(source=[f['id'],s['target']],variant=state,
                    geometry=sum(tag(c) in ("rect","path","circle","ellipse","polygon","line","polyline") for c in n.iter()),
                    raster=any(tag(c)=="image" for c in n.iter()),box=s["box"]))
    for stage,items in choices.items():
        if stage in plan.get("assets",{}) or stage in plan.get("prior_stages",{}):continue
        if len(states[stage])>1:
            notes.append(f"{stage} has multiple scientific states. Split stage keys, retain original data-stage via semantic or preserve.")
        if len(items)>1:
            notes.append(f"{stage}: compare candidates in art-direction.json, choose a master by meaning and visible structure.")
    plan["studies"]={}
    write(work/"art-direction.json",dict(candidates=choices,style=plan['style'],
        panels=[dict(id=f['id'],source=f['source'],width_mm=f['options'].get('width_mm'),
                     instances=[{k:v for k,v in s.items() if k in ('stage','target','box','variant')} for s in f['slots']])
                     for f in plan['figures']],
        instruction="Confirm all data and permitted changes against the originals. Preserve named assets and all distinctions. "
        "Use the geometry reference for location, count, topology and orientation. Follow only the approved style reference for rendering. "
        "For permitted illustration generate a single text-free technical study in the approved view. Consistent precise contour and secondary structure strokes, "
        "measured white space, restrained semantic colour, no cartoon, decorative backing tiles, mascots, gloss or icons unrelated to the science. "
        "Do not introduce a measurement, sample state, apparatus detail or label. Typeset verified text separately."))

def author(plan,work,notes):
    """Do not infer an instrument or permission from a stage name."""
    for stage,item in (plan.get("studies") or {}).items():
        import technical
        require(item.get('approved') is True and str(item.get("basis") or "").strip(),
                "Review and record the shape evidence and authorization for "+stage)
        require(stage not in plan["assets"] and stage not in plan["prior_stages"],"study cannot replace an assigned asset")
        require(item["kind"] in technical.KINDS,"unsupported study, supply an approved SVG")
        view=standards.resolve(plan["style"])[0]
        opts={k:item.get(k,view.get(k)) for k in ("ink","accent","tint")}
        opts["paper"]=item.get("paper",view.get("background"))
        opts.update(width=item.get("width",1.5),features=item.get("features",{}))
        opts["plate_pattern"]=item.get('plate_pattern')
        data=technical.render(item["kind"],**{k:v for k,v in opts.items() if v is not None})
        if item.get("strict_palette",False):
            # Restrict optional tonal fills to the approved palette before registering the master.
            def rgb(v):
                require(len(v)==7 and v[0]=='#',"supply six-digit study swatches")
                return [int(v[i:i+2],16) for i in (1,3,5)]
            def closest(hexcode):
                c=rgb(hexcode)
                sw=[opts[k] for k in ("paper","tint","ink","accent") if opts.get(k)]
                require(len(sw)>=3,"confirm a complete palette before reducing study colours")
                return min(sw,key=lambda v:sum((x-y)**2 for x,y in zip(c,rgb(v))))
            root=ET.fromstring(data)
            for node in root.iter():
                for k in ("fill","stroke"):
                    if node.get(k,"").startswith("#"):
                        node.set(k,closest(node.get(k)))
                if item.get("uniform_stroke") and node.get("data-weight"):
                    node.set("data-weight","1")
                    node.set("stroke-width",str(opts["width"]))
                elif item.get("print_detail") and node.get("data-weight"):
                    factor=.64 if float(node.get("data-weight"))<.7 else 1.
                    node.set("data-weight",str(factor))
                    node.set("stroke-width",str(factor*opts["width"]))
            data=ET.tostring(root,encoding="utf8")
        path="studies/"+sha(data)[:18]+".svg"
        write(inside(work,path),data)
        plan['assets'][stage]="work:"+path
        notes.append(f"Check {stage} against {item['basis']}: colour, state, contour, silhouette and unsupported details")
