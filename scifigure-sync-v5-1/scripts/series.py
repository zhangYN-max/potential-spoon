"""Probe raw evidence, publish one complete delivery, then check it independently."""
import argparse, base64, os, shutil, tempfile, time
from pathlib import Path
from xml.etree import ElementTree as ET
from common import need,inside,read,write,kind,sha,svg_png,asset_key,require_truth
from contract import check,bind
import handoff
from common import verify_sources,distinct_states

def scan(a):
    from draw import parse
    import importlib.util
    info={'case_id':a.case['case_id'],'output_contract':a.case.get('output_contract'),
          'resources':[str(p) for p in [a.resources,a.root/'environment/resources.yaml',
          a.root.parent/'environment/resources.yaml'] if p and p.is_file()],
          'libraries':{lib:bool(importlib.util.find_spec(lib)) for lib in
                       ['PIL','resvg_py','cairosvg','jsonschema']},'files':{}}
    for p in sorted(a.root.rglob('*')):
        if not p.is_file() or not a.root in p.resolve().parents:
            continue
        name=p.relative_to(a.root).as_posix()
        row=info['files'][name]={'bytes':p.stat().st_size,'type':p.suffix.lower()}
        try:
            if row['type']=='.svg':
                from provenance import locators
                raw=p.read_bytes()
                svg=parse(raw,auto=True)
                selectors=locators(raw)
                row['elements']=[dict(tag=n.tag.split('}')[-1],attrs={k:str(v)[:180] for k,v in n.attrib.items()},
                         locator=selectors[n.get('id')],text=''.join(n.itertext()) if n.tag.endswith('text') else None) for n in svg.iter()]
                out=a.audit/f'source-{len(info["files"])}.png'
                row['renderer']=svg_png(p.read_bytes(),out)
                row['preview']=out.name
            elif row['type'] in ('.png','.jpg','.jpeg','.tif','.webp'):
                from PIL import Image
                with Image.open(p) as im:
                    row.update(size=im.size,mode=im.mode)
        except Exception as exc:
            row['unavailable']=str(exc)
        print(name,row['bytes'],row.get('preview',row.get('size','')),row.get('unavailable',''))
    if a.previous:
        pack,live,_=library(a,{})
        info['locked']={'style':pack['style'],'protocol':pack['protocol'],'keys':sorted(live)}
        print('Locked keys',sorted(live))
    write(a.audit/'inventory.json',info)
    print('resources',info['resources'],'| prior',bool(a.previous),'| full inventory in',a.audit)

def fragment(raw,ident,view):
    from draw import parse
    doc=parse(raw,flatten=True,auto=True)
    node=next((n for n in doc.iter() if n.get('id')==ident),None)
    need(node is not None and node is not doc and len(view)==4 and min(view[2:])>0,
         'specify a valid symbol and parent-space viewBox')
    out=ET.Element('{http://www.w3.org/2000/svg}svg',viewBox=' '.join(map(str,view)))
    out.extend(n for n in doc if n.tag.endswith('}defs'))
    out.append(node)
    return ET.tostring(out,encoding='utf-8')

def from_path(a,ref):
    return inside(a.work,ref[5:]) if ref.startswith('work:') else inside(a.root,ref)

def library(a,spec):
    old=handoff.unpack(read(a.previous)) if a.previous else {}
    if a.previous:
        need(old.get('format')=='series/5','translate foreign config explicitly, do not infer missing style')
        sibling=old.get('style_sibling')
        if sibling:
            paired=inside(a.previous.parent,sibling)
            if paired.is_file():
                need(handoff.digest(read(paired))==old['style_sha256'],'previous style does not match mapping')
    pack={'format':'series/5','case_id':a.case['case_id'],'assets':dict(old.get('assets',{}))}
    if old:
        pack['prior_panels']=dict(old.get('prior_panels',{}))
        for fid,record in old['panels'].items():
            pack['prior_panels'][fid]={k:record[k] for k in ('counts','instances','size') if k in record}
    for field in ('style','protocol'):
        v=spec.get(field,old.get(field))
        need(isinstance(v,dict) and v and (not old or v==old[field]),f"missing or changed {field}")
        pack[field]=v
    need(pack['protocol'].get('prompt'),'record reusable prompt and limits')
    from pixels import DEFAULTS
    pack['checks']={**DEFAULTS,**(pack['style'].get('thresholds') or {})}
    need(pack['checks']==old.get('checks',pack['checks']),'changed comparison thresholds')
    records=spec.get('generation',[])
    for event in records:
        need(event.get('tool') and event.get('decision') and event.get('status') in
             ('used','reference','rejected','unavailable','failed'),'incomplete generation history')
        if event['status'] in ('used','reference'):
            event['sha256']=sha(from_path(a,event['file']).read_bytes())
    pack['history']=old.get('history',[])+[{k:r[k] for k in ('tool','status','decision','sha256') if k in r}
                                         for r in records]
    for k,v in spec.get('assets',{}).items():
        need(k.count('@')==1 and k not in old.get('assets',{}),'duplicate or unqualified key '+k)
        raw=from_path(a,v['file']).read_bytes()
        meta={'source':v['file'].removeprefix('work:'),'source_sha256':sha(raw)}
        if 'symbol' in v:
            from provenance import locate
            meta['locator']=locate(raw,v['symbol'])
            raw=fragment(raw,v['symbol'],v['viewBox'])
            meta.update(symbol=v['symbol'],viewBox=v['viewBox'])
        if v['file'].startswith('work:') and v.get('generated',True):
            need(any(x.get('sha256')==meta['source_sha256'] and x['status']=='used' for x in records),
                 'generated asset needs actual file record '+k)
        cls,state=k.split('@')
        pack['assets'][k]={'class':cls,'state':state,'mime':kind(raw),'sha256':sha(raw),**meta,
                           'inline':base64.b64encode(raw).decode()}
    live={}
    for k,v in pack['assets'].items():
        data=base64.b64decode(v['inline'],validate=True)
        need(asset_key(v)==k and sha(data)==v['sha256'] and kind(data)==v['mime'],'invalid asset '+k)
        live[k]={**v,'data':data}
    if old.get('lock_sha256'):
        need(handoff.fingerprint(old)==old['lock_sha256'],'changed reusable configuration')
    distinct_states(pack)
    pack['lock_sha256']=handoff.fingerprint(pack)
    return pack,live,old.get('panels',{})

def backing(data,size):
    w,h=size
    uri='data:'+kind(data)+';base64,'+base64.b64encode(data).decode()
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<image width="{w}" height="{h}" xlink:href="{uri}"/></svg>').encode()

def deliver(a,root,facts,spec):
    from draw import draw
    book,assets,history=library(a,spec)
    book['panels']={}
    placed=set()
    dest=facts['delivery']
    occupied={'result.json'}
    def path(name):
        p=inside(root,name)
        key=p.relative_to(root).as_posix().casefold()
        need(key not in occupied,'duplicate output '+name)
        occupied.add(key)
        p.parent.mkdir(parents=True,exist_ok=True)
        return p
    for f in facts['figures']:
        require_truth(f)
        fid=f['id']
        need(fid not in book['panels'],'duplicate figure '+fid)
        ops=dict(spec.get('panels',{}).get(fid,{}))
        record={'counts':f['counts'],'instances':[],'files':{}}
        record.update(size=f['size'],elements=handoff.describe(a,f,ops))
        need(sum(bool(ops.get(k)) for k in ('base','direct','retain'))<=1,'conflicting panel operations')
        for kind_ in ('base','direct'):
            if ops.get(kind_):
                digest=sha(from_path(a,ops[kind_]).read_bytes())
                record[kind_+'_sha256']=digest
                placed.add(digest)
        for o in f['objects']:
            k=asset_key(o)
            if o.get('asset'):
                need(k in assets and not o.get('preserve') and
                     assets[k]['source_sha256']==sha(inside(a.root,o['asset']).read_bytes()),
                     'required original not bound '+k)
            record['instances'].append(dict(id=o['id'],key=k,box=o['box'],
                sha256=None if o.get('preserve') else assets[k]['sha256']))
            if not o.get('preserve') and not ops.get('retain'):
                placed.add(assets[k]['source_sha256'])
        paths={ext:path(f[ext]) for ext in ('svg','png') if f.get(ext)}
        need(paths and all(p.suffix.lower()=='.'+ext for ext,p in paths.items()),'check svg/png paths')
        if ops.get('retain'):
            prior=history[fid]
            need(record['instances']==prior['instances'] and record['counts']==prior['counts'],'retained panel changed')
            for ext,p in paths.items():
                original=prior['files'][ext]
                src=inside(a.previous.parent,original['name'])
                need(sha(src.read_bytes())==original['sha256'],'previous file changed')
                shutil.copyfile(src,p)
        elif ops.get('direct'):
            need(set(paths)=={'png'} and all(o.get('preserve') for o in f['objects']),
                 'direct requires PNG-only and reviewed objects')
            data=from_path(a,ops['direct']).read_bytes()
            need(kind(data)=='image/png','direct requires PNG')
            write(paths['png'],data)
        else:
            src=ops.get('base') or f.get('source')
            base=from_path(a,src).read_bytes() if src else None
            drawing=f
            if base and kind(base)!='image/svg+xml':
                if any(o.get('preserve') for o in f['objects']):
                    need('svg' not in paths,'isolate raster components before promising editable SVG')
                    drawing={**f,'objects':[o for o in f['objects'] if not o.get('preserve')]}
                base=backing(base,f['size'])
                ops.setdefault('add',[o['id'] for o in f['objects'] if not o.get('preserve')])
            svg=draw(drawing,ops,book['style'],assets,base)
            if 'svg' in paths:
                write(paths['svg'],svg)
            if 'png' in paths:
                svg_png(svg,paths['png'])
            if 'svg' not in paths:
                write(a.audit/(sha(fid.encode())+'.svg'),svg)
        record['files']={ext:{'name':f[ext],'sha256':sha(p.read_bytes())} for ext,p in paths.items()}
        book['panels'][fid]=record
    need(book['panels'],'empty delivery')
    adopted={e['sha256'] for e in spec.get('generation',[]) if e['status']=='used'}
    need(not facts.get('require_generated') or adopted,'no adopted model output for required generation')
    need(adopted<=placed,'model result claimed but not linked to any drawn object or panel')
    from provenance import check_links
    book['result_sha256']=handoff.digest(dest['result'])
    mapping,styles=handoff.views(book,dest)
    if dest.get('style') and dest['style']!=dest['mapping']:
        book['style_sha256']=handoff.digest(styles)
        if Path(dest['style']).parent==Path(dest['mapping']).parent:
            book['style_sibling']=Path(dest['style']).name
    check_links(mapping,a.root,root)
    write(path(dest['mapping']),mapping)
    if dest.get('style') and dest['style']!=dest['mapping']:
        write(path(dest['style']),styles)
    for name,source in dest.get('extras',{}).items():
        write(path(name),from_path(a,source).read_bytes())
    write(root/'result.json',dest['result'])
    for note in check(root,a.case,facts):
        print('Review:',note)

def publish(a,facts,spec,log):
    need(log.get('builds',0)<3,'initial edition plus two repair editions already published')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.audit if a.out.is_dir() else a.out.parent,prefix='series-') as t:
        folder=Path(t)
        deliver(a,folder,facts,spec)
        if (a.out/'result.json').exists():
            import audit
            report=audit.run(a,facts,spec,folder,a.audit/'candidate')
            old=read(a.audit/'report.json') if (a.audit/'report.json').is_file() else None
            if report['errors'] and (not old or len(report['errors'])>=len(old['errors'])):
                need(False,'candidate not promoted, see _audit/candidate/report.json')
        before={x.relative_to(a.out) for x in a.out.rglob('*') if x.is_file()}
        after={x.relative_to(folder) for x in folder.rglob('*') if x.is_file()}
        need(not before-after,'unrelated files in output, use empty destination')
        if not a.out.exists():
            folder.rename(a.out)
        else:
            # Work with fixed mount points. Roll back on any promotion error.
            backup=a.audit/'prior'
            for rel in before:
                write(inside(backup,rel.as_posix()),inside(a.out,rel.as_posix()).read_bytes())
            try:
                for rel in sorted(after,key=lambda x:x.as_posix()=='result.json'):
                    write(inside(a.out,rel.as_posix()),(folder/rel).read_bytes())
            except Exception:
                for rel in before:
                    write(a.out/rel,(backup/rel).read_bytes())
                raise
    log['builds']=log.get('builds',0)+1
    write(a.audit/'budget.json',log)
    print('Published',log['builds'],'| verify before claiming success')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=('scan','build','audit','seal'))
    parser.add_argument('--mapping',help='final mapping name relative to output')
    parser.add_argument('--style',help='final style name relative to output')
    for k,v in [('input','/input'),('out','/app/output'),('work','/app/work')]:
        parser.add_argument('--'+k,type=Path,default=Path(v))
    parser.add_argument('--previous',type=Path,help="previous portable mapping JSON")
    parser.add_argument('--resources',type=Path)
    parser.add_argument('--requests',type=int,help="requests consumed including current step")
    a=parser.parse_args()
    a.root,a.work,a.out=map(Path.resolve,(a.input,a.work,a.out))
    paths=[a.root,a.work,a.out]
    need(len(set(paths))==3 and all(x not in y.parents for x in paths for y in paths),'separate input, work and output')
    a.case=read(a.root/'case.json')
    a.audit=a.work/'_audit'
    a.audit.mkdir(parents=True,exist_ok=True)
    budget=a.audit/'budget.json'
    log=read(budget) if budget.exists() else {'start':time.time(),'builds':0}
    if a.requests is not None:
        need(log.get('requests',0)<=a.requests<=64,'check request counter')
        log['requests']=a.requests
    write(budget,log)
    left=900-int(time.time()-log['start'])
    print('Seconds left (since first CLI invocation)',left,'| requests used',log.get('requests','unknown'))
    if a.command=='scan':
        return scan(a)
    if a.command=='seal':
        receipt=a.audit/'delivery-check.json'
        try:
            result=handoff.seal(a)
        except Exception as exc:
            write(receipt,{'status':'error','reason':str(exc)})
            raise
        write(receipt,result)
        print('Final directory',result['status'],'| assets',result['restored_assets'],'|',receipt)
        for note in result['review']:
            print('Review:',note)
        return 0
    fp=a.work/'fact_sheet.json'
    facts=read(fp)
    spec=read(a.work/'reuse_spec.json')
    facts['delivery']['result']=bind(facts['delivery']['result'],a.case)
    need(facts['case_id']==a.case['case_id'] and facts['figures'],'check case and panel set')
    verify_sources(a.root,facts)
    if log.get('builds'):
        need(log.get('truth')==sha(fp.read_bytes()),'fact sheet changed. Recheck against original and start a separate work directory.')
    if a.command=='build':
        if log['builds']:
            need(left>75 and log.get('requests',0)<60,'keep complete prior edition, reserve time for final audit')
        log['truth']=sha(fp.read_bytes())
        return publish(a,facts,spec,log)
    import audit
    report=audit.run(a,facts,spec,a.out,a.audit)
    print('Errors',len(report['errors']),'Review',len(report['review']),'|',a.audit/'report.json')
    for x in (report['errors']+report['review'])[:12]:
        print(x)
    return 1 if report['errors'] else 0

if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        raise SystemExit(f'{type(exc).__name__}: {exc}')
