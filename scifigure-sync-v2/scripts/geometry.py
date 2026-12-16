"""Conservative SVG affine checks for ordinary node diagrams, no renderer assumptions."""
import math
import re
from inspect_case import tag, css

I=(1,0,0,1,0,0)
NUM=r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?"

def mul(u,v):
    a,b,c,d,e,f=u
    A,B,C,D,E,F=v
    return (a*A+c*B,b*A+d*B,a*C+c*D,b*C+d*D,a*E+c*F+e,b*E+d*F+f)

def xy(m,x,y):
    a,b,c,d,e,f=m
    return a*x+c*y+e,b*x+d*y+f

def nums(s):
    if re.sub(NUM,"",s).strip(" \r\n\t,"):
        raise ValueError("unsupported units")
    return [float(t) for t in re.findall(NUM,s)]

def matrix(s):
    form=r"([a-zA-Z]+)\s*\(([^()]*)\)"
    if re.sub(form,"",s).strip(" \r\n\t,"):
        raise ValueError("unsupported transform")
    m=I
    for kind,spec in re.findall(form,s):
        p=nums(spec)
        if kind=="matrix" and len(p)==6:
            t=p
        elif kind=="translate" and len(p) in (1,2):
            t=(1,0,0,1,p[0],p[1] if len(p)>1 else 0)
        elif kind=="scale" and len(p) in (1,2):
            t=(p[0],0,0,p[-1],0,0)
        elif kind=="rotate" and len(p) in (1,3):
            theta=math.radians(p[0])
            c,d=math.cos(theta),math.sin(theta)
            x,y=p[1:] if len(p)==3 else (0,0)
            t=(c,d,-d,c,x-c*x+d*y,y-d*x-c*y)
        else:
            raise ValueError("unsupported transform")
        m=mul(m,t)
    return m

def frames(root):
    frames={}
    for parent in root.iter():
        try:
            above=frames.get(parent,I)
            if above is None or "transform" in css(parent.attrib):
                raise ValueError()
            here=mul(above,matrix(parent.get("transform","")))
        except ValueError:
            here=None
        frames[parent]=here
        for child in parent:
            frames[child]=None if tag(parent)=="svg" and parent is not root else here
    return frames

def center(group,frames):
    for e in group.iter():
        if tag(e) not in ("svg","image","rect","circle","ellipse","use"):
            continue
        m=frames[e]
        if m is None:
            return None
        try:
            if tag(e) in ("circle","ellipse"):
                return xy(m,float(e.get("cx",0)),float(e.get("cy",0)))
            w,h=float(e.get("width",0)),float(e.get("height",0))
            if w<=0 or h<=0:
                return None
            return xy(m,float(e.get("x",0))+w/2,float(e.get("y",0))+h/2)
        except ValueError:
            return None
    return None

def path_points(n):
    if tag(n)=="line":
        return [(float(n.get("x"+i,0)),float(n.get("y"+i,0))) for i in ("1","2")]
    if tag(n)=="path":
        d=n.get("d","").strip()
        if not d.startswith("M"):
            return []
        vals=nums(re.sub("[MLZz]"," ",d))
    elif tag(n) in ("polyline","polygon"):
        vals=nums(n.get("points",""))
    else:
        return []
    return list(zip(vals[::2],vals[1::2]))

def triangle(n):
    try:
        return (tag(n)=="polygon" or (tag(n)=="path" and n.get("d","").strip().lower().endswith("z"))) and len(path_points(n))==3
    except ValueError:
        return False

def line_issues(group,styles,frames,centers,seen):
    """Check actual endpoints of a simple shaft, then its triangular tip against the last segment."""
    a,b=centers.get(group.get("data-from")),centers.get(group.get("data-to"))
    if not a or not b or a==b:
        return [],["inspect edge endpoints"]
    lines,heads=[],[]
    for n in group.iter():
        if n not in styles or tag(n) not in ("path","line","polyline","polygon"):
            continue
        try:
            pts=path_points(n)
            if frames[n] is None:
                raise ValueError()
            pts=[xy(frames[n],*p) for p in pts]
        except ValueError:
            return [],["inspect complex path"]
        if len(pts)>=2:
            (heads if triangle(n) else lines).append(pts)
    if len(lines)!=1:
        return [],["inspect multi-part or custom connector"]
    bad,review=[],[]
    line=lines[0]
    points=tuple((round(x,4),round(y,4)) for x,y in line)
    signature=min(points,points[::-1])
    pair=frozenset((group.get("data-from"),group.get("data-to")))
    if signature in seen and pair!=seen[signature]:
        bad.append("different node pairs share the entire shaft; check missing or overlaid connector")
    seen[signature]=pair
    if math.dist(line[0],a)+math.dist(line[-1],b)>math.dist(line[0],b)+math.dist(line[-1],a)+1:
        bad.append("shaft closer to opposite endpoints")
    if len(heads)==1:
        points=heads[0]
        # Typical diagram arrowheads have a base perpendicular to the final segment.
        unit=(line[-1][0]-line[-2][0],line[-1][1]-line[-2][1])
        norm=math.hypot(*unit)
        if norm==0:
            review.append("degenerate last segment")
        else:
            proj=sorted((p[0]*unit[0]+p[1]*unit[1])/norm for p in points)
            if abs(proj[2]-proj[1])<0.1 and proj[1]-proj[0]>1:
                bad.append("triangular head points backwards")
            elif abs(proj[1]-proj[0])>0.1:
                review.append("irregular arrowhead")
            if min(math.dist(p,line[0]) for p in points)<min(math.dist(p,line[-1]) for p in points):
                bad.append("arrowhead near start, not end")
    return bad,review
