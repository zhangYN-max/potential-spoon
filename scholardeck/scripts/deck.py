"""Create editable slides in the original package and keep a measurement ledger."""
from office import *
from layout import pick, place, fit, font_pair, fontfile
from transfer import move
from exhibits import create_table, create_chart
from render import table_cells
from PIL import Image, ImageOps
from io import BytesIO
import sources, json, mimetypes, uuid, subprocess, shutil

DEFAULT=json.loads((Path(__file__).parents[1]/'config/defaults.json').read_text('utf8'))

def asset(item,plan,root,work):
    origin=item.get('path')
    e=next((e for e in plan['evidence'] if e['id']==item.get('ref')), {})
    origin=origin or plan['sources'].get(e.get('source'))
    if not origin:raise FileNotFoundError('Missing figure source')
    path=root/origin
    raw=path.read_bytes()
    meta=dict(file=origin,sha256=sha(raw),ref=item.get('ref'),box=item.get('crop'))
    suffix=path.suffix.lower()
    if suffix=='.pdf':
        if not item.get('crop'):raise ValueError('Specify crop for PDF figures')
        pg=item.get('page',e.get('page'))
        img=work/('fig-'+sha((origin+str(item)).encode())[:14]+'.png')
        sources.crop_pdf(path,pg,item['crop'],img)
        raw=img.read_bytes();meta['page']=pg
    elif suffix=='.pptx':
        pkg=Package(path)
        sl=pkg.original[int(item['slide'])-1]
        obj=next(s for s in shapes(xml(pkg.data[sl])) if ident(s)==str(item['id']))
        raw=pkg.data[pkg.mapping(sl)[obj.find('.//a:blip',NS).get(q('r:embed'))]]
        meta.update(slide=item['slide'],shape=item['id'])
    elif suffix=='.svg':
        if re.search(rb'<!DOCTYPE|<!ENTITY|(?:xlink:)?href\s*=\s*["\x27](?!#|data:image/)|url\(\s*[^#]',raw,re.I):
            raise ValueError('Non-local SVG resource')
        import cairosvg
        raw=cairosvg.svg2png(bytestring=raw,output_width=1800)
        meta['conversion']='SVG rendered to PNG, original hash retained'
    with Image.open(BytesIO(raw)) as im:
        img=ImageOps.exif_transpose(im)
        if suffix!='.pdf' and item.get('crop'):
            x,y,u,v=item['crop']
            if not (0<=x<u<=1 and 0<=y<v<=1):raise ValueError('Invalid normalized crop')
            img=img.crop((round(x*img.width),round(y*img.height),round(u*img.width),round(v*img.height)))
        stream=BytesIO()
        img.convert('RGBA' if 'A' in img.getbands() or 'transparency' in img.info else 'RGB').save(stream,'PNG')
        meta['pixels']=img.size
        return stream.getvalue(),img.size,meta

def compose(pkg,layout,page,n,plan,cfg,root,work,flag,log,tweaks):
    slide,tree=canvas()
    rs=rels();spec=[]
    part=f'ppt/slides/slide{n}.xml'
    areas=place(layout,page,pkg.dims,cfg,flag)
    def record(k,slot,kind,b,content,font='',size=0,**data):
        spec.append(dict(name=k,id=str(1+len(shapes(slide))),kind=kind,box=b,ph=slot.get('ph'),text=content,font=font,size=size,**data))
    def addtext(k,lines,slot,kind,emphasis=False,align=None):
        if not lines:return
        lines=[str(l) for v in lines for l in str(v).splitlines() if l.strip()]
        if not lines:return
        b=slot['box'];title=kind=='title'
        key='cover' if title and page['kind']=='cover' else kind
        theme=slot.get('style',{}).get('size')
        preferred=page.get('sizes',{}).get(k,cfg[key])
        if theme and k not in page.get('sizes',{}) and kind in ('title','body'):
            preferred=min(preferred+4,theme) if theme>=cfg['min_'+kind] else preferred
        minimum=cfg['min_'+kind]
        fonts=font_pair(cfg,layout,slot,title)
        offset=tweaks.get((n,k),0)
        sz,gap,count,h=fit(lines,b,preferred-offset,minimum,fonts,8 if kind=='body' else 0)
        if sz<preferred or (kind=='body' and gap<8) or offset:
            log.append(dict(page=n,op='fit',shape=k,requested=preferred,actual=sz,space=gap,repair=offset))
        if h>b[3]+.1:flag('TEXT_OVERFLOW',f'Need {h:g}pt, have {b[3]:g}pt','FAIL',k)
        if title and count>1 and page['kind']!='cover':flag('LONG_TITLE','Check actual line count','WARNING',k)
        shape=base_shape(tree,2+len(spec),k,slot.get('ph'))
        sp=node('p:spPr',shape)
        origin=next((s for s in layout['slots'] if s['ph']==slot.get('ph')),None)
        if not origin or b!=origin['box']:xfrm(sp,b)
        body=node('p:txBody',shape)
        bp=node('a:bodyPr',body,wrap='square',anchor='ctr' if title or kind in ('footer','caption') or slot.get('type')=='subTitle' else 't',
                lIns=25400,rIns=25400,tIns=12700,bIns=12700)
        node('a:noAutofit',bp);node('a:lstStyle',body)
        for i,line in enumerate(lines):
            para=node('a:p',body)
            ppr=node('a:pPr',para,marL=0,indent=0,lvl=0)
            if align:ppr.set('algn',align)
            elif not title and slot.get('type')!='subTitle':ppr.set('algn','l')
            node('a:spcPct',node('a:lnSpc',ppr),val=102000)
            for tag,val in [('spcBef',gap if i else 0),('spcAft',0)]:
                node('a:spcPts',node('a:'+tag,ppr),val=round(100*val))
            node('a:buNone',ppr)
            r=node('a:fld',para,id='{'+str(uuid.uuid5(uuid.NAMESPACE_URL,part)).upper()+'}',type='slidenum') if k=='sldNum' else node('a:r',para)
            rp=node('a:rPr',r,sz=int(sz*100),lang='zh-CN' if re.search(r'[\u3400-\u9fff]',line) else 'en-US')
            if emphasis and i==0:rp.set('b','1')
            if not origin:node('a:schemeClr',node('a:solidFill',rp),val='tx1')
            if cfg['font']:node('a:latin',rp,typeface=cfg['font'])
            if cfg['east_asian_font']:node('a:ea',rp,typeface=cfg['east_asian_font'])
            node('a:t',r).text=line
        chinese=bool(re.search(r'[\u3400-\u9fff]',''.join(lines)))
        record(k,slot,kind,b,'\n'.join(lines),fonts[int(chinese)],sz,fonts=fonts,estimated_height=h,lines=count,
               inherited_geometry=bool(origin and b==origin['box']))
    addtext('title',[page['title']],areas['title'],'title')
    if 'body' in areas:
        claim=page.get('claim','')
        lines=([claim] if claim and claim!=page['title'] and claim not in page.get('body',[]) else [])+page.get('body',[])
        addtext('body',lines,areas['body'],'body',bool(claim and lines and lines[0]==claim))
    for key,slot in areas.items():
        if not (key.startswith('figure') or key in ('table','chart')):continue
        data=page['figures'][int(key[6:])] if key.startswith('figure') else page[key]
        b=slot['box'][:]
        cap=data.get('caption','')
        if not cap:flag('NO_CAPTION',key,'WARNING',key)
        if cap:
            ch=cfg['caption']*(1.6 if len(cap)*cfg['caption']<b[2]*.96 else 2.9)+5
            b[3]-=ch+4
            if b[3]<25:raise ValueError('No space for '+key)
        sid=2+len(spec)
        if key.startswith('figure'):
            try:
                raw,(iw,ih),meta=asset(data,plan,root,work)
                f=min(b[2]/iw,b[3]/ih)
                pic=[b[0]+(b[2]-iw*f)/2,b[1]+(b[3]-ih*f)/2,iw*f,ih*f]
                path='ppt/media/sd_'+sha(raw)[:20]+'.png'
                pkg.put(path,raw,'image/png')
                rid=link(rs,part,path,'image')
                s=base_shape(tree,sid,key,slot.get('ph'),'pic')
                s.find('./*/p:cNvPr',NS).set('descr',data.get('alt',cap))
                node('a:picLocks',s.find('./*/p:cNvPicPr',NS),noChangeAspect=1)
                bf=node('p:blipFill',s)
                node('a:blip',bf,**{'r:embed':rid})
                node('a:fillRect',node('a:stretch',bf))
                sp=node('p:spPr',s);xfrm(sp,pic)
                node('a:avLst',node('a:prstGeom',sp,prst='rect'))
                record(key,slot,'picture',pic,'',source=meta,dpi=round(72/f,1),image_sha256=sha(raw))
                if 72/f<110:flag('LOW_RESOLUTION','Check axis and legend','WARNING',key)
                if not data.get('verified_visual'):flag('FIGURE_REVIEW','Verify crop, caption, axis, scale and source panel','UNVERIFIED',key)
            except Exception as exc:flag('FIGURE_FAILED',str(exc),'FAIL',key)
        else:
            style=dict(font=cfg['font'],east_asian_font=cfg['east_asian_font'],size=cfg['table'],min_size=cfg['min_table'],ph=slot.get('ph'))
            if key=='table':
                frame,problems=create_table(data,b,sid,key,style)
                visible=text(frame)
            else:
                rid=link(rs,part,f'ppt/charts/chart{n}.xml','chart')
                frame,parts,types,problems=create_chart(data,b,sid,key,style,rid,n)
                for path,buf in parts.items():pkg.put(path,buf,types.get(path))
                visible='\n'.join(map(str,data['categories']))
            tree.append(frame)
            record(key,slot,key,b,visible,'',cfg['table'],cells=table_cells(frame,b) if key=='table' else [])
            for p in problems:flag(p['code'],p['detail'],p['level'],key)
        if cap:
            addtext(key+'-caption',[cap],dict(box=[b[0],b[1]+b[3]+4,b[2],ch]),'caption',align='ctr')
    if cfg['page_numbers'] and page.get('number',page['kind']!='cover'):
        if 'sldNum' in areas:addtext('sldNum',[str(n)],areas['sldNum'],'footer',align='r')
        else:flag('NO_NUMBER_SLOT','No dedicated page number slot')
    if page.get('footer',cfg.get('footer_text')):
        if 'ftr' in areas:addtext('ftr',[page.get('footer',cfg.get('footer_text'))],areas['ftr'],'footer',align='ctr')
        else:flag('NO_FOOTER_SLOT','No dedicated footer slot')
    return slide,rs,spec,''

def build(plan,root,work,out,evidence,tweaks=None):
    pkg=Package(root/plan['template'])
    source=Package(root/plan['starter']) if plan.get('starter') else None
    pkg.page_map={s.get('original'):n for n,s in enumerate(plan['slides'],1) if s.get('original')}
    pkg.reset(); cfg=dict(DEFAULT,**plan.get('style',{}))
    spec=dict(width=pkg.dims[0],height=pkg.dims[1],slides=[],issues=[],changes=[],style=cfg)
    prev=None
    for n,page in enumerate(plan['slides'],1):
        def flag(code,detail,level='WARNING',shape=None):
            spec['issues'].append(dict(page=n,level=level,code=code,detail=detail,shape=shape))
        action=page.get('action','compose')
        if action in ('edit','transfer'):
            if not source:raise ValueError('edit/transfer requires starter')
            src=source.original[page['original']-1]
            if action=='edit':
                if source.data[PR]!=pkg.data[PR] or (root/plan['template']).resolve()!=(root/plan['starter']).resolve():raise ValueError('edit uses starter as template')
                lay=next(l for l in pkg.layouts if l['part']==source.related(src,'slideLayout'))
                candidates=[]
            else:
                need=sum(1 for v in shapes(xml(source.data[src])) if ph(v) is not None and group(ph(v).get('type','obj'))=='body')
                lay,candidates=pick(pkg.layouts,dict(page,_needed=need),cfg,prev)
            slide,rs,objs,old=move(source,pkg,page,n,lay,flag,spec['changes'])
            if not any(page['title'].strip() in o['text'] for o in objs):flag('SOURCE_TITLE','Use actual edited title','FAIL')
        elif action=='compose':
            lay,candidates=pick(pkg.layouts,page,cfg,prev)
            slide,rs,objs,old=compose(pkg,lay,page,n,plan,cfg,root,work,flag,spec['changes'],tweaks or {})
            if source:
                if not page.get('from_slides') and not page.get('new_reason'):flag('MIGRATION_GAP','Explain mapping to original','FAIL')
                for i in page.get('from_slides',[]):
                    if i<1 or i>len(source.original):raise ValueError('Source slide out of range')
                spec['changes'].append(dict(page=n,op='compose',source_pages=page.get('from_slides',[]),reason=page.get('new_reason',page.get('reason',''))))
        else:raise ValueError('Unknown action '+action)
        prev=lay['part']
        locators=[f"[{e['id']}] {e.get('source')} p.{e.get('page')} {e.get('locator') or '(unresolved)'}" for e in evidence['pages'][n-1]['evidence']]
        note='\n'.join(v for v in [old if not page.get('replace_notes') else '',page.get('notes',''),page.get('transition',''),page.get('uncertainty',''),*locators] if v)
        if page.get('preserve_notes'):note=old
        pkg.add(n,slide,rs,lay['part'],note)
        spec['slides'].append(dict(page=n,layout=lay['part'],master=lay['master_part'],theme=lay['theme'],candidates=candidates,
                                   action=action,shapes=objs,notes=note,seconds=page.get('seconds'),title=page['title']))
    pkg.save(out/'presentation.pptx')
    for cur,to in pkg.broken:flag('BROKEN_REL',cur+' -> '+to,'FAIL')
    return spec
