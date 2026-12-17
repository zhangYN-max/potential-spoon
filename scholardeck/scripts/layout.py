"""Placement in points. Separate layout selection from content fitting."""
import math, re, unicodedata, functools, subprocess, shutil, os
from pathlib import Path
from PIL import ImageFont
from copy import deepcopy

def intersection(a,b):
    x,y,w,h=a;u,v,d,e=b
    return max(0,min(x+w,u+d)-max(x,u))*max(0,min(y+h,v+e)-max(y,v))

def slots(layout,role):
    return [s for s in layout['slots'] if s['role']==role and s['box'] and min(s['box'][2:])>0]

def pick(layouts,page,cfg,prev):
    pics=page.get('figures',[])
    media=len(pics)+int(bool(page.get('table')))+int(bool(page.get('chart')))
    needs=int(bool(page.get('body') or page.get('claim') and page['claim']!=page['title']))+media
    if page.get('action')=='transfer':needs=page.get('_needed',needs)
    cover=page.get('kind')=='cover'
    def rank(l):
        body=slots(l,'body')
        title=slots(l,'title')
        exact=int(bool(title))+min(needs,len(body))
        if media and not any(s['type'] in ('pic','obj','tbl','chart') for s in body): exact*=.7
        capacity=sum(s['box'][2]*s['box'][3] for s in body)
        length=len(''.join(page.get('body',[])))+len(page.get('claim',''))
        ratio=1
        if media:
            ratio=max([min(r/1.5,1.5/r) for r in (s['box'][2]/s['box'][3] for s in body)]+[0])
        factors=[exact/(1+max(needs,len(body))),min(1,capacity/(1+length*cfg['body']**2+media*46000)),
                 ratio, int((l['type']=='title' or any(s['type']=='ctrTitle' for s in title))==cover),
                 int(prev==l['part'] or prev is None)]
        if not cover and any(s['type']=='subTitle' for s in body): factors[3]=0
        return round(sum(a*b for a,b in zip(cfg['weights'],factors)),2)
    opts=[l for l in layouts if l['master']==page.get('master',l['master']) and
          ('layout' not in page or page['layout'] in (l['layout'],l['name']))]
    if not opts:raise ValueError('Requested master/layout absent: '+str((page.get('master'),page.get('layout'))))
    scores=sorted([(rank(l),l) for l in opts],key=lambda x:-x[0])
    return deepcopy(scores[0][1]),[dict(layout=l['layout'],master=l['master'],score=s) for s,l in scores[:3]]

def place(layout,page,dims,cfg,flag):
    w,h=dims
    x,y,bw,bh=[a*b for a,b in zip(cfg['safe_area'],[w,h,w,h])]
    gap=cfg['gutter']
    titles=slots(layout,'title')
    bs=slots(layout,'body')
    def custom(b):
        return dict(box=b,ph=None,type='custom',idx=None,style={})
    title=titles[0] if titles else custom([x,y,bw,h*.135])
    if not titles:flag('NO_TITLE_SLOT','Editable title inside safe area')
    top=max(y,title['box'][1]+title['box'][3]+gap)
    fallback=[x,top,bw,y+bh-top]
    if fallback[3]<=0: fallback=[x,y+h*.18,bw,bh-h*.18]
    items=[]
    if page.get('body') or page.get('claim') and page['claim']!=page['title']:items.append('body')
    items+=['figure'+str(i) for i in range(len(page.get('figures',[])))]
    items+=[k for k in ('table','chart') if page.get(k)]
    result={'title':title}
    override=page.get('slots',{})
    for role,idx in override.items():
        cand=next((s for s in layout['slots'] if s['idx']==idx and s['box']),None)
        if not cand or (role not in items and role!='title'):raise ValueError('Invalid slots mapping '+role)
        result[role]=cand
        if cand in bs:bs.remove(cand)
    remaining=[k for k in items if k not in result]
    if len(remaining)>len(bs):
        zone=max(bs,key=lambda s:s['box'][2]*s['box'][3]) if bs else custom(fallback)
        x,y,bw,bh=zone['box']
        if not bs:flag('NO_CONTENT_SLOT','Safe-area fallback')
        else:flag('SPLIT_SLOT','Partitioned slot '+str(zone['idx']))
        if 'body' in remaining:
            n=len(page.get('claim',''))+len(''.join(page.get('body',[])))
            if len(remaining)==2 and n>70 and bw>1.5*bh:
                tw=(bw-gap)*.4
                b=[x,y,tw,bh];x+=tw+gap;bw-=tw+gap
            else:
                th=min(bh*.43,max(42,bh*.22, (len(page.get('body',[]))+int(bool(page.get('claim'))))*cfg['body']*1.4))
                b=[x,y,bw,th];y+=th+gap;bh-=th+gap
            result['body']=dict(zone,box=b)
            remaining.remove('body')
            zone=custom([x,y,bw,bh])
        n=len(remaining);cols=2 if n>1 else 1
        rows=math.ceil(n/cols) if n else 1
        ew,eh=(bw-gap*(cols-1))/cols,(bh-gap*(rows-1))/rows
        for i,k in enumerate(remaining):
            b=[x+i%cols*(ew+gap),y+i//cols*(eh+gap),ew,eh]
            result[k]=dict(zone,box=b) if i==0 else custom(b)
    else:
        for k in remaining:
            priority={'body':['body','obj','subTitle'],'table':['tbl','obj'],'chart':['chart','obj']}.get(k,['pic','obj'])
            s=min(bs,key=lambda z:(priority.index(z['type']) if z['type'] in priority else 5,-z['box'][2]*z['box'][3]))
            bs.remove(s)
            result[k]=s
    for k,b in page.get('boxes',{}).items():
        if k not in result:raise ValueError('Unknown box role '+k)
        result[k]=dict(result[k],box=list(b))
    for k,s in result.items():
        if min(s['box'][2:])<=0:raise ValueError('Invalid box '+k)
    for role in ('sldNum','ftr'):
        f=next((s for s in slots(layout,'footer') if s['type']==role),None)
        if f:result[role]=f
    return result

@functools.lru_cache(maxsize=128)
def fontfile(name):
    if not name:return None
    if os.name!='nt' and shutil.which('fc-match'):
        try:
            p=subprocess.run(['fc-match','-f','%{file}',name],capture_output=True,timeout=3)
            if p.returncode==0:return p.stdout.decode('utf8').strip()
        except Exception:pass
    if os.name=='nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts') as reg:
            for i in range(winreg.QueryInfoKey(reg)[1]):
                k,f,_=winreg.EnumValue(reg,i)
                if k.lower().split(' (')[0].split(' & ')[0]==name.lower():
                    return str(Path(os.environ['WINDIR'])/'Fonts'/f)
    return None

@functools.lru_cache(maxsize=256)
def face(name):
    path=fontfile(name)
    if path:
        try:return ImageFont.truetype(path,100)
        except OSError: pass

def font_pair(cfg,layout,slot,title=False):
    pal=layout['palette']; key='mj' if title else 'mn'
    style=slot.get('style',{})
    def get(override,k,fallback):
        v=cfg.get(override) or style.get(k)
        return v if v and not v.startswith('+') else pal.get(key+'_'+fallback,'')
    return get('font','latin','latin'),get('east_asian_font','ea','Hans')

def measure(lines,sz,b,fonts,space):
    latin,cjk=map(face,fonts)
    wide=max(1,b[2]-10)
    count=0
    for line in lines:
        count+=1; used=0
        for token in re.findall(r'[A-Za-z0-9.+%/−-]+|.',line):
            east=unicodedata.east_asian_width(token[0]) in ('W','F')
            f=cjk if east else latin
            unit=(f.getlength(token)/100 if f and not (east and f.getlength(token)<70) else len(token)*(1 if east else .555))
            width=sz*unit*1.055
            if used+width>wide and used>0:
                count+=1; used=0
            if width>wide:
                extra=math.floor(width/wide)
                count+=extra; width-=extra*wide
            used+=width
    return round(count*sz*1.27+max(0,len(lines)-1)*space+4,2),count

def fit(lines,b,start,minimum,fonts,gap):
    size=max(start,minimum)
    for space in dict.fromkeys([gap,min(gap,3),0]):
        height,count=measure(lines,size,b,fonts,space)
        if height<=b[3]:return size,space,count,height
    while size>minimum:
        size=max(minimum,size-1)
        height,count=measure(lines,size,b,fonts,0)
        if height<=b[3]:break
    return size,0,count,height
