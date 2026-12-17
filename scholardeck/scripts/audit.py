"""Inspect the serialized file independently of the builder."""
from office import *
from layout import intersection
from exhibits import verify_chart, verify_table
from itertools import combinations
from collections import Counter

def verify(path,template,plan,spec):
    pkg=Package(path);src=Package(template)
    issues=[];pages=[]
    n=0
    def flag(code,detail,level='FAIL',shape=None):
        issues.append(dict(page=n,level=level,code=code,detail=detail,shape=shape))
    if len(pkg.original)!=len(plan['slides']):flag('PAGE_COUNT','Page count differs from plan')
    if pkg.dims!=src.dims:flag('PAGE_SIZE','Template canvas changed')
    if pkg.masters!=src.masters:flag('MASTERS_CHANGED','Master list differs')
    for k,v in pkg.data.items():
        if k.endswith('.rels'):
            part=pp.join(pp.dirname(pp.dirname(k)),pp.basename(k)[:-5])
            for r in xml(v):
                if r.get('TargetMode')=='External':continue
                dest=target(part,r.get('Target'))
                if dest not in pkg.data:flag('BROKEN_LINK',k+' -> '+dest)
    w,h=pkg.dims
    aligned={}
    for n,(part,expected,page) in enumerate(zip(pkg.original,spec['slides'],plan['slides']),1):
        before=len(issues)
        lay=pkg.related(part,'slideLayout')
        master=pkg.related(lay,'slideMaster')
        theme=pkg.related(master,'theme')
        links={}
        for key,p in [('layout',lay),('master',master),('theme',theme)]:
            if p!=expected[key] or not p or p not in src.data or pkg.data[p]!=src.data[p]:
                flag('INHERITANCE',key+' differs from original template: '+str(p))
            else:links[key]=dict(part=p,sha256=sha(pkg.data[p]))
        layout=next(l for l in pkg.layouts if l['part']==lay)
        sl=xml(pkg.data[part])
        objs={ident(s):s for s in shapes(sl)}
        if len(objs)!=len(shapes(sl)):flag('DUPLICATE_SHAPE','Duplicate shape id')
        if sl.get('show') in ('0','false'):flag('HIDDEN_SLIDE','Slide excluded from playback')
        if pkg.notes(part).strip()!=expected['notes'].strip() or not pkg.notes(part).strip():flag('NOTES','Missing or changed notes')
        if not page.get('notes') and not page.get('preserve_notes'):flag('NO_CUE','Speaker cue missing')
        rid=pkg.mapping(part)
        occupied=set();fields=[];positions=[]
        for obj in expected['shapes']:
            s=objs.get(obj['id']);key=obj['name'];kind=obj['kind']
            if s is None:flag('MISSING_SHAPE',key);continue
            p=ph(s);slot=None
            if p!=obj.get('ph'):flag('PLACEHOLDER_CHANGED',key)
            if p is not None:
                idx=int(p.get('idx',0))
                slot=next((t for t in layout['slots'] if t['idx']==idx),None)
                if not slot or (slot['type']!=p.get('type','obj') and p.get('type') not in (None,'obj')):flag('SLOT_NOT_FOUND',key)
                if idx in occupied:flag('DUPLICATE_SLOT',str(idx))
                occupied.add(idx)
                fields.append(dict(name=key,idx=idx,type=p.get('type','obj'),inherits_geometry=box(s) is None))
            b=box(s) or (slot and slot['box'])
            if b is None:flag('UNKNOWN_GEOMETRY',key,'UNVERIFIED');continue
            if max(abs(x-y) for x,y in zip(b,obj['box']))>.1:flag('GEOMETRY_CHANGED',key)
            x,y,bw,bh=b
            if x<-.3 or y<-.3 or x+bw>w+.3 or y+bh>h+.3 or min(bw,bh)<=0:flag('OUT_OF_BOUNDS',key)
            positions.append((key,b))
            for fixed in layout['fixed']:
                fb=fixed['box']
                if fb[2]*fb[3]<.17*w*h and intersection(b,fb)>8 and (fixed['text'] or 'logo' in fixed['name'].lower()):
                    flag('BRAND_COLLISION',key+' / '+fixed['name'],'WARNING',key)
            if kind in ('title','footer') and expected['action']=='compose':
                identity=(lay,key)
                v=[round(v,1) for v in b]+[obj.get('size')]
                if aligned.setdefault(identity,v)!=v:flag('STYLE_DRIFT',key+' differs from first occurrence','WARNING',key)
            if kind=='picture' and obj.get('source'):
                image=rid[s.find('.//a:blip',NS).get(q('r:embed'))]
                if sha(pkg.data[image])!=obj['image_sha256']:flag('IMAGE_CHANGED',key)
                iw,ih=obj['source']['pixels']
                if abs((bw/bh)/(iw/ih)-1)>.002:flag('IMAGE_DISTORTED',key)
            elif kind=='chart' and page.get('chart'):
                pth=rid[s.find('.//{http://schemas.openxmlformats.org/drawingml/2006/chart}chart').get(q('r:id'))]
                sheet=pkg.related(pth,'package')
                for i in verify_chart(pkg.data[pth],pkg.data[sheet],page['chart']):issues.append(dict(i,page=n,shape=key))
            elif kind=='table' and page.get('table'):
                for i in verify_table(s,page['table']):issues.append(dict(i,page=n,shape=key))
            elif obj['text'].strip()!=text(s).strip():flag('TEXT_CHANGED',key)
            if expected['action']=='compose' and kind in ('body','title','caption','footer'):
                sizes=[int(r.get('sz'))/100 for r in s.iter(q('a:rPr')) if r.get('sz')]
                if not sizes or min(sizes)<spec['style']['min_'+kind]:flag('MIN_FONT',key)
        for (a,b),(c,d) in combinations(positions,2):
            if intersection(b,d)>max(3,min(b[2]*b[3],d[2]*d[3])*.015):
                flag('OVERLAP',a+' / '+c,'FAIL' if expected['action']=='compose' else 'WARNING')
        if not fields:flag('NO_BOUND_PLACEHOLDERS','No slide-level template placeholders','WARNING')
        pages.append(dict(page=n,chain=links,placeholders=fields,objects=len(objs),notes_sha256=sha(pkg.notes(part).encode()),
                          issues=issues[before:]))
    return dict(pages=pages,issues=issues,metrics=dict(pages=len(pkg.original),inherited_pages=sum(len(p['chain'])==3 for p in pages),
        placeholder_pages=sum(bool(p['placeholders']) for p in pages),checked_objects=sum(p['objects'] for p in pages)))

def requirements(plan):
    slides=plan['slides'];c=plan.get('constraints',{})
    issues=[]
    def fail(code,detail,n=0,level='FAIL'):
        issues.append(dict(page=n,level=level,code=code,detail=detail))
    count=len(slides)
    for key,ok in [('exact_slides',count==c.get('exact_slides')),('min_slides',count>=c.get('min_slides',0)),('max_slides',count<=c.get('max_slides',9999))]:
        if key in c and not ok:fail('SLIDE_BUDGET',key+' requested '+str(c[key])+', actual '+str(count))
    total=sum(s.get('seconds',0) for s in slides)
    if 'max_seconds' in c or 'min_seconds' in c:
        if not c.get('min_seconds',0)<=total<=c.get('max_seconds',float('inf')):fail('TIME_BUDGET',str(total))
        for n,s in enumerate(slides,1):
            if s.get('seconds',0)<=0:fail('NO_TIME','Allocate presenter time',n)
    for role in c.get('required_kinds',[]):
        if role not in [s['kind'] for s in slides]:fail('MISSING_ROLE',role)
    for req in plan.get('requirements',[]):
        if not req.get('pages') or any(i<1 or i>count for i in req['pages']):fail('UNMAPPED_REQUIREMENT',str(req))
    if not plan.get('source_review'):fail('SOURCE_SCOPE','Record actual pages read and exclusions',0,'UNVERIFIED')
    if plan.get('starter'):
        for s in slides:
            if 'action' not in s:fail('AMBIGUOUS_EDIT','Declare edit, transfer or compose when a starter is provided')
    return issues
