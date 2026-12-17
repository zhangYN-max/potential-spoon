"""Read delivered files against input facts. Never rerun draw() as the oracle."""
from collections import Counter
import base64, math, re, shutil, subprocess
from common import need,inside,read,write,sha,asset_key,require_truth,svg_png,kind
from draw import parse,tag,scope,frame,XL
import contract
import handoff
from pixels import measure

def vector_equal(layer,raw):
    original=parse(raw,flatten=True)
    src,dst=list(original.iter()),list(layer.iter())
    need(len(src)==len(dst),'changed vector contents')
    for x,y in zip(src,dst):
        if x.get('id'):
            need(y.get('id','').endswith(x.get('id')),'replaced vector ID')
            scope(original,y.get('id')[:-len(x.get('id'))])
            break
    for x,y in zip(src,dst):
        if x is original:
            want={k:v for k,v in x.items() if k not in ('x','y','width','height')}
            need(all(y.get(k)==v for k,v in want.items()),'changed vector root')
        else:
            need(x.tag==y.tag and x.attrib==y.attrib and x.text==y.text and x.tail==y.tail,
                 'changed vector structure, state or paint')

def xml_checks(data,fig,style,assets,opts,review):
    keep=opts.get('keep_style',[])
    root=parse(data,flatten=True)
    scope(root)
    parents={c:n for n in root.iter() for c in n}
    nodes={}
    counts=Counter()
    for n in root.iter():
        key=n.get('data-v5-id')
        if key is None:
            continue
        need(key not in nodes,'duplicate instance '+key)
        nodes[key]=n
        b=n
        while b is not None:
            need(b.get('display')!='none' and b.get('visibility')!='hidden' and
                 b.get('opacity') not in ('0','0.0') and tag(b) not in ('defs','symbol','mask','clipPath'),
                 'hidden target '+key)
            b=parents.get(b)
        if n.get('data-v5-key'):
            counts[n.get('data-v5-key')]+=1
    need(counts==Counter(fig['counts']),f"{fig['id']}: found {counts}, expected {fig['counts']}")
    occupied=set()
    for n in nodes.values():
        if n.get('data-v5-key'):
            while n is not None:
                if n.get('id'):
                    occupied.add('#'+n.get('id'))
                n=parents.get(n)
    for n in root.iter():
        if tag(n)=='use':
            need((n.get(XL) or n.get('href')) not in occupied,'untracked reference to an active instance')
    if not (fig.get('source') or opts.get('base') or opts.get('retain')):
        loose=[]
        def visit(n):
            if n.get('data-v5-id') or tag(n) in ('defs','title','desc','metadata'):
                return
            if tag(n) not in ('g','svg'):
                loose.append(n)
            for c in n:
                visit(c)
        visit(root)
        need(all(tag(n)=='rect' for n in loose) and
             len(loose)==len(opts.get('clear',[]))+int('background' in style),'untracked visible layer')
    for obj in fig['objects']:
        n=nodes[obj['id']]
        k=asset_key(obj)
        need(n.get('data-v5-key')==k,'state mismatch '+obj['id'])
        if obj.get('preserve'):
            continue
        expected=assets[k]['sha256']
        need(n.get('data-v5-sha')==expected,'asset mismatch '+k)
        layer=next((el for el in n.iter() if el is not n and tag(el) in ('image','svg')),None)
        need(layer is not None,'missing visual contents '+k)
        if tag(layer)=='image':
            uri=layer.get(XL) or layer.get('href','')
            need(sha(base64.b64decode(uri.split(',',1)[1]))==expected,'changed bitmap '+k)
        else:
            need(len(layer)>0,'empty vector '+k)
            vector_equal(layer,base64.b64decode(assets[k]['inline']))
    def content(el):
        return (el.text or '')+''.join((content(c) if tag(c)=='tspan' else '')+(c.tail or '') for c in el)
    for label in fig.get('labels',[]):
        lid=label['id']
        n=nodes[lid]
        need(tag(n)=='text' and content(n)==label['text'],'text mismatch '+lid)
        size=style.get('sizes',{}).get(label['role'])
        if lid in keep or label.get('keep_style'):
            continue
        def check(e,script=False):
            script=script or e.get('baseline-shift','0') not in ('0','0%','baseline') or e.get('dy','0') not in ('0','0px')
            for attr,token in [('font-family','font'),('fill','text')]:
                if token in style:
                    need(e.get(attr)==style[token],f'{lid}: {attr} drift')
            if size is not None and not script:
                h=float(e.get('font-size','0').removesuffix('px'))*abs(frame(e,parents)[1])
                need(math.isclose(h,float(size),abs_tol=.01),f'{lid}: effective font size {h}')
            for c in e:
                if tag(c)=='tspan':
                    check(c,script)
        check(n)
    for edge in fig.get('edges',[]):
        n=nodes[edge['id']]
        if n.get('data-from') is None or n.get('data-to') is None:
            review.append('visually trace edge '+edge['id'])
        else:
            need((n.get('data-from'),n.get('data-to'))==(edge['from'],edge['to']),'edge reversal '+edge['id'])
        if edge.get('points') and tag(n)=='polyline':
            xy=[float(i) for i in re.split(r'[ ,]+',n.get('points',''))]
            need(xy==[i for pt in edge['points'] for i in pt] and n.get('marker-end'),'arrow path/tip '+edge['id'])
    for term in fig.get('forbid',[]):
        need(all(term not in content(el) for el in root.iter() if tag(el)=='text'),'residual text '+term)

def vision(path,fig,png,report):
    fid=fig['id']
    state={'visual':'skipped','ocr':'skipped','visual_reason':'no current independent observation'}
    if not fig.get('ocr'):
        state['ocr_reason']='no OCR language requested'
    report['observations'][fid]=state
    if not png or not png.is_file():
        state.update(visual='unavailable',ocr='unavailable',visual_reason='no rendered image',ocr_reason='no rendered image')
        return
    if fig.get('ocr'):
        if not shutil.which('tesseract'):
            state.update(ocr='unavailable',ocr_reason='no tesseract')
        else:
            try:
                proc=subprocess.run(['tesseract',str(png),'stdout','-l',fig['ocr']],capture_output=True,timeout=25,check=True)
                output=proc.stdout.decode('utf-8')
                state.update(ocr='checked',transcript=output)
                for row in fig.get('labels',[]):
                    if row['text'] not in output:
                        report['review'].append(f"{fid}: OCR inconclusive {row['id']}")
            except Exception as exc:
                state.update(ocr='unavailable',ocr_reason=str(exc))
    obs=read(path).get(fid) if path.is_file() else None
    digest=sha(png.read_bytes())
    state['sha256']=digest
    if not obs or obs.get('sha256')!=digest or not obs.get('observer'):
        report['review'].append(fid+': visual check pending on current proof (text, counts, states, arrow tips)')
        return
    for field,expected in [('labels',{l['id']:l['text'] for l in fig.get('labels',[])}),
        ('objects',{o['id']:asset_key(o) for o in fig['objects']}),
        ('edges',{e['id']:[e['from'],e['to']] for e in fig.get('edges',[])})]:
        need(obs.get(field)==expected,f'{fid} visual {field} differ')
    need(obs.get('extra')==[],fid+' unaccounted visual objects or labels')
    state.pop('visual_reason')
    state.update(visual='recorded',observer=obs['observer'])

def run(a,facts,spec,out,audit):
    audit.mkdir(parents=True,exist_ok=True)
    review,errors,refs,rows=[],[],[],[]
    report=dict(review=review,errors=errors,observations={},previews={})
    dest=facts['delivery']
    def proof(p,name):
        if p.suffix.lower()!='.svg':
            return p
        target=audit/(name+'.png')
        try:
            report['previews'][name]=svg_png(p.read_bytes(),target)
            return target
        except Exception as exc:
            review.append(name+' unavailable: '+str(exc))
    try:
        review.extend(contract.check(out,a.case,facts))
        required={dest['mapping'],dest.get('style') or dest['mapping'],'result.json',*dest.get('extras',{})}
        required.update(f[x] for f in facts['figures'] for x in ('svg','png') if f.get(x))
        actual={p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()}
        need(actual==required,'file set differs '+str(actual^required))
        need(read(out/'result.json')==dest['result'],'result differs from input checklist')
        delivered=read(inside(out,dest['mapping']))
        book=handoff.unpack(delivered)
        expected,styles=handoff.views(book,dest)
        need(delivered==expected,'projection or custom mapping fields differ')
        from provenance import check_links
        check_links(delivered,a.root,out)
        style=book['style']
        from common import distinct_states
        distinct_states(book)
        from pixels import DEFAULTS
        need(book['checks']=={**DEFAULTS,**(style.get('thresholds') or {})},'comparison thresholds changed')
        need(book['case_id']==facts['case_id'] and book['format']=='series/5','wrong configuration')
        if dest.get('style') and dest['style']!=dest['mapping']:
            need(read(inside(out,dest['style']))==styles,'style files disagree')
        prior=handoff.unpack(read(a.previous)) if a.previous else {}
        for k in ('style','protocol'):
            need(book[k]==prior.get(k,spec.get(k)),k+' lock violation')
        need(set(book['panels'])=={f['id'] for f in facts['figures']},'mapping panel set')
        for k,v in prior.get('assets',{}).items():
            need(book['assets'].get(k)==v,'lost prior asset '+k)
        from series import from_path
        for k,v in spec.get('assets',{}).items():
            item=book['assets'][k]
            raw=from_path(a,v['file']).read_bytes()
            need(item['source_sha256']==sha(raw),'asset source changed '+k)
            if 'symbol' not in v:
                need(item['sha256']==sha(raw),'asset no longer matches source '+k)
            else:
                from series import fragment
                need(item['sha256']==sha(fragment(raw,v['symbol'],v['viewBox'])),'changed symbol '+k)
        for k,v in book['assets'].items():
            data=base64.b64decode(v['inline'],validate=True)
            need(asset_key(v)==k and kind(data)==v['mime'] and sha(data)==v['sha256'],'cannot restore '+k)
            if len(refs)<24:
                ref=audit/('asset-'+sha(data)[:16]+('.svg' if v['mime']=='image/svg+xml' else '.png'))
                write(ref,data)
                refs.append(proof(ref,ref.stem))
        report['contract']='checked' if not review else 'partial'
    except Exception as exc:
        report['contract']='error'
        errors.append('delivery: '+str(exc))
        write(audit/'report.json',report)
        return report
    for i,path in enumerate(facts.get('references',[])):
        refs.insert(i,proof(inside(a.root,path),'ref-'+str(i)))
    used=set()
    for i,f in enumerate(facts['figures']):
        fid=f['id']
        try:
            require_truth(f)
            opts=spec.get('panels',{}).get(fid,{})
            panel=book['panels'][fid]
            need(panel.get('elements')==handoff.describe(a,f,opts),'source / output binding differs')
            for src in ('direct','base'):
                if opts.get(src):
                    from series import from_path
                    digest=sha(from_path(a,opts[src]).read_bytes())
                    need(panel.get(src+'_sha256')==digest,'changed '+src+' file')
                    if src=='direct':
                        need(sha(inside(out,f['png']).read_bytes())==digest,'direct PNG changed')
                    used.add(digest)
            need(panel['counts']==f['counts'],'wrong mapped counts')
            actual=panel['instances']
            need(len(actual)==len(f['objects']),'instance count')
            for obj,row in zip(f['objects'],actual):
                k=asset_key(obj)
                val=book['assets'].get(k,{})
                need((obj['id'],k,obj['box'])==(row['id'],row['key'],row['box']),'mapping mismatch')
                if not obj.get('preserve'):
                    need(val['sha256']==row['sha256'],'missing asset')
                    if not opts.get('retain'):
                        used.add(val['source_sha256'])
                if obj.get('asset'):
                    need(not obj.get('preserve') and sha(inside(a.root,obj['asset']).read_bytes())==
                         val['source_sha256'],'wrong original '+k)
            for ext in ('svg','png'):
                if f.get(ext):
                    artifact=inside(out,f[ext])
                    if panel['files'][ext]!={'name':f[ext],'sha256':sha(artifact.read_bytes())}:
                        errors.append(f'{fid}/{ext}: differs from mapped file')
            png=inside(out,f['png']) if f.get('png') else None
            if f.get('svg'):
                svg=inside(out,f['svg'])
                xml_checks(svg.read_bytes(),f,style,book['assets'],opts,review)
                pv=proof(svg,'render-'+str(i))
                if pv and png:
                    try:
                        from PIL import Image
                        with Image.open(pv) as u,Image.open(png) as v:
                            if u.size!=v.size or u.convert('RGBA').tobytes()!=v.convert('RGBA').tobytes():
                                errors.append(fid+': SVG and PNG differ under current renderer')
                    except ImportError:
                        review.append(fid+': preview comparison unavailable (Pillow)')
                png=png or pv
            if png:
                try:
                    from PIL import Image
                    with Image.open(png) as im:
                        need(list(im.size)==f['size'] and im.format=='PNG','wrong PNG dimensions or format')
                except ImportError:
                    review.append(fid+': PNG format check unavailable')
            original=proof(inside(a.root,f['source']),'original-'+str(i)) if f.get('source') else None
            rows.append(({**f,'_original':original},png))
            vision(a.work/'observations.json',f,png,report)
            for field in ['base','direct']:
                if field in opts:
                    from series import from_path
                    used.add(sha(from_path(a,opts[field]).read_bytes()))
        except Exception as exc:
            errors.append(fid+': '+str(exc))
    events=spec.get('generation',[])
    if not events:
        review.append('image generation skipped: no evidence supplied')
    for e in events:
        if e['status'] in ('used','reference'):
            from series import from_path
            d=sha(from_path(a,e['file']).read_bytes())
            if e['status']=='used' and d not in used:
                errors.append('model result claimed but not linked: '+e['file'])
        else:
            review.append('image model '+e['status']+' '+e['decision'])
    if facts.get('require_generated') and not any(e.get('status')=='used' for e in events):
        errors.append('no adopted model output for required generation')
    pixels=measure(rows,style,audit,[p for p in refs if p])
    report['pixels']=pixels
    errors.extend(pixels['errors'])
    review.extend(pixels['review'])
    report['status']='error' if errors else 'review' if review else 'checked'
    write(audit/'report.json',report)
    return report
