"""Move original objects into a target master. Unedited objects are never rasterized."""
from office import *
from layout import slots, intersection, measure
import math

def import_part(source,dest,part,prefix,cache):
    if part in cache:return cache[part]
    if part.startswith(('ppt/slides/','ppt/slideLayouts/','ppt/slideMasters/','ppt/notesSlides/')):
        raise ValueError('Cross-slide link requires explicit remap: '+part)
    out=pp.join(pp.dirname(part),prefix+pp.basename(part))
    cache[part]=out
    dest.put(out,source.data[part],source.mime(part))
    rr=source.relations(part)
    for r in rr:
        if r.get('TargetMode')=='External':
            if not r.get('Type').endswith('/hyperlink'):raise ValueError('External data dependency: '+part)
            continue
        sub=import_part(source,dest,target(part,r.get('Target')),prefix,cache)
        r.set('Target',pp.relpath(sub,pp.dirname(out)))
    if len(rr):dest.put(relpath(out),pack(rr))
    return out

def replace_text(s,edit):
    paragraphs=list(s.iter(q('a:p')))
    if 'cell' in edit:
        i,j=edit['cell']
        tr=list(s.iter(q('a:tr')))[i]
        paragraphs=list(tr.findall(q('a:tc'))[j].iter(q('a:p')))
    before=edit['before']
    if not before or '\n' in before:raise ValueError('before must be a nonempty single paragraph fragment')
    hits=[]
    for par in paragraphs:
        ts=list(par.iter(q('a:t')))
        raw=''.join(v.text or '' for v in ts)
        if raw.count(before)>1:raise ValueError('ambiguous edit: '+before)
        if before in raw:hits.append((ts,raw.index(before)))
    if len(hits)!=1:raise ValueError('expected a unique original phrase: '+before)
    ts,start=hits[0]
    end=start+len(before);offset=0
    for v in ts:
        raw=v.text or '';last=offset+len(raw)
        if offset<end and last>start:
            v.text=raw[:max(0,start-offset)]+(edit['after'] if offset<=start else '')+raw[max(end-offset,0):]
        offset=last

def _rescale(nodes,attr,total):
    """Preserve row/column proportions and exact EMU totals."""
    original=[int(e.get(attr)) for e in nodes]
    if not original or min(original)<=0:
        raise ValueError('Table requires positive grid sizes')
    before=sum(original);acc=last=0
    for elem,value in zip(nodes,original):
        acc+=value
        end=(acc*total+before//2)//before
        if end<=last:raise ValueError('Table grid too small for target box')
        elem.set(attr,str(end-last))
        last=end

def _position(s,b,old):
    """Update the outer frame while keeping crop, rotation, and group coordinates."""
    if s.tag==q('p:pic'):
        if not old or min(old[2:])<=0:raise ValueError('Cannot resolve picture ratio #'+ident(s))
        w,h=old[2:]
        scale=min(b[2]/w,b[3]/h)
        b=[b[0]+(b[2]-scale*w)/2,b[1]+(b[3]-scale*h)/2,scale*w,scale*h]
    if s.tag==q('p:graphicFrame'):
        parent,tag,at=s,'p:xfrm',1
    else:
        prop='p:grpSpPr' if s.tag==q('p:grpSp') else 'p:spPr'
        parent,tag,at=s.find(q(prop)),'a:xfrm',0
        if parent is None:raise ValueError('Cannot position shape #'+ident(s))
    transform=parent.find(q(tag))
    if transform is None:
        parent.insert(at,xfrm(None,b,tag))
    else:
        for pos,(child,x,y,u,v) in enumerate([('a:off','x','y',b[0],b[1]),('a:ext','cx','cy',b[2],b[3])]):
            elem=transform.find(q(child))
            if elem is None:
                elem=node(child);transform.insert(pos,elem)
            elem.set(x,str(round(u*EMU)));elem.set(y,str(round(v*EMU)))
    tbl=s.find('a:graphic/a:graphicData/a:tbl',NS)
    if tbl is not None:
        _rescale(tbl.findall('a:tblGrid/a:gridCol',NS),'w',round(b[2]*EMU))
        _rescale(tbl.findall('a:tr',NS),'h',round(b[3]*EMU))
    return b

def _overrides(page,mapping,dims):
    boxes=page.get('object_boxes',{})
    for j,b in boxes.items():
        if j not in mapping:raise ValueError('Unknown object_boxes shape #'+str(j))
        if (not isinstance(b,(list,tuple)) or len(b)!=4 or
                not all(type(t) in (int,float) and math.isfinite(t) for t in b) or
                min(b[:2])<0 or min(b[2:])<=0 or any(b[k]+b[k+2]>dims[k]+.01 for k in (0,1))):
            raise ValueError('object_boxes requires in-bounds [x,y,w,h] in points for #'+j)
    return dict(boxes)

def _caption_boxes(mapping,areas,manual):
    """Recognize unambiguous named captions, irrespective of z order."""
    pairs={}
    names={j:s.find('./*/p:cNvPr',NS).get('name','') for j,s in mapping.items()}
    for j,s in mapping.items():
        if j not in areas or s.tag not in (q('p:pic'),q('p:graphicFrame')):continue
        if not names[j] or list(names.values()).count(names[j])!=1:continue
        ids=[k for k,v in names.items() if v==names[j]+'-caption' and
             mapping[k].tag==q('p:sp') and ph(mapping[k]) is None and text(mapping[k])]
        if len(ids)!=1:continue
        key=ids[0];cap=mapping[key]
        if key in areas and key not in manual:continue
        x,y,w,h=areas[j]
        if key not in manual:
            old=box(cap)
            size=max([int(r.get('sz'))/100 for r in cap.iter(q('a:rPr')) if r.get('sz')] or [14])
            est,_=measure(text(cap).splitlines(),size,[x,y,w,h],('',''),0)
            ch=max(old[3] if old else 0,est+2)
            areas[key]=[x,y+h-ch,w,ch]
        cx,cy,cw,ch=areas[key]
        if (j not in manual or key not in manual) and intersection(areas[j],areas[key])>0:
            if cy>=y+h/2:areas[j]=[x,y,w,cy-y-4]
            else:areas[j]=[x,cy+ch+4,w,y+h-cy-ch-4]
        if areas[j][3]<24 or intersection(areas[j],areas[key])>.01:
            raise ValueError('Resolve media/caption conflict with object_boxes for #'+j+' and #'+key)
        pairs[key]=j
    return pairs

def move(source,dest,page,n,layout,flag,log):
    i=page['original']
    if not 1<=i<=len(source.original):raise ValueError('Invalid original slide')
    src=source.original[i-1]
    out=f'ppt/slides/slide{n}.xml'
    root=xml(source.data[src])
    mapping={ident(s):s for s in shapes(root)}
    protected=set(map(str,page.get('protect',[])))
    if not protected<=mapping.keys():raise ValueError('Unknown protected shape')
    for edit in page.get('edits',[]):
        j=str(edit['id'])
        if j in protected:raise ValueError('protected shape #'+j)
        replace_text(mapping[j],edit)
        log.append(dict(page=n,original=i,op='replace',**edit))
    transfer=page['action']=='transfer'
    if transfer:
        for e in root.xpath('./p:cSld/p:bg|./p:clrMapOvr',namespaces=NS):e.getparent().remove(e)
    remaining=slots(layout,'title')+slots(layout,'body')+slots(layout,'footer')
    old=next(l for l in source.layouts if l['part']==source.related(src,'slideLayout'))
    spec=[];roles=page.get('map',{})
    manual=_overrides(page,mapping,dest.dims)
    if protected & manual.keys():raise ValueError('protected shape #'+sorted(protected & manual.keys())[0])
    assigned={};areas=dict(manual)
    if transfer:
        if not set(roles)<=mapping.keys():raise ValueError('Unknown shape in map')
        # Explicit routes reserve their slots even if they occur last in draw order.
        for j in [*roles,*(k for k in mapping if k not in roles and ph(mapping[k]) is not None)]:
            a=ph(mapping[j]) or {}
            typ=a.get('type','obj')
            idx=int(a.get('idx',0))
            if j in roles:
                cand=next((k for k in remaining if k['idx']==roles[j]),None)
            else:
                valid=[k for k in remaining if k['role']==group(typ) and
                       (group(typ)!='footer' or k['type']==typ)]
                cand=min(valid,key=lambda k:(k['idx']!=idx,k['type']!=typ),default=None)
            if cand is None:raise ValueError('No compatible slot for #'+j+'; set map, choose layout or recompose')
            remaining.remove(cand)
            assigned[j]=cand
            areas.setdefault(j,cand['box'])
    captions=_caption_boxes(mapping,areas,manual) if transfer else {}
    for j,s in mapping.items():
        a=ph(s)
        idx=int((a or {}).get('idx',0))
        slot=next((k for k in old['slots'] if k['idx']==idx),None) if a is not None else None
        b=box(s) or (slot and slot['box'])
        role=group((a or {}).get('type','obj'))
        if j in assigned:
            cand=assigned[j]
            nv=s.find('./*/p:nvPr',NS)
            el=nv.find(q('p:ph'))
            if el is None:el=node('p:ph',nv)
            el.attrib.clear();el.attrib.update(cand['ph'])
            role=cand['role']
            if s.tag==q('p:sp') and j not in protected and page.get('retarget_style',True):
                for v in s.xpath('.//a:rPr|.//a:defRPr|.//a:endParaRPr',namespaces=NS):
                    for c in list(v):
                        if X.QName(c).localname in ('latin','ea','cs','solidFill'):v.remove(c)
                    v.attrib.pop('sz',None)
            log.append(dict(page=n,original=i,id=j,op='remap',old_idx=idx,new_idx=cand['idx']))
        if j in areas:
            if j in assigned and s.tag==q('p:sp') and j not in manual:
                for x in s.findall('p:spPr/a:xfrm',NS):x.getparent().remove(x)
                b=areas[j]
            else:
                b=_position(s,areas[j],b)
            if j in manual or j in captions:
                log.append(dict(page=n,original=i,id=j,op='position',box=b,caption_for=captions.get(j)))
        elif transfer and a is None:
            flag('UNMAPPED_OBJECT','Preserved absolute position #'+j)
        if not b:
            flag('UNRESOLVED_BOX','#'+j,'UNVERIFIED')
            continue
        kind=('picture' if s.tag==q('p:pic') else 'table' if s.find('.//a:tbl',NS) is not None else
              'chart' if s.find('.//{http://schemas.openxmlformats.org/drawingml/2006/chart}chart') is not None
              else 'caption' if j in captions else role)
        spec.append(dict(name=s.find('./*/p:cNvPr',NS).get('name'),id=j,kind=kind,box=b,text=text(s),font='',size=0,ph=ph(s)))
    rr=rels();cache={}
    for r in source.relations(src):
        kind=r.get('Type').split('/')[-1]
        if kind in ('slideLayout','notesSlide'):continue
        obj=deepcopy(r)
        if r.get('TargetMode')=='External':
            if kind!='hyperlink':raise ValueError('Linked external content')
        else:
            path=target(src,r.get('Target'))
            if kind=='slide':
                f=source.original.index(path)+1
                if f not in dest.page_map:raise ValueError('link target removed')
                path=f'ppt/slides/slide{dest.page_map[f]}.xml'
            else:path=import_part(source,dest,path,'sd'+str(n)+'_',cache)
            obj.set('Target',pp.relpath(path,pp.dirname(out)))
        rr.append(obj)
    note=source.notes(src)
    log.append(dict(page=n,original=i,op=page['action'],protected=sorted(protected),source=src,
        input_objects=len(mapping),output_objects=len(shapes(root)),notes_preserved=not page.get('replace_notes')))
    return root,rr,spec,note
