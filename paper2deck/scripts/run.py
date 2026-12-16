"""Paper2Deck entry point. All authored content lives in a case-specific plan."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import shutil
import sys
import time
from pathlib import Path

import evidence
import sources


def read(path):
    return Path(path).read_text(encoding='utf-8-sig')


def load(path):
    return json.loads(read(path))


def dump(path,data):
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    tmp.replace(path)


def sha(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest() if hasattr(hashlib,'file_digest') else hashlib.sha256(f.read()).hexdigest()


def env():
    packages={}
    for pkg in ['python-pptx','Pillow','lxml','XlsxWriter','PyMuPDF','pdfplumber','pypdfium2','jsonschema']:
        try:
            packages[pkg]=importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            packages[pkg]=None
    return dict(skill='1.0.0',python=platform.python_version(),platform=platform.system(),packages=packages,
                tools={x:shutil.which(x) for x in 'libreoffice soffice pdftotext pdftoppm pdffonts tesseract fc-match'.split()})


def contract_keys(contract):
    if isinstance(contract,dict):
        if isinstance(contract.get('properties'),dict):
            return set(contract['properties'])
        for key in ['required_fields','fields','required','keys']:
            if isinstance(contract.get(key), (list,dict)):
                return contract_keys(contract[key])
        return set(contract)
    if isinstance(contract,list):
        return {k if isinstance(k,str) else (k.get('name') or k.get('key') or k.get('field')) for k in contract
                if isinstance(k,str) or isinstance(k,dict)}-{None}
    return set()


def status_contract(case,result,extra,findings):
    contract=case.get('output_contract',{})
    keys=contract_keys(contract)
    for k,v in extra.items():
        if k not in ('case_id','status','uncertainty'):
            result[k]=v
    for k in sorted(keys):
        if k not in result or result[k] is None or result[k]=='':
            result[k]=None
            findings.append('output_contract: fill '+k)
    if contract and not keys:
        findings.append('Read free-text output_contract and confirm all fields manually')
    if isinstance(contract,dict) and contract.get('type')=='object' and 'properties' in contract:
        if contract.get('additionalProperties') is False:
            for k in set(result)-keys-{'case_id'}:
                del result[k]
        try:
            from jsonschema import Draft202012Validator
            if '$ref' in json.dumps(contract):
                findings.append('Review referenced schema offline')
            else:
                for err in Draft202012Validator(contract).iter_errors(result):
                    findings.append('schema '+str(list(err.path))+': '+err.message[:220])
        except Exception as exc:
            findings.append('schema not fully validated: '+str(exc)[:120])


def inspect_case(casepath):
    case=load(casepath)
    print(json.dumps(dict(case_id=case.get('case_id'),keys=list(case),contract=case.get('output_contract'),
                          files=[str(x.relative_to(casepath.parent)) for x in casepath.parent.rglob('*') if x.is_file()][:150],
                          environment=env()),ensure_ascii=False,indent=2))


def process(args):
    start=time.monotonic()
    root=args.plan.resolve().parent
    plan=load(args.plan)
    case=load(args.case) if args.case else {}
    if case and case.get('case_id')!=plan.get('case_id'):
        raise ValueError('case_id differs from input')
    out=args.out.resolve()
    work=args.work.resolve()
    if out==work or out in work.parents:
        raise ValueError('keep work outside out')
    work.mkdir(parents=True,exist_ok=True)
    out.mkdir(parents=True,exist_ok=True)
    target=out/'presentation.pptx'
    signature=sha(args.plan)
    if args.action=='build' and any((out/n).exists() for n in ['presentation.pptx','presentation.pdf','previews','result.json']):
        raise ValueError('Use a fresh out for each build. Use check to inspect a saved run.')
    if args.action=='check' and (not target.is_file() or sha(out/'storyboard.json')!=signature):
        raise ValueError('check requires the original plan (unchanged) and saved presentation.pptx')
    if args.action=='audit' and (out/'result.json').exists():
        raise ValueError('audit into a separate scratch directory')
    documents={}
    versions=env()
    for sid,path in plan['sources'].items():
        file=(root/path).resolve()
        cache=work/('parsed-'+sha(file)+file.suffix.lower()+'.json') if file.is_file() else None
        if cache and cache.is_file():
            d=load(cache)
        else:
            d=sources.extract(file,work)
            if cache and d.get('status')=='ok':
                dump(cache,d)
        documents[sid]=d
    qa,mapping,rows=evidence.evaluate(plan,documents,root)
    materials={k:dict(path=str(path),sha256=documents[k].get('sha256'),status=documents[k].get('status'),
                      page_count=len(documents[k]['pages'])) for k,path in plan['sources'].items()}
    for key in ['starter','template']:
        if plan.get(key):
            f=root/plan[key]
            if not f.is_file():
                qa['missing'].append(str(f))
                qa['errors'].append('Missing '+key)
            else:
                versions[key]=dict(path=plan[key],sha256=sha(f))
    crops={}
    for s in plan['slides']:
        pictures=[]
        if s.get('image'):
            pictures.append((s['id'],s['image']['path'],s['image'].get('evidence')))
        for key,edit in s.get('edits',{}).items():
            if isinstance(edit,dict) and edit.get('image'):
                eid=edit.get('evidence')
                if eid not in s.get('evidence',[]):
                    qa['errors'].append(s['id']+': missing edited image evidence')
                pictures.append((s['id']+'/'+key,edit['image'],eid))
        for tag,path,eid in pictures:
            img=root/path
            meta=img.with_suffix('.png.json')
            if img.is_file():
                crops[tag]={'path':path,'sha256':sha(img),'evidence':eid}
                if meta.is_file():
                    m=load(meta)
                    ev=mapping['evidence'].get(eid,{})
                    if (m['source_sha256'],m['page'],m['image_sha256'])!=(ev.get('sha256'),ev.get('page'),sha(img)):
                        qa['errors'].append(s['id']+': crop source, page or checksum mismatch')
                    crops[tag]['crop']=m
                else:
                    qa['warnings'].append(s['id']+': check untracked image against original')
            elif str(img) not in qa['missing']:
                qa['missing'].append(str(img))
                qa['errors'].append(tag+': supply the replacement image')
    versions.update(inputs=materials,assets=crops,plan_sha256=signature,case_sha256=sha(args.case) if args.case else None)
    dump(out/'validation.json',qa)
    dump(out/'evidence_map.json',mapping)
    evidence.save_csv(out/'evidence_map.csv',rows)
    if args.action=='audit':
        print(json.dumps(qa,ensure_ascii=False))
        return int(bool(qa['errors']))
    if args.action=='build':
        shutil.copyfile(args.plan,out/'storyboard.json')
    else:
        old=load(out/'environment.json')
        if any(old.get(k)!=versions.get(k) for k in ['inputs','template','starter','assets','case_sha256']):
            raise ValueError('Inputs changed since build. Rebuild from verified materials.')
    dump(out/'environment.json',versions)
    (out/'speaker_notes.md').write_text('\n\n'.join(
        f"## {i}. {s['title']} ({s.get('seconds',0)} s)\n\n{s.get('notes','')}\n\n{s.get('transition','')}\n\n"
        +', '.join(s.get('evidence',[])) for i,s in enumerate(plan['slides'],1)),encoding='utf8')
    dump(out/'revision_log.json',plan.get('changes',[]))
    report=dict(source_audit=qa,changes=plan.get('changes',[]),case_id=plan['case_id'],
                unverified=qa['unverified'][:],missing=qa['missing'][:],errors=qa['errors'][:],
                warnings=qa['warnings'][:],rendered=False)
    def record(stage):
        report['stage']=stage
        report['command_seconds']=round(time.monotonic()-start,3)
        result=dict(case_id=plan['case_id'],status='partial',sources=materials,
                    main_result=plan.get('summary',''),slides=mapping['pages'],
                    evidence_map='evidence_map.json',speaker_notes='speaker_notes.md',
                    change_log=report['changes'],uncertainty=list(plan.get('uncertainty',[]))
                    +[x for s in plan['slides'] for x in s.get('uncertainty',[])],
                    presentation=target.name if target.is_file() else None,
                    pdf='presentation.pdf' if (out/'presentation.pdf').is_file() else None,
                    render_report='render_report.json' if (out/'render_report.json').is_file() else None,
                    run_report='run_report.json',versions='environment.json')
        result['uncertainty']+=report['missing']+report['unverified']+report['errors']
        issues=[]
        if report['errors'] and not target.is_file():
            result['status']='missing_input' if report['missing'] else 'failed'
        elif stage=='reviewed' and not result['uncertainty'] and report['rendered'] and report.get('signed'):
            result['status']='complete'
        status_contract(case,result,plan.get('result_fields',{}),issues)
        if issues:
            if 'uncertainty' in result:
                result['uncertainty']+=issues
            if result.get('status')=='complete':
                result['status']='partial'
        report.update(contract_issues=issues,status=result.get('status','see contract'))
        dump(out/'run_report.json',report)
        dump(out/'result.json',result)
        dump(out/'manifest.json',{f.relative_to(out).as_posix():sha(f) for f in sorted(out.rglob('*'))
                                  if f.is_file() and f.name!='manifest.json'})
    record('mapped')
    if not qa['errors']:
        try:
            if args.action=='build':
                import deck
                details=deck.build(plan,root,out)
                dump(out/'layout.json',details)
            else:
                details=load(out/'layout.json')
            report['warnings']+=details.get('warnings',[])
            record('built')
            import review
            checked=review.review(plan,out,render=not args.no_render)
            if plan.get('starter'):
                diff=review.compare_starter(root/plan['starter'],target,plan)
                checked['starter_comparison']=diff
                for level in ('warnings','errors'):
                    checked[level]+=diff[level]
            dump(out/'render_report.json',checked)
            report['errors']+=checked.get('errors',[])
            report['warnings']+=checked.get('warnings',[])
            report['rendered']=checked['rendered']
            for page in checked['slides']:
                sid=page.get('id')
                if sid in crops and page.get('image_sha256')!=crops[sid]['sha256']:
                    report['errors'].append(sid+': embedded image differs from plan')
                for key,digest in page.get('edited_images',{}).items():
                    if digest!=crops.get(sid+'/'+key,{}).get('sha256'):
                        report['errors'].append(sid+'/'+key+': embedded replacement differs')
            if not checked['rendered'] or checked['previews']!=len(plan['slides']):
                report['unverified'].append('No complete rendered preview. Export and check.')
            report['signed']=False
            if args.signoff:
                sign=load(args.signoff)
                if sign.get('pptx_sha256')!=sha(target) or sign.get('pdf_sha256')!=sha(out/'presentation.pdf'):
                    raise ValueError('Review does not match deck or export')
                if not all(sign.get('pages',{}).get(s['id']) for s in plan['slides']):
                    raise ValueError('Record actual visual + science findings per page')
                if report['warnings'] and not sign.get('warning_review'):
                    raise ValueError('Document review of warnings in warning_review')
                report['review']=sign
                if sign.get('issues'):
                    report['unverified']+=sign['issues']
                else:
                    report['signed']=True
                for issue in sign.get('resolved',{}):
                    if (sign['resolved'][issue] and issue in report['unverified'] and
                            issue in qa['unverified'] and checked['rendered']):
                        report['unverified'].remove(issue)
            if not report['signed']:
                report['unverified'].append('Pending per-page scientific and visual review')
            record('reviewed')
        except Exception as exc:
            report['errors'].append(type(exc).__name__+': '+str(exc))
            record('interrupted')
    print(json.dumps({k:report[k] for k in ('stage','status','errors','unverified','missing','warnings','contract_issues','command_seconds')},ensure_ascii=False))
    return int(bool(report['errors'] or report['contract_issues']))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('probe')
    a.add_argument('--case',type=Path,default=Path('/input/case.json'))
    for action in ['audit','build','check']:
        a=sub.add_parser(action)
        a.add_argument('plan',type=Path)
        a.add_argument('--case',type=Path)
        a.add_argument('--out',type=Path,required=True)
        a.add_argument('--work',type=Path,default=Path('/app/work'))
        a.add_argument('--no-render',action='store_true',help='inspect existing PDF or skip Office')
        if action=='check':
            a.add_argument('--signoff',type=Path)
        else:
            a.set_defaults(signoff=None)
    args=p.parse_args()
    if args.action=='probe':
        inspect_case(args.case)
        return 0
    return process(args)


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError) as exc:
        raise SystemExit(f'Check input paths and plan fields: {type(exc).__name__}: {exc}')
