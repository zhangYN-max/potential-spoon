"""Semantic stage suggestions for editable diagrams. Review ambiguous slots before reuse."""
from collections import Counter
import math
import re
import xml.etree.ElementTree as ET

from compose import require
from geometry import I, NUM, matrix, xy, frames, nums
from inspect_case import tag, text
from svg_editor import (S, SHAPES, XL, effective, href, ids, isolated, parents_of, parse,
                        place, scope, set_attrs)

INACTIVE = {"defs","symbol","marker","clipPath","pattern","mask","metadata","desc","title"}
NUMBER = re.compile(NUM)


def number(v, default=0.0):
    m = NUMBER.match(str(v or "").strip())
    return float(m[0]) if m else default


def bounds(points):
    if not points:
        return None
    xx, yy = zip(*points)
    return [min(xx), min(yy), max(xx)-min(xx), max(yy)-min(yy)]


def corners(b):
    x,y,w,h = b
    return [(x,y),(x+w,y),(x,y+h),(x+w,y+h)]


def warp(m, b):
    return bounds([xy(m, *p) for p in corners(b)]) if m and b else None


def path_bounds(d):
    """Bound straight segments and conservative control hulls; review curved paths."""
    t = re.findall(f"[A-Za-z]|{NUM}", d.replace(","," "))
    i, cmd, start, pos, points = 0, "", (0,0), (0,0), []
    while i<len(t):
        if t[i].isalpha():
            cmd = t[i]
            i += 1
        op = cmd.upper()
        if op == "Z":
            pos,cmd = start,""
            continue
        n = {"M":2,"L":2,"H":1,"V":1,"A":7,"Q":4,"T":2,"S":4,"C":6}.get(op)
        if not n or i+n>len(t):
            return None
        coords = list(map(float,t[i:i+n]))
        i+=n
        x,y = pos
        a,b = pos if cmd.islower() else (0,0)
        if op == "H":
            pos = (a+coords[0],y)
        elif op == "V":
            pos = (x,b+coords[0])
        else:
            if op=="A":
                rx,ry = map(abs,coords[:2])
                points.extend([(x-rx,y-ry),(x+rx,y+ry)])
                coords=coords[-2:]
            points.extend((a+u,b+v) for u,v in zip(coords[:-2:2],coords[1:-2:2]))
            pos = (a+coords[-2], b+coords[-1])
        if op=="M":
            start=pos
            cmd="L" if cmd=="M" else "l"
        points.append(pos)
    return bounds(points)


def measure(e, table, seen=frozenset()):
    """Untransformed user units. A slot is replaced inside, not outside, its transform."""
    if e in seen or len(seen)>96:
        raise ValueError("cyclic or deep SVG")
    tn = tag(e)
    def val(k):
        return number(e.get(k))
    rect = [val(k) for k in ("x","y","width","height")]
    if tn in {"rect","image","svg"}:
        return rect
    if tn in {"circle","ellipse"}:
        rx,ry = val("rx") or val("r"),val("ry") or val("r")
        return [val("cx")-rx,val("cy")-ry,rx*2,ry*2]
    if tn=="path":
        return path_bounds(e.get("d",""))
    if tn in {"polygon","polyline"}:
        pp=nums(e.get("points",""))
        return bounds(list(zip(pp[::2],pp[1::2])))
    if tn=="line":
        return bounds([(val("x1"),val("y1")),(val("x2"),val("y2"))])
    if tn=="use":
        ref = table.get(href(e)[1:])
        if ref is None:
            return None
        if tag(ref) in {"symbol","svg"} and min(rect[2:])>0:
            return rect
        b=warp(matrix(ref.get("transform","")),measure(ref,table,seen|{e}))
        if b:
            return [rect[0]+b[0],rect[1]+b[1],*b[2:]]
    if tn in {"symbol","g","a"}:
        pp=[]
        for child in e:
            if tag(child) in INACTIVE or child.get("display")=="none":
                continue
            b = measure(child,table,seen|{e})
            tb = warp(matrix(child.get("transform","")),b)
            if tb:
                pp.extend(corners(tb))
        return bounds(pp)


def page(root):
    v = nums(root.get("viewBox",""))
    if len(v)==4 and min(v[2:])>0:
        return v
    return [0,0,number(root.get("width")),number(root.get("height"))]


def is_bg(e, canvas):
    if tag(e)!="rect":
        return False
    if e.get("data-role") in {"background","paper","canvas"}:
        return True
    if e.get("width")==e.get("height")=="100%":
        return True
    r=[number(e.get(k)) for k in ("x","y","width","height")]
    return bool(min(canvas[2:])>0 and all(abs(x-y)<.05 for x,y in zip(r,canvas)))


def stage_of(e):
    return next((e.get(k,"").strip() for k in
                 ("data-stage","data-stage-id","data-object","data-kind","data-category","data-type")
                 if e.get(k,"").strip()),"")


def clues(e):
    return " ".join(e.get(k,"") for k in ("id","class","data-role","role")).lower()


def arrow_role(e):
    if e.get("data-from") or e.get("data-to") or tag(e)=="marker":
        return True
    if any(e.get(k,"none")!="none" for k in ("marker-start","marker-end","marker-mid","marker")):
        return True
    return bool(re.search(r"(?<![a-z])(edge|connector|flowline|arrow|shaft|head|tip)(?![a-z]|ing)",clues(e)))


def visible(root):
    skip=set()
    for e in root.iter():
        if (e in skip or tag(e) in INACTIVE or e.get("display")=="none" or
                e.get("visibility") in {"hidden","collapse"} or number(e.get("opacity"),1)==0):
            skip.update(e)
        else:
            yield e


def label_pos(e, transform):
    if not transform:
        return None
    line=next((c for c in e.iter() if tag(c)=="tspan"),e)
    return xy(transform, *[number(e.get(k,line.get(k))) for k in ("x","y")])


def prepare(raw):
    """Keep adjacent pieces of a labelled stage together, excluding the scientific caption."""
    root=parse(raw)
    table=ids(root)
    for e in list(visible(root)):
        if tag(e)!="g" or not stage_of(e) or arrow_role(e):
            continue
        kids=list(e)
        parts=[c for c in kids if tag(c) in SHAPES]
        if len(parts)<2 or sum(tag(c)=="text" for c in kids)!=1:
            continue
        if any(arrow_role(child) or stage_of(child) or tag(child) in {"text","textPath"}
               for c in parts for child in c.iter()):
            continue
        start=kids.index(parts[0])
        if kids[start:start+len(parts)]!=parts:
            continue
        name=e.get("id")+"-art"
        while name in table:
            name="_"+name
        group=ET.Element(S+"g",id=name)
        table[name]=group
        group.extend(parts)
        e[start:start+len(parts)]=[group]
    return root


def scan(raw):
    root=prepare(raw)
    table, transforms, canvas=ids(root),frames(root),page(root)
    live=set(visible(root))
    labels=[n for n in root.iter() if n in live and tag(n)=="text" and text(n)]
    rows=[{"id":n.get("id"),"text":text(n),"at":label_pos(n,transforms[n])} for n in labels]
    candidates=[]
    warnings=[]
    pending=[(root,"",None)]
    while pending:
        e,primary,group=pending.pop()
        kind=tag(e)
        if e not in live or kind in {"text","tspan","line"} or is_bg(e,canvas):
            continue
        if arrow_role(e) and not stage_of(e):
            continue
        semantic=stage_of(e) or primary
        if e is root or kind in {"g","a"}:
            direct=[c for c in e if c in live and tag(c)=="text"]
            # A pure icon group forms one candidate. Never merge a container of nodes.
            objects=[c for c in e if c in live and tag(c) in SHAPES]
            many=(len(objects)>1 and (any(stage_of(c) or arrow_role(c) for c in objects)
                   or all(tag(c) in {"g","use"} for c in objects) and not semantic and group is None))
            descend=(e is root or kind=="a" or many or any(c in live and tag(c)=="text" for c in e.iter()))
            if descend:
                nearest=direct if e is not root and direct else group
                pending.extend((c,semantic,nearest) for c in reversed(list(e)))
                continue
        if kind not in SHAPES or kind=="svg" and e is root:
            continue
        try:
            box=measure(e,table)
            screen=warp(transforms[e],box)
        except (ValueError,TypeError):
            box=screen=None
        if not box or not screen or min(box[2:])<=0 or min(screen[2:])<=0:
            if semantic:
                warnings.append(f"{e.get('id')}: inspect geometry manually")
            continue
        if not semantic and not group:
            if min(screen[2:])<6 or max(screen[2:])>7*min(screen[2:]):
                continue
            if kind in {"polygon","polyline","path"} and not re.search(r"icon|asset|glyph|node",clues(e)):
                if min(screen[2:])<20 or e.get("fill")=="none":
                    continue
        candidates.append((e,semantic,group,box,screen))

    # Prefer explicit bindings, then grouping, then spatial proximity. A label is not reused.
    pairs=[]
    for i,(e,stage,group,b,screen) in enumerate(candidates):
        x,y,w,h=screen
        for j,l in enumerate(labels):
            explicit=l.get("data-label-for")==e.get("id") or l.get("id") in e.get("aria-labelledby","").split()
            inside=group and l in group
            pt=rows[j]["at"]
            if not pt and not (explicit or inside):
                continue
            u,v=pt or (x+w/2,y+h/2)
            dist=math.hypot(u-x-w/2,v-y-h/2)
            if not (explicit or inside):
                if group or dist>max(80,1.95*max(w,h)) or l.get("data-label-for"):
                    continue
                if l.get("data-role") in {"title","annotation","caption","subtitle"}:
                    continue
            rank=0 if explicit else 1 if inside else 2
            pairs.append((rank,dist,i,j))
    links,used={},set()
    for rank,dist,i,j in sorted(pairs):
        if i not in links and j not in used:
            links[i]=(j,rank)
            used.add(j)
    slots=[]
    group_sizes=Counter(tuple(map(id,g)) for _,_,g,_,_ in candidates if g)
    for i,(e,stage,group,box,screen) in enumerate(candidates):
        link=links.get(i)
        lab=labels[link[0]] if link else None
        name=text(lab) if lab is not None else ""
        fallback=e.get("aria-label") or e.get("data-asset") or ""
        if not (name or stage or fallback or re.search("icon|glyph|object|node|asset",clues(e))):
            continue
        source="stage" if stage else "grouped label" if link and link[1]<2 else "nearby label" if name else "unresolved"
        confidence="high" if (stage or name and link[1]<2) else "low"
        if group and (group_sizes[tuple(map(id,group))]>len(group) or len(group)>1 and link and link[1]!=0):
            confidence="low"
        key=stage or name or fallback or e.get("id")
        if not stage:
            key=" ".join(key.split()).lower()
        if confidence=="low":
            warnings.append(f"{e.get('id')}: {source}, confirm identity '{key}' and bounds")
        if any(tag(c)=="path" and re.search(r"[AaCcQqSsTt]",c.get("d","")) for c in e.iter()):
            warnings.append(f"{e.get('id')}: inspect curved path bounds before placement")
        slots.append({"target":e.get("id"),"stage":key,"label":lab.get("id") if lab is not None else "",
                      "text":name,"box":box,"screen_box":screen,"confidence":confidence,"basis":source})
    styles_seen=effective(root)
    palette=Counter()
    fonts=Counter()
    for e in live:
        props=styles_seen[e]
        if tag(e) in SHAPES|{"text","tspan"}:
            palette.update(props[k] for k in ("fill","stroke") if props.get(k) not in {None,"none"})
        if tag(e) in {"text","tspan"} and "font-family" in props:
            fonts[props["font-family"]]+=1
    return {"slots":slots,"warnings":warnings,"viewBox":canvas,"texts":rows,
            "palette":dict(sorted(palette.items())),"fonts":dict(sorted(fonts.items()))}


def styles(style):
    """Map explicit style aliases only. A bare array of swatches doesn't define semantic roles."""
    out={}
    def first(key,*paths):
        for path in (key,)+paths:
            v=style
            for name in path.split("."):
                if not isinstance(v,dict):
                    v=None
                    break
                v=v.get(name)
            if isinstance(v,(str,float,int)) and not isinstance(v,bool) and v!="":
                out[key]=v
                return
            if key=="icon_box_px" and isinstance(v,(tuple,list)) and len(v)==2:
                out[key]=list(v)
                return
    first("font","font-family","font_family","fontFamily","typography.font_family","typography.family",
          "typography.font","font.family","text.font","text.font_family","label.font","fonts.label")
    first("text_size_px","font_size","font-size","fontSize","font_size_px","text_size","label_size",
          "font.size","typography.font_size","typography.size","text.size","text.font_size","label.font_size")
    first("text_weight","font_weight","font-weight","typography.weight","font.weight","text.weight","text.font_weight")
    first("text_fill","text_color","font_color","label_color","text.color","text.fill","label.color",
          "typography.color","font.color","palette.text","colors.text","colors.label","textColor")
    first("background","background_color","bg","bg_color","background.fill","canvas.background",
          "palette.background","colors.background","backgroundColor")
    first("arrow_fill","arrow_color","connector_color","arrow.color","arrow.stroke","arrow.fill",
          "arrows.color","arrows.stroke","connector.stroke","palette.arrow","colors.arrow","colors.connector")
    first("shaft_width","arrow_width","arrow_stroke_width","arrow.stroke_width","arrow.width",
          "arrows.stroke_width","arrows.width","connector.stroke_width","line_width","stroke_width","strokeWidth")
    first("icon_box_px","icon_size","iconSize","icon_size_px","icon.size","icons.size")
    if "icon_box_px" in out and not isinstance(out["icon_box_px"],list):
        side=number(out["icon_box_px"])
        out["icon_box_px"]=[side,side]
    for category in ("style_tokens","tokens","style"):
        if isinstance(style.get(category),dict):
            out={**styles(style[category]),**out}
    return out


def role_attrs(style, role, stage=None):
    result={}
    aliases={"font":"font-family","size":"font-size","weight":"font-weight",
             "radius":"rx","line_width":"stroke-width","text_color":"fill","color":"fill"}
    accepted=set("fill stroke stroke-width font-family font-size font-weight font-style "
                 "stroke-linecap stroke-linejoin text-anchor letter-spacing rx ry".split())
    for scope in [style,style.get("roles"),style.get("type"),style.get("role_styles"),style.get("typography")]:
        if isinstance(scope,dict):
            obj=scope.get(role)
            if isinstance(obj,dict):
                for key,val in obj.items():
                    k=aliases.get(key,key).replace("_","-")
                    if k in accepted and isinstance(val,(str,int,float)):
                        result[k]=val
    if stage:
        for field in ("stage_colors","category_colors","object_colors"):
            mapping=style.get(field)
            if isinstance(mapping,dict) and isinstance(mapping.get(stage),str):
                result["fill"]=mapping[stage]
    return result


def mapping(style,options):
    result={}
    for m in [style.get("color_remapping",{}),style.get("color_map",{}),options.get("colors",{})]:
        if isinstance(m,dict):
            result.update({str(k).strip().lower():v for k,v in m.items() if isinstance(v,str)})
    return result


def remap(e, colors):
    for key in ("fill","stroke","color","stop-color"):
        old=e.get(key,"").strip().lower()
        if old in colors and old not in {"","transparent","none","inherit"}:
            set_attrs(e,{key:colors[old]})


def extract(raw,slot,style=None,options=None):
    """Create a self-contained master, with optional explicitly authorized style changes."""
    root=prepare(raw)
    node=ids(root)[slot["target"]]
    icon=isolated(root,node,slot["box"])
    style,options=style or {},options or {}
    colors=mapping(style,options)
    stage=slot.get("stage")
    for e in icon.iter():
        remap(e,colors)
    glyph=icon[-1]
    role=options.get("roles",{}).get(slot["target"]) or glyph.get("data-role","icon")
    # The outer target owns identity, state and label. Do not count the master twice.
    for k in ("data-stage","data-state","data-variant","data-stage-id","data-asset",
              "data-source-sha256","data-label-for","aria-labelledby","aria-describedby"):
        glyph.attrib.pop(k,None)
    spec=role_attrs(style,role,stage)
    if tag(glyph)=="g":
        # Never flatten a multi-colour icon into a single swatch.
        for child in glyph.iter():
            if child.get("data-role") in {"body","primary","icon-body"}:
                set_attrs(child,spec)
    elif tag(glyph) in {"rect","ellipse","circle","path","polygon"}:
        set_attrs(glyph,spec)
    return ET.tostring(icon,encoding="utf-8",xml_declaration=True)


def runs(n):
    if n.text:
        yield n,"text",n.text
    for c in n:
        if tag(c) in {"textPath","tspan","a"}:
            yield from runs(c)
        if c.tail:
            yield c,"tail",c.tail


def substitute(e,stage,terms,explicit,warnings):
    """Exact approved, scoped substitutions. Span runs keep their original markup."""
    parts=list(runs(e))
    source="".join(v for n,k,v in parts)
    if not source:
        return
    if explicit is not None:
        require(isinstance(explicit,str) and explicit.strip(),"invalid approved text")
        changes=[(0,len(source),explicit)]
    else:
        approved={}
        for row in terms:
            bound=row.get("stage") or "*"
            if bound!="*" and bound.lower()!=stage.lower():
                continue
            a,b=row.get("old"),row.get("new")
            require(isinstance(a,str) and a and isinstance(b,str) and b,"empty term")
            rank=int(bound!="*")
            if a in approved:
                prior,prev=approved[a]
                if prior>rank:
                    continue
                require(prior!=rank or b==prev,f"conflicting replacements for {a}")
            approved[a]=(rank,b)
        if not approved:
            return
        def pattern(word):
            left=r"(?<![a-zA-Z0-9_])" if word[0].isascii() and word[0].isalnum() else ""
            right=r"(?![a-zA-Z0-9_])" if word[-1].isascii() and word[-1].isalnum() else ""
            return left+re.escape(word)+right
        # Protect already-normalized phrases that contain a source term.
        tokens=set(approved)|{b for _,b in approved.values()}
        matcher="|".join(pattern(w) for w in sorted(tokens,key=lambda w:(-len(w),w)))
        changes=[(m.start(),m.end(),approved[m[0]][1]) for m in re.finditer(matcher,source)
                 if m[0] in approved and m[0]!=approved[m[0]][1]]
    if not changes:
        return
    # Apply right to left, preserving numeric scripts, unaffected runs and xml:space.
    offsets=[0]
    for n,k,v in parts:
        offsets.append(offsets[-1]+len(v))
    for a,b,new in reversed(changes):
        old=source[a:b]
        if old==new:
            continue
        require(NUMBER.findall(old)==NUMBER.findall(new),
                f"{e.get('id')}: check numeric changes in terminology before processing")
        while old and new and old[-1]==new[-1]:
            old,new,b=old[:-1],new[:-1],b-1
        while len(old)>1 and new and old[0]==new[0]:
            old,new,a=old[1:],new[1:],a+1
        if not old:
            # A prefix was added to an existing term.
            index=next(i for i,o in enumerate(offsets[1:]) if o>a)
            n,k,_=parts[index]
            value=getattr(n,k) or ""
            delta=a-offsets[index]
            setattr(n,k,value[:delta]+new+value[delta:])
            continue
        hit=[i for i in range(len(parts)) if offsets[i]<b and offsets[i+1]>a]
        if any(parts[i][0].get("baseline-shift","baseline") not in {"baseline","0","0px"} for i in hit):
            raise ValueError(f"{e.get('id')}: terms intersect superscript/subscript; edit scoped runs")
        if len(hit)>1:
            warnings.append(f"{e.get('id')}: review approved term across text spans")
        for i in hit:
            n,k,v=parts[i]
            v=getattr(n,k) or ""
            left=max(0,a-offsets[i])
            right=min(len(v),b-offsets[i])
            setattr(n,k,v[:left]+(new if i==hit[0] else "")+v[right:])


def apply(raw,slots,assets,style,terms,options=None):
    options=options or {}
    root=prepare(raw)
    import standards
    source_style=style
    style,_,_=standards.resolve(style,standards.unit_ratio(root,options),options)
    table,parents,canvas=ids(root),parents_of(root),page(root)
    active=set(visible(root))
    locked=set()
    for key in options.get("locked",[]):
        require(key in table,f"unknown locked id {key}")
        locked.update(table[key].iter())
    labels,art,targets={},set(),set()
    warnings=[]
    attr=options.get("attrs",{})
    roles=options.get("roles",{})
    translated=options.get("translations",{})
    for k in set(attr)|set(roles)|set(translated):
        require(k in table and table[k] not in locked,f"unknown/locked override {k}")
    tokens=styles(style)
    colors=mapping(style,options)
    for index,original in enumerate(slots):
        slot=dict(original)
        key,stage=slot["target"],slot["stage"]
        node=table[key]
        require(node is not root and node in active and node not in art,
                f"invalid or nested target {key}")
        require(not any(c in targets for c in node.iter()),f"overlapping glyphs at {key}")
        targets.add(node)
        art.update(node.iter())
        label=slot.get("label")
        if label:
            require(label not in labels and label in table and tag(table[label])=="text",
                    f"ambiguous or unknown text {label}")
            labels[label]=(key,stage)
        if any(c in locked for c in node.iter()):
            warnings.append(f"{key}: preserved locked glyph")
            continue
        node.set("data-stage",slot.get("semantic",stage))
        if stage in assets:
            if options.get("normalize_size") and "icon_box_px" in tokens:
                w,h=map(number,tokens["icon_box_px"])
                x,y,r,s=slot["box"]
                slot["box"]=[x+(r-w)*.5,y+(s-h)*.5,w,h]
            place(node,slot,assets[stage],table,index)
            art.update(node.iter())
        else:
            warnings.append(f"{key}: no assigned master for {stage}; original preserved")
            for piece in node.iter():
                remap(piece,colors)
            if tag(node) in {"rect","ellipse","circle","path","polygon"}:
                set_attrs(node,role_attrs(style,roles.get(key,"icon"),stage))
    marked=set()
    # Unmarked lines can be axes or measured data. Only style identifiable connectors.
    for e in root.iter():
        if e in art or e in locked:
            continue
        if arrow_role(e) or roles.get(e.get("id")) in {"shaft","tip","arrow","connector"}:
            marked.update(e.iter())
    for e in root.iter():
        if e in locked or e in art:
            continue
        kind,key=tag(e),e.get("id")
        role=roles.get(key) or e.get("data-role")
        if e not in active and e not in marked:
            continue
        remap(e,colors)
        if is_bg(e,canvas) or role in {"background","paper"}:
            if "background" in tokens:
                set_attrs(e,{"fill":tokens["background"]})
        elif kind=="text":
            st=stage_of(e) or role or "annotation"
            if key in labels:
                glyph,st=labels[key]
                e.set("data-label-for",glyph)
                role=role or "label"
            role=role or "annotation"
            e.set("data-role",role)
            if not any(c in locked for c in e.iter()):
                substitute(e,st,terms,translated.get(key),warnings)
            paint={b:tokens[a] for a,b in (("font","font-family"),("text_fill","fill"),
                   ("text_weight","font-weight"),("text_size_px","font-size")) if a in tokens}
            paint.update(role_attrs(style,role))
            set_attrs(e,paint)
            for span in e.iter():
                if tag(span)=="tspan" and span not in locked:
                    set_attrs(span,{k:v for k,v in paint.items() if k in span.attrib and
                              k in {"fill","font-family","font-weight"}})
        elif kind in {"polygon","polyline","line","path"}:
            tip=kind=="polygon" or bool(re.search("tip|head",clues(e))) or (
                kind=="path" and e.get("d","").strip().lower().endswith("z"))
            if role and role not in {"shaft","tip","arrow","connector","head","arrowhead","edge","flowline"}:
                set_attrs(e,role_attrs(style,role))
                continue
            if e in marked or role in {"shaft","tip","arrow","connector"}:
                role="tip" if tip else "shaft"
                e.set("data-role",role)
                if "arrow_fill" in tokens:
                    set_attrs(e,{"fill" if tip else "stroke":tokens["arrow_fill"]})
                    if tip and e.get("stroke","none")!="none":
                        set_attrs(e,{"stroke":tokens["arrow_fill"]})
                if not tip and "shaft_width" in tokens:
                    set_attrs(e,{"stroke-width":tokens["shaft_width"]})
                set_attrs(e,role_attrs(style,role))
        elif role:
            set_attrs(e,role_attrs(style,role))
    if "background" in tokens and not any(is_bg(e,canvas) for e in root if e not in art):
        if min(canvas[2:])>0 and options.get("add_background", True):
            key="series-paper"
            while key in table:
                key="_"+key
            paper=ET.Element(S+"rect",id=key)
            paper.attrib.update(zip(("x","y","width","height"),map(str,canvas)))
            paper.set("data-role","background")
            set_attrs(paper,{"fill":tokens["background"]})
            root.insert(0,paper)
    output=ids(root)
    for key,props in attr.items():
        require(key in output,f"override on displaced glyph child {key}")
        set_attrs(output[key],props)
    outcome=standards.analyse(root,source_style,options,role_attrs,apply=True)
    warnings.extend(outcome['warnings'])
    scope(root)
    return ET.tostring(root,encoding="utf-8",xml_declaration=True),warnings


