"""Resolve style declarations while keeping the original style file portable."""
import copy
import math
import re

from geometry import matrix, nums
from inspect_case import tag
from svg_editor import effective, set_attrs
from compose import require

def flat(d,prefix=""):
    for k,v in d.items():
        path=prefix+str(k)
        if isinstance(v,dict):
            yield from flat(v,path+".")
        else:
            yield path,v

def clean(k):
    return re.sub(r"([a-z0-9])([A-Z])",r"\1_\2",k).casefold().replace("-","_")

def positive(v):
    if isinstance(v,bool):return False
    try: return math.isfinite(float(v)) and float(v)>0
    except (TypeError,ValueError):return False

def fmt(v):
    return f"{v:.8g}" if isinstance(v,float) else str(v)

def resolve(source,units=None,options=None):
    """Return a rendering view, an audit trail and unassigned entries. Units are SVG units per pt."""
    options=options or {}
    view=copy.deepcopy(source)
    roles=view.get("roles",{})
    if not isinstance(roles,dict):roles={}
    view["roles"]=roles
    rows={}
    notes=[]
    paths={clean(k):(k,v) for k,v in flat(source)}
    def choose(dest,*names):
        hits=[paths[n] for n in names if n in paths and paths[n][1] not in ("",None)]
        if not hits:return None
        k,v=hits[0]
        if any(str(x)!=str(v) for _,x in hits[1:]):
            notes.append(f"Conflicting {dest} entries, check "+", ".join(a for a,_ in hits))
        rows[k]=dest
        for a,x in hits[1:]:
            if x==v:rows[a]=dest
        return v
    def setkey(key,*paths):
        v=choose(key,*paths)
        if v is not None:view[key]=v
    setkey("font","font","font_family","typography.font_family","typography.family","text.font_family",
           "text.font","font.family","font.name","typography.font","fonts.family","font_name","fonts.label")
    if isinstance(view.get('font'),dict):view.pop('font')
    setkey("text_size_px","text_size_px","font_size_px","font_size","text_size","typography.font_size",
           "typography.size","font.size","text.size","text.font_size","typography.size_px","typography.font_size_px")
    setkey("text_weight","text_weight","font_weight","typography.weight","typography.font_weight","font.weight","text.weight","text.font_weight")
    setkey("text_fill","text_fill","text_color","font_color","text.fill","label_color","text.color",
           "palette.text","palette.text_color","typography.color","typography.text_color","font.color","label.color","colors.text","colors.label")
    setkey("background","background","background_color","canvas.background","bg","bg_color","background.fill",
           "palette.background","palette.bg","palette.paper","colors.background","colors.bg","canvas.background_color")
    setkey("base_width","stroke_width","stroke_width_px","line_width","line_width_px","geometry.stroke_width",
           "geometry.line_width","geometry.stroke_width_px","geometry.line_width_px","stroke.width","line.width")
    setkey("frame_radius","corner_radius","border_radius","rect_border_radius_px","radius","corner_radius_px",
           "geometry.corner_radius","geometry.radius","geometry.rect_border_radius_px","geometry.corner_radius_px",
           "geometry.border_radius","geometry.rect_radius","border_radius_px")
    setkey("shaft_width","shaft_width","arrow_width","arrow_stroke_width","arrow.width","arrow.stroke_width",
           "arrows.stroke_width","arrows.width","geometry.arrow_stroke_width","geometry.arrow_width_px","connector.stroke_width","arrow.line_width")
    setkey("arrow_fill","arrow_fill","arrow_color","connector_color","arrow.color","arrow.stroke","arrow.fill",
           "arrows.color","arrows.stroke","connector.stroke","palette.arrow","palette.arrows","palette.connector",
           "colors.arrow","colors.connector","palette.edge")
    setkey("ink","ink","palette.ink","colors.ink","palette.stroke","palette.outline","palette.line","stroke_color")
    setkey("accent","accent","palette.accent","colors.accent","palette.primary")
    setkey("tint","tint","palette.tint","palette.secondary_fill","colors.tint")
    setkey("node_fill","node_fill","palette.node_fill","colors.node_fill","palette.box_fill","palette.node")
    setkey("node_stroke","node_stroke","palette.node_stroke","colors.node_stroke","palette.border")
    sizes=("title","subtitle","label","annotation","note","caption","body","legend","node","sublabel","edge_label","panel_label","axis","tick","unit")
    for role in sizes:
        size=choose(role+".size",*[prefix+role for prefix in ("font_sizes.","font_sizes_px.","typography.font_sizes.",
                    "typography.font_sizes_px.","typography.sizes.","fonts.sizes.","text_sizes.","font_size.")],
                    role+"_font_size",role+"_size",role+"_size_px","typography."+role+"_size","typography."+role+"_size_px")
        physical=choose(role+".pt","print.font_pt."+role,"print.font_sizes_pt."+role,"typography.font_sizes_pt."+role)
        if physical is not None:
            if units and positive(physical):size=float(physical)*units
            else:notes.append(f"Cannot apply {role} in pt without valid size and width_mm")
        if size is not None:
            if not isinstance(roles.get(role),dict):roles[role]={}
            roles[role]["font-size"]=fmt(size)
    for k,names in [("base_width",("print.stroke_pt","print.line_pt")),("shaft_width",("print.arrow_pt",)),
                    ("text_size_px",("print.font_pt","font_size_pt"))]:
        v=choose(k,*names)
        if v is not None:
            if units and positive(v):view[k]=float(v)*units
            else:notes.append(f"Cannot apply {k} in pt without valid size and width_mm")
    if "base_width" in view:view.setdefault("shaft_width",view["base_width"])
    if "ink" in view:
        view.setdefault("text_fill",view["ink"])
        view.setdefault("arrow_fill",view.get("accent",view["ink"]))
    for key,value in flat(source):
        if key in rows:continue
        prefix=key.split('.')[0]
        if prefix in ("roles","type","role_styles","tokens","style_tokens","style","object_colors","category_colors",
                      "stage_colors","color_map","color_remapping","png_scale","print_width_mm","icon_box_px","icon_size","icons","icon"):
            rows[key]="check direct rule"
        elif key in options.get("style_decisions",{}):
            rows[key]="manual: "+str(options["style_decisions"][key])
        else:
            rows[key]="unresolved"
            notes.append(f"Unassigned style entry {key} — map its role or document why it does not apply")
    return view,rows,notes

def view_scale(n):
    if tag(n)!="svg" or not n.get("viewBox"):return 1.
    try:
        w,h=(float(n.get(k)) for k in ("width","height"))
        a,b=nums(n.get("viewBox"))[-2:]
        return min(w/a,h/b)
    except (TypeError,ValueError,ZeroDivisionError):
        return None

def walk(root):
    """Propagate isotropic scale, including nested SVG viewports. Flag anisotropy."""
    def step(n,s,skip=False):
        try:
            a,b,c,d,_,_=matrix(n.get("transform",""))
            x,y=math.hypot(a,b),math.hypot(c,d)
            if abs(x-y)>1e-5 or abs(a*c+b*d)>1e-5: s=None
            elif s:s*=x
            if n is not root and tag(n)=="svg":
                z=view_scale(n)
                s=s*z if z and s else None
        except (TypeError,ValueError):s=None
        skip=skip or tag(n) in ("defs","symbol","metadata","mask","clipPath","pattern","marker")
        yield n,s,skip
        for c in n: yield from step(c,s,skip)
    return step(root,1.)

def unit_ratio(root,opts):
    width=opts.get("width_mm")
    if not positive(width):return None
    try:
        vw=nums(root.get("viewBox"))[2] if root.get("viewBox") else float(root.get("width").removesuffix("px"))
        return vw*25.4/(72*float(width))
    except (ValueError,IndexError,AttributeError):return None

def analyse(root,style,options,role_attrs,apply=False):
    """Inspect actual delivered attributes independently of whether the transform was run."""
    view,links,notes=resolve(style,unit_ratio(root,options),options)
    props=effective(root)
    locked=set(options.get("locked",[]))
    art=set(options.get('restyle_art',[]))
    if locked & art:raise ValueError("Cannot restyle a locked asset")
    lines=[]
    positions={}
    def expect(el,k,wanted,role,s=1,metric=False):
        if wanted is None or isinstance(wanted,(list,dict)):return
        value=wanted
        if metric and positive(wanted):
            if not s:
                notes.append(f"{el.get('id',role)}: inspect non-uniform scaling")
                return
            value=float(wanted)/s
        if apply:
            set_attrs(el,{k:fmt(value)})
            return
        actual=el.get(k,props[el].get(k))
        same=str(actual).casefold()==fmt(value).casefold()
        try:same=abs(float(actual)-float(value))<=max(1e-5,abs(float(value))*1e-5)
        except (TypeError,ValueError):pass
        lines.append(dict(target=el.get("id") or positions[el],role=role,property=k,
                          expected=fmt(value),observed=actual,match=same))
    family={}
    for i,(el,scale,skip) in enumerate(walk(root)):
        positions[el]=f"svg[{i}]"
        key=el.get("id")
        mark=options.get("roles",{}).get(key) or el.get("data-role","")
        protected,art_id,inside,inside_node=family.get(el,(False,None,False,False))
        protected=protected or key in locked or el.get("data-protected")=="true"
        if key in art:art_id=key
        inside=inside or bool(el.get("data-asset"))
        node=mark in ("node","panel","box","frame","container","card","process")
        for ch in el:family[ch]=(protected,art_id,inside,inside_node or node)
        if skip or protected or (inside and not art_id):continue
        kind=tag(el)
        if key in options.get("attrs",{}):
            for k,v in options["attrs"][key].items():expect(el,k,v,"override")
            continue
        if kind=="text":
            role=mark or "annotation"
            attrs=role_attrs(view,role)
            for k,t in [("font-family","font"),("font-size","text_size_px"),("fill","text_fill"),("font-weight","text_weight")]:
                v=attrs.get(k,view.get(t))
                if k in attrs or t in view:
                    expect(el,k,v,role,scale,k=="font-size")
            continue
        if mark in ("background","paper","canvas"):
            expect(el,"fill",view.get("background"),mark)
            continue
        if kind in ("line","path","polyline","polygon") and mark in ("tip","shaft","arrow","connector","edge","head","flowline","arrowhead"):
            tip=mark in ("tip","head","arrowhead")
            attrs=role_attrs(view,mark)
            paint="fill" if tip else "stroke"
            expect(el,paint,attrs.get(paint,view.get("arrow_fill")),mark)
            if not tip:expect(el,"stroke-width",attrs.get("stroke-width",view.get("shaft_width")),mark,scale,True)
            continue
        shape=kind in ("rect","line","polyline","circle","polygon","ellipse","path")
        if not shape:continue
        if art_id:
            # Only explicitly approved art may be repainted. Retain all structural geometry.
            color_map=options.get("art_colors",{})
            for target in ("fill","stroke"):
                old=el.get(target,props[el].get(target,'none'))
                if old in ("none","transparent") or old.startswith("url("):continue
                p=el.get("data-"+target) or color_map.get(old.lower())
                if not apply and not p:
                    p=next((role for role in ("accent","ink","tint","background")
                            if str(view.get(role,"")).lower()==old.lower()),None)
                if p=="paper":p="background"
                if p and p in view:expect(el,target,view[p],art_id)
                if target=="stroke":
                    if not p and view.get("ink") and options.get("line_ink"):expect(el,target,view['ink'],art_id)
                    weight=float(el.get("data-weight","1"))
                    sw=view.get("base_width")
                    if positive(sw):
                        expect(el,"stroke-width",float(sw)*weight,art_id,scale,True)
        elif node or inside_node and kind=="rect":
            attrs=role_attrs(view,mark or "node")
            if kind=="rect":
                for k in ("rx","ry"):
                    expect(el,k,attrs.get(k,attrs.get('rx',view.get("frame_radius"))),mark,scale,True)
                expect(el,"fill",attrs.get("fill",view.get("node_fill")),mark)
            if props[el].get("stroke","none")!="none" or view.get("node_stroke"):
                expect(el,"stroke",attrs.get("stroke",view.get("node_stroke",view.get("ink"))),mark)
                expect(el,"stroke-width",attrs.get("stroke-width",view.get("base_width")),mark,scale,True)
    mismatch=[x for x in lines if not x['match']]
    return dict(fields=links,checks=lines,issues=mismatch,warnings=list(dict.fromkeys(notes)))
