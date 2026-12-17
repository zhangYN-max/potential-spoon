from pathlib import Path
import csv
from evidence import digest,save,read,inside
from contract import outline,schema
from database import inspect_db

def inspect(args):
    root=args.input.resolve()
    case=read(args.case) if args.case.is_file() else {}
    work=args.work
    work.mkdir(exist_ok=True,parents=True)
    files={}
    options=[]
    summaries=[]
    known={}
    try:
        import data
    except ImportError:data=None
    for p in sorted(root.rglob('*')):
        if not p.is_file() or p.is_symlink() or work.resolve() in p.resolve().parents:continue
        name=p.relative_to(root).as_posix()
        d=files[name]=dict(bytes=p.stat().st_size,sha256=digest(p))
        if p.resolve()==args.case.resolve():continue
        try:
            with p.open('rb') as src:isdb=src.read(16)==b'SQLite format 3\0'
            if isdb:
                d['sqlite']=inspect_db(p)
                opts=[dict(path=name,table=t) for t in d['sqlite']['tables']]
            elif p.suffix.lower() in ('.csv','.tsv','.txt','.data','.dat','.psv','.xlsx','.json','.jsonl'):opts=[dict(path=name)]
            else:continue
            for spec in opts:
                if data is None:
                    d['warning']='Install numpy/pandas for field scan'
                    continue
                df,info=data.read_table(p,spec)
                if not isdb and 'header' in info:spec.update({k:info[k] for k in ('sep','header','encoding','sheet') if k in info})
                columns=data.profile(df)
                if {'field','type'}<=set(df):
                    known.update({v['field']:{k:x for k,x in v.items() if k!='field' and x} for v in df.to_dict('records')})
                else:options.append((spec,columns))
                d.setdefault('views',[]).append(dict(source=spec,rows=len(df),same_values=int(df.duplicated(keep=False).sum()),profile=columns,read=info))
                summaries.extend(dict(source=name,table=spec.get('table',''),field=k,**v) for k,v in columns.items())
        except Exception as exc:d['issue']=str(exc)
    save(work/'inventory.json',files)
    save(work/'database_audit.json',{k:v['sqlite'] for k,v in files.items() if 'sqlite' in v})
    s=schema(case.get('output_contract'))
    save(work/'contract_skeleton.json',dict(case_id=case.get('case_id'),fields=list(outline(s)),original=case.get('output_contract')))
    if summaries:
        with (work/'field_profile.csv').open('w',encoding='utf-8',newline='') as out:
            w=csv.DictWriter(out,fieldnames=summaries[0])
            w.writeheader()
            w.writerows(summaries)
    questions=['Confirm source, header and dictionary','Identify observational unit and key','Confirm targets, measurement scale and families']
    save(work/'clarification_questions.json',questions)
    if args.auto_plan:
        spec,cols=next(((a,b) for a,b in options if a['path']==args.source),options[0] if options else ({},{}))
        if args.source and args.source!=spec.get('path'):raise ValueError('requested source unavailable')
        fields={k:dict(type=v['type_hint'],unit='unknown') for k,v in cols.items()}
        for k in fields:
            if k in known:fields[k].update({n:v for n,v in known[k].items() if n in ('type','source','unit','meaning')})
        path=work/'analysis_plan.json'
        if path.exists():raise ValueError('Draft already exists; select new work directory')
        import os
        try:relative=os.path.relpath(root,work.resolve())
        except ValueError:relative=str(root)
        save(path,dict(plan_status='DRAFT',case_id=case.get('case_id'),root=relative,source=spec,fields=fields,
                       key=[],databases=[],analyses=[],seed=42,reps=1000))
    print('Inventory:',len(files),'files,',len(options),'candidate views. Review',work)
