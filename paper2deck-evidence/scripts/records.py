"""Derive the user-facing contract and independent page records from run artifacts."""
import json
import hashlib
from datetime import datetime, timezone

def _id(x):
    return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def load(f):
    return json.loads(f.read_text(encoding='utf-8-sig'))

def history(out,plan,report,layout,checked,version):
    by_id={r['id']:r for r in layout.get('slides',[])}
    compared={r['id']:r for r in checked.get('starter_comparison',{}).get('pages',[])}
    changes=[]
    for i,s in enumerate(plan['slides'],1):
        k=s['id']
        orig=s.get('original')
        row=by_id.get(k,{})
        changes.append(dict(page=i,id=k,original=orig,adapted_from=s.get('adapted_from',[]),
                            operation=('recompose' if s.get('adapted_from') else 'create') if not orig else
                            'migrate' if s.get('relayout') else 'patch' if s.get('edits') else 'retain',
                            notes='unchanged' if s.get('preserve_notes') else
                            'append' if orig and not s.get('replace_notes') else 'write',
                            reason=s.get('reason',plan.get('changes',[])),requested_edits=list(s.get('edits',{})),
                            executed=row.get('edits',[]),actual_layout=row.get('layout'),
                            comparison=compared.get(k),slide_spec_sha256=_id(s)))
    return {'case_id':plan['case_id'],'mode':plan.get('mode'),'stage':report['stage'],
            'text_lineage':checked.get('text_lineage',[]),
            'template':version.get('template'),'starter':version.get('starter'),
            'plan_sha256':version['plan_sha256'],'pptx_sha256':checked.get('pptx_sha256'),
            'pdf_sha256':checked.get('pdf_sha256'),'dropped':layout.get('dropped',[]),
            'pages':changes,'revisions':plan.get('changes',[])}

def _types(contract):
    if isinstance(contract,dict):
        c=contract.get('properties',contract.get('fields',contract.get('required_fields',contract)))
    else:
        c=contract
    if isinstance(c,list):
        return {v.get('name') or v.get('field') or v.get('key'):v.get('type') for v in c if isinstance(v,dict)}
    if isinstance(c,dict):
        return {k:(v.get('type') if isinstance(v,dict) else v) for k,v in c.items()}
    return {}

def populate(out,case,plan,result,report,analysis,mapping,checked,layout,version,save):
    contract=case.get('output_contract',{})
    kinds=_types(contract)
    inspected={p['id']:p for p in checked.get('slides',[])}
    ev=mapping['evidence']
    content=[]
    timeline=analysis['timeline']
    for page in mapping['pages']:
        i=page['page']-1
        s=plan['slides'][i]
        row=inspected.get(s['id'],{})
        content.append({**page,'original':s.get('original'),'adapted_from':s.get('adapted_from',[]),
                        'seconds':s.get('seconds'),'timing':timeline[i],
                        'sources':[{'id':e,**{k:ev[e].get(k) for k in ('source','page','locator','match','condition')}} for e in page['evidence']],
                        'native_objects':{k:row.get(k) for k in ('text_shapes','charts','tables','images','notes_characters')},
                        'layout':row.get('layout'),'master':row.get('master'),'preview':row.get('preview')})
    qa=report['source_audit']
    checks={'budget':analysis['checks'],'coverage':'coverage.json','source_audit':'validation.json',
            'mode':plan.get('mode'),'workorder':analysis.get('workorder'),
            'expected_pages':len(plan['slides']),'read_back':len(inspected),
            'planned_seconds':analysis['planned_seconds'],'claims_mapped_pages':qa['mapped_pages'],
            'evidence_count':qa['evidence_count'],'matched_quotes':qa['quote_matches'],
            'source_cells':qa.get('verified_cells',0),
            'unique_calculations':len({_id({k:v for k,v in d['spec'].items() if k!='field'})
                                       for p in mapping['pages'] for d in p.get('derivations',[])
                                       if d['status']=='verified'}),
            'anchored_values':qa['verified_marks'],'verified_derivations':qa['verified_derivations'],
            'template':version.get('template'),'starter':version.get('starter'),
            'native_details':result['render_report'],'rendered':report['rendered'],
            'preview_count':checked.get('previews',0),'export_engine':checked.get('renderer'),
            'signed':report.get('signed',False),'errors':report['errors'],
            'warnings':report['warnings'],'unverified':report['unverified']}
    history_data=history(out,plan,report,layout,checked,version)
    save(out/'slide_diff.json',history_data)
    save(out/'timing.json',dict(planned_seconds=analysis['planned_seconds'],pages=timeline))
    save(out/'compliance_checks.json',checks)
    save(out/'content_map.json',content)
    exceptions=list(dict.fromkeys(result['uncertainty']))
    result.update(content_map=content,compliance_checks=checks,exceptions=exceptions,
                  editable_source=result['presentation'],export_artifact=result['pdf'],
                  time_plan=timeline,slide_diff='slide_diff.json',mode=plan.get('mode'),
                  slide_plan='storyboard.json',claim_source_map='evidence_map.json')
    for k,filename in [('editable_source','presentation.pptx'),('export_artifact','presentation.pdf')]:
        if kinds.get(k) in ('object','dict') and result[k]:
            result[k]=dict(path=filename,sha256=checked.get(filename.split('.')[-1]+'_sha256'),
                           bytes=(out/filename).stat().st_size)
    for k in ('content_map','compliance_checks','exceptions'):
        if kinds.get(k) in ('string','str'):
            result[k]=k+'.json' if k!='exceptions' else '\n'.join(exceptions) or 'None recorded'
    if kinds.get('content_map') in ('object','dict'):
        result['content_map']=dict(pages=content,sources='evidence_map.json')
    if kinds.get('compliance_checks') in ('array','list'):
        result['compliance_checks']=[dict(check=k,observed=v) for k,v in checks.items()]
    if kinds.get('exceptions') in ('object','dict'):
        result['exceptions']=dict(missing=report['missing'],errors=report['errors'],unverified=report['unverified'],
                                  uncertainty=result['uncertainty'][:])

def event(out,report,version):
    row=dict(utc=datetime.now(timezone.utc).isoformat(),plan=version['plan_sha256'],
             stage=report['stage'],elapsed=report['command_seconds'],status=report['status'],
             errors=report['errors'],unverified=report['unverified'],contract_issues=report['contract_issues'])
    with (out/'run_log.jsonl').open('a',encoding='utf8') as f:
        f.write(json.dumps(row,ensure_ascii=False)+'\n')

def readback(target,plan,out,checked):
    """Use actual notes and retained text, including any inherited speaker notes."""
    from pptx import Presentation
    import review
    doc=Presentation(target)
    notes=[]
    for i,(spec,slide) in enumerate(zip(plan['slides'],doc.slides),1):
        frame=slide.notes_slide.notes_text_frame if slide.has_notes_slide else None
        notes.append(f"## {i}. {spec['title']} ({spec.get('seconds',0)} s)\n\n"+(frame.text if frame else ''))
        if spec.get('preserve_notes') and spec.get('notes'):
            notes.append('### Supplementary cue outside source notes\n\n'+spec['notes'])
    (out/'speaker_notes.md').write_text('\n\n'.join(notes)+'\n',encoding='utf8')
    if plan.get('starter'):
        def visible(slide):
            parts=[]
            for sh in review._shapes(slide.shapes):
                if sh.has_text_frame:
                    parts.extend(sh.text.splitlines())
                elif sh.has_table:
                    parts.extend(c.text for c in sh.table.iter_cells())
                elif sh.has_chart:
                    parts.extend(str(s.name)+' '+str(list(s.values)) for s in sh.chart.series)
            return [p for p in parts if p.strip()]
        old=Presentation(plan['starter'])
        before=[visible(s) for s in old.slides]
        lineage=[]
        for n,(spec,slide) in enumerate(zip(plan['slides'],doc.slides),1):
            indices=spec.get('adapted_from',[]) or ([spec['original']] if spec.get('original') else [])
            if any(type(j)!=int or not 1<=j<=len(before) for j in indices):
                checked['errors'].append(spec['id']+': bad starting deck page index')
                continue
            prev=[p for j in indices for p in before[j-1]]
            current=visible(slide)
            for phrase in spec.get('keep_text',[]):
                if not all(review._compact(phrase) in review._compact('\n'.join(content)) for content in [prev,current]):
                    checked['errors'].append(f"{spec['id']}: protected text missing in starter or output: {phrase}")
            lineage.append(dict(id=spec['id'],page=n,from_pages=indices,
                                retained=[p for p in prev if p in current],
                                removed_or_rephrased=[p for p in prev if p not in current],
                                added_or_rephrased=[p for p in current if p not in prev]))
        checked['text_lineage']=lineage
        covered={i for it in lineage for i in it['from_pages']}
        missing=sorted(set(range(1,len(before)+1))-covered)
        checked['unmapped_starter_pages']=missing
        if missing and not plan.get('allow_drop'):
            checked['errors'].append('Unaccounted starter pages: '+str(missing))

def compare(before,after):
    # Only inspect local, immutable outputs of two complete build/check commands.
    def snapshot(folder):
        manifest=load(folder/'manifest.json')
        for name in ('storyboard.json','evidence_map.json','render_report.json','presentation.pptx','environment.json'):
            if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=manifest.get(name):
                raise ValueError(f'Missing or changed artifact: {folder/name}')
        plan=load(folder/'storyboard.json')
        report=load(folder/'render_report.json')
        sources=load(folder/'environment.json')['inputs']
        index=load(folder/'evidence_map.json')
        if report.get('pptx_sha256')!=manifest['presentation.pptx']:
            raise ValueError('Unverified source version')
        return plan,{s['id']:dict(position=n+1,spec=s) for n,s in enumerate(plan['slides'])},index,sources,{
            p['id']:p for p in report['slides']},manifest['presentation.pptx']
    a,left,old,srca,pva,ha=snapshot(before)
    b,right,new,srcb,pvb,hb=snapshot(after)
    if a['case_id']!=b['case_id']:
        raise ValueError('Compare the same case only')
    diffs=[]
    changed={e for e in set(old['evidence'])|set(new['evidence']) if old['evidence'].get(e)!=new['evidence'].get(e)}
    for key in dict.fromkeys([*left,*right]):
        x,y=left.get(key,{}),right.get(key,{})
        p,q=x.get('spec',{}),y.get('spec',{})
        fields=sorted(k for k in set(p)|set(q) if p.get(k)!=q.get(k))
        u,v=[r.get(key,{}).get('preview_sha256') for r in (pva,pvb)]
        affected=sorted((set(p.get('evidence',[]))|set(q.get('evidence',[])))&changed)
        diffs.append(dict(id=key,previous=x.get('position'),current=y.get('position'),changed_fields=fields,
                          changed_evidence=affected,preview_changed=(u!=v) if u and v else None,
                          recheck=bool(fields or affected or u!=v or x.get('position')!=y.get('position'))))
    return dict(case_id=a['case_id'],old_pptx=ha,new_pptx=hb,pages=diffs,reason=b.get('changes',[]),
                changed_sources=sorted(k for k in set(srca)|set(srcb) if srca.get(k)!=srcb.get(k)),
                revisit=[d['id'] for d in diffs if d['recheck']],
                rollback='Use the intact earlier directory and its associated source files. Do not mix versions.')
