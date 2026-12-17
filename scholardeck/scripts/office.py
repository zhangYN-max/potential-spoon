"""Transitional PresentationML. Follow relationships, not filenames or slide numbers."""
import hashlib, posixpath as pp, zipfile, re
from pathlib import Path
from urllib.parse import unquote
from copy import deepcopy
from lxml import etree as X

A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
K = 'http://schemas.openxmlformats.org/package/2006/relationships'
C = 'http://schemas.openxmlformats.org/package/2006/content-types'
NS = dict(p=P,a=A,r=R,k=K,c=C)
PR = 'ppt/presentation.xml'
MIME = 'application/vnd.openxmlformats-officedocument.presentationml.'
EMU = 12700

def q(s):
    pre,local=s.split(':')
    return '{'+NS[pre]+'}'+local

def node(tag,parent=None,**attrs):
    e=X.Element(q(tag),nsmap={i:NS[i] for i in 'par'} if tag.startswith('p:') and parent is None else None)
    for k,v in attrs.items():
        e.set(q(k) if ':' in k else k,str(v))
    if parent is not None: parent.append(e)
    return e

def xml(data):
    return X.fromstring(data,X.XMLParser(resolve_entities=False,no_network=True,load_dtd=False))

def pack(root):
    return X.tostring(root,xml_declaration=True,encoding='UTF-8',standalone=True)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def relpath(part):
    return pp.join(pp.dirname(part),'_rels',pp.basename(part)+'.rels')

def target(part,raw):
    return pp.normpath(pp.join(pp.dirname(part),unquote(raw.split('#')[0]))).lstrip('/')

def rels():
    return X.Element(q('k:Relationships'),nsmap={None:K})

def link(rs,src,dest,kind,rid=None):
    used={x.get('Id') for x in rs}
    rid=rid or next('rId'+str(i) for i in range(1,len(used)+2) if 'rId'+str(i) not in used)
    node('k:Relationship',rs,Id=rid,Type=R+'/'+kind,Target=pp.relpath(dest,pp.dirname(src) or '.'))
    return rid

def shapes(root):
    return [s for s in root.find('p:cSld/p:spTree',NS) if s.find('./*/p:cNvPr',NS) is not None and s.tag!=q('p:nvGrpSpPr')]

def ph(s):
    e=s.find('./*/p:nvPr/p:ph',NS)
    return dict(e.attrib) if e is not None else None

def ident(s):
    return s.find('./*/p:cNvPr',NS).get('id')

def text(s):
    return '\n'.join(''.join(p.itertext(q('a:t'))) for p in s.iter(q('a:p'))).strip()

def box(s):
    x=s.find('./*/a:xfrm',NS)
    if x is None: x=s.find('p:xfrm',NS)
    if x is None: return None
    off,ext=x.find(q('a:off')),x.find(q('a:ext'))
    if off is None or ext is None: return None
    return [round(int(t.get(k))/EMU,3) for t,k in [(off,'x'),(off,'y'),(ext,'cx'),(ext,'cy')]]

def xfrm(parent,b,tag='a:xfrm'):
    x=node(tag,parent)
    node('a:off',x,x=round(b[0]*EMU),y=round(b[1]*EMU))
    node('a:ext',x,cx=round(b[2]*EMU),cy=round(b[3]*EMU))
    return x

def canvas(tag='p:sld',**attrs):
    root=node(tag,**attrs)
    cs=node('p:cSld',root)
    st=node('p:spTree',cs)
    nv=node('p:nvGrpSpPr',st)
    node('p:cNvPr',nv,id=1,name='')
    node('p:cNvGrpSpPr',nv)
    node('p:nvPr',nv)
    node('p:grpSpPr',st)
    return root,st

def base_shape(st,num,name,placeholder=None,typ='sp'):
    s=node('p:'+typ,st)
    nv=node('p:nv'+typ.capitalize()+'Pr',s)
    node('p:cNvPr',nv,id=num,name=name)
    node('p:cNv'+typ.capitalize()+'Pr',nv)
    n=node('p:nvPr',nv)
    if placeholder is not None: node('p:ph',n,**placeholder)
    return s

def get_style(e):
    if e is None: return {}
    result={}
    for rp in e.xpath('./p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr|./a:lvl1pPr/a:defRPr',namespaces=NS):
        if rp.get('sz'): result['size']=float(rp.get('sz'))/100
        for lang in ['latin','ea']:
            f=rp.find(q('a:'+lang))
            if f is not None: result[lang]=f.get('typeface')
        cl=rp.find('a:solidFill/*',NS)
        if cl is not None: result['color']=cl.get('val')
    return result

def group(t):
    return 'title' if t in ('title','ctrTitle') else 'footer' if t in ('dt','ftr','sldNum','hdr') else 'body'

class Package:
    def __init__(self,path):
        with zipfile.ZipFile(path) as z:
            items=z.infolist()
            if sum(i.file_size for i in items)>700_000_000 or len(items)>30000: raise ValueError('package too large')
            self.data={i.filename:z.read(i) for i in items if not i.is_dir()}
        if PR not in self.data: raise ValueError('No ppt/presentation.xml')
        if any(k.endswith('vbaProject.bin') for k in self.data): raise ValueError('Macro-enabled file unsupported')
        self.ct=xml(self.data['[Content_Types].xml'])
        self.pres=xml(self.data[PR])
        self.rs=self.relations(PR)
        size=self.pres.find(q('p:sldSz'))
        self.dims=tuple(int(size.get(k))/EMU for k in ('cx','cy'))
        self.original=self.ordered(PR,self.pres,'sldId')
        self.layouts=[]
        self.masters=self.ordered(PR,self.pres,'sldMasterId')
        for m,master in enumerate(self.masters):
            mr=xml(self.data[master])
            theme=self.related(master,'theme')
            palette={}
            if theme:
                tr=xml(self.data[theme])
                palette={X.QName(a).localname:a[0].get('lastClr',a[0].get('val')) for a in tr.findall('.//a:clrScheme/*',NS) if len(a)}
                for tok,typ in [('mj','majorFont'),('mn','minorFont')]:
                    for font in tr.findall('.//a:'+typ+'/*',NS):
                        key=font.get('script',X.QName(font).localname)
                        if key in ('latin','ea','Hans','Hant','Jpan','Hang') and font.get('typeface'):
                            palette[tok+'_'+key]=font.get('typeface')
            for i,l in enumerate(self.ordered(master,mr,'sldLayoutId')):
                lr=xml(self.data[l])
                slots=[]; fixed=[]
                for parent in [mr,lr]:
                    for s in shapes(parent):
                        a=ph(s)
                        if a is None:
                            if box(s): fixed.append(dict(box=box(s),name=s.find('./*/p:cNvPr',NS).get('name'),text=text(s)[:80]))
                            continue
                        if parent is mr: continue
                        typ=a.get('type','obj')
                        role=group(typ)
                        mb=next((v for v in shapes(mr) if ph(v) is not None and ph(v).get('type','obj')==('title' if role=='title' else 'body' if role=='body' else typ)),None)
                        b=box(s) or (box(mb) if mb is not None else None)
                        style=get_style(mr.find('p:txStyles/p:'+('other' if role=='footer' else role)+'Style',NS))
                        style.update(get_style(mb)); style.update(get_style(s))
                        slots.append(dict(idx=int(a.get('idx',0)),type=typ,ph=a,role=role,box=b,style=style))
                self.layouts.append(dict(master=m,layout=i,part=l,master_part=master,theme=theme,palette=palette,
                    name=lr.find('p:cSld',NS).get('name',''),type=lr.get('type','cust'),slots=slots,fixed=fixed))
        if not self.layouts: raise ValueError('no real template layouts')
    def relations(self,part):
        r=self.data.get(relpath(part))
        return xml(r) if r else rels()
    def mapping(self,part):
        return {r.get('Id'):target(part,r.get('Target')) for r in self.relations(part) if r.get('TargetMode')!='External'}
    def related(self,part,kind):
        return next((target(part,r.get('Target')) for r in self.relations(part) if r.get('Type').endswith('/'+kind) and r.get('TargetMode')!='External'),None)
    def ordered(self,part,root,kind):
        mp=self.mapping(part)
        return [mp[e.get(q('r:id'))] for e in root.findall('./p:'+kind+'Lst/p:'+kind,NS)]
    def mime(self,path):
        for e in self.ct:
            if e.get('PartName')=='/'+path: return e.get('ContentType')
        return next((e.get('ContentType') for e in self.ct if e.get('Extension')==path.rsplit('.',1)[-1]),None)
    def put(self,path,data,mime=None):
        self.data[path]=data
        if mime and self.mime(path)!=mime:
            for e in list(self.ct):
                if e.get('PartName')=='/'+path:self.ct.remove(e)
            node('c:Override',self.ct,PartName='/'+path,ContentType=mime)
    def notes(self,slide):
        part=self.related(slide,'notesSlide')
        return '\n'.join(text(s) for s in shapes(xml(self.data[part])) if (ph(s) or {}).get('type')=='body') if part else ''
    def inventory(self):
        slides=[]
        for i,part in enumerate(self.original,1):
            objs=[]
            for s in shapes(xml(self.data[part])):
                objs.append(dict(id=ident(s),name=s.find('./*/p:cNvPr',NS).get('name'),kind=X.QName(s).localname,
                                 ph=ph(s),box=box(s),text=text(s),refs=[self.mapping(part).get(v) for el in s.iter() for k,v in el.attrib.items() if k.startswith('{'+R+'}')]))
            slides.append(dict(slide=i,part=part,layout=self.related(part,'slideLayout'),objects=objs,notes=self.notes(part)))
        return dict(size_pt=self.dims,masters=self.masters,layouts=self.layouts,slides=slides)
    def reset(self):
        self.put(PR,self.data[PR],MIME+'presentation.main+xml')
        for e in list(self.rs):
            if e.get('Type').rsplit('/',1)[1] in ('slide','thumbnail'): self.rs.remove(e)
        sl=self.pres.find(q('p:sldIdLst'))
        if sl is None:
            sl=node('p:sldIdLst')
            self.pres.insert(self.pres.index(self.pres.find(q('p:sldSz'))),sl)
        sl.clear()
        for e in self.pres.xpath('./p:custShowLst|.//*[local-name()="sectionLst"]',namespaces=NS):
            e.getparent().remove(e)
        self.sl=sl
        rt=self.relations('')
        for e in list(rt):
            if e.get('Type').endswith('/thumbnail'):rt.remove(e)
        self.data[relpath('')]=pack(rt)
        self.nm=self.related(PR,'notesMaster')
        if not self.nm:
            self.nm='ppt/notesMasters/sdMaster.xml'
            nr,tree=canvas('p:notesMaster')
            for i,(t,b) in enumerate([('sldImg',[50,42,440,248]),('body',[50,310,440,360])],2):
                s=base_shape(tree,i,t,dict(type=t,idx=i-2))
                xfrm(node('p:spPr',s),b)
            node('p:clrMap',nr,bg1='lt1',tx1='dk1',bg2='lt2',tx2='dk2',**{k:k for k in ('accent1','accent2','accent3','accent4','accent5','accent6','hlink','folHlink')})
            self.put(self.nm,pack(nr),MIME+'notesMaster+xml')
            rs=rels()
            if self.layouts[0]['theme']:link(rs,self.nm,self.layouts[0]['theme'],'theme')
            self.put(relpath(self.nm),pack(rs))
            lst=self.pres.find(q('p:notesMasterIdLst'))
            if lst is None:
                lst=node('p:notesMasterIdLst')
                self.pres.insert(1,lst)
            node('p:notesMasterId',lst,**{'r:id':link(self.rs,PR,self.nm,'notesMaster')})
    def add(self,n,slide,rs,layout,notes):
        part=f'ppt/slides/slide{n}.xml'
        link(rs,part,layout,'slideLayout')
        np=f'ppt/notesSlides/notesSlide{n}.xml'
        link(rs,part,np,'notesSlide')
        nr,st=canvas('p:notes')
        master=xml(self.data[self.nm])
        for j,t in enumerate(('sldImg','body'),2):
            attrs=next((ph(v) for v in shapes(master) if (ph(v) or {}).get('type')==t),dict(type=t,idx=j-2))
            s=base_shape(st,j,t,attrs)
            node('p:spPr',s)
            if t=='body':
                body=node('p:txBody',s)
                node('a:bodyPr',body);node('a:lstStyle',body)
                for line in notes.splitlines():
                    p=node('a:p',body)
                    r=node('a:r',p);node('a:t',r).text=line
        rn=rels()
        link(rn,np,self.nm,'notesMaster');link(rn,np,part,'slide')
        for path,root,m in [(np,nr,'notesSlide'),(part,slide,'slide')]:
            self.put(path,pack(root),MIME+m+'+xml')
        self.put(relpath(part),pack(rs));self.put(relpath(np),pack(rn))
        node('p:sldId',self.sl,id=255+n,**{'r:id':link(self.rs,PR,part,'slide')})
    def save(self,path):
        self.put(PR,pack(self.pres));self.put(relpath(PR),pack(self.rs))
        todo=[''];keep=set();self.broken=[]
        while todo:
            cur=todo.pop()
            if cur in keep:continue
            keep.add(cur)
            if relpath(cur) in self.data:
                keep.add(relpath(cur))
                for to in self.mapping(cur).values():
                    if to in self.data:todo.append(to)
                    elif to not in ('',cur):self.broken.append((cur,to))
        for e in list(self.ct):
            if e.get('PartName') and e.get('PartName')[1:] not in keep:self.ct.remove(e)
        self.data['[Content_Types].xml']=pack(self.ct)
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as z:
            for k in sorted((keep|{'[Content_Types].xml'})-{''}):
                z.writestr(zipfile.ZipInfo(k),self.data[k],compress_type=zipfile.ZIP_DEFLATED)
