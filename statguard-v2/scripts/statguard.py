"""StatGuard 2 reproducible statistical tools. No external service."""
import argparse,sys,json,traceback
from pathlib import Path
from evidence import save,read

def cli():
    app=argparse.ArgumentParser()
    commands=app.add_subparsers(dest='command',required=True)
    for name in ['inspect','run','audit']:
        c=commands.add_parser(name)
        c.add_argument('--work',type=Path,default=Path('work'))
        if name!='run':
            c.add_argument('--case',type=Path)
        if name!='inspect':
            c.add_argument('--output',type=Path,default=Path('output'))
        if name=='inspect':
            c.add_argument('--input',type=Path)
            c.add_argument('--source')
            c.add_argument('--auto-plan',action='store_true')
        if name=='run':
            c.add_argument('--plan',type=Path)
            c.add_argument('--seed',type=int)
        if name=='audit':
            c.add_argument('--strict',action='store_true')
    a=app.parse_args()
    if a.command!='run':
        a.case=a.case or ((getattr(a,'input',None) or Path('input'))/'case.json')
    if a.command=='inspect':
        from inspect_case import inspect
        a.input=a.input or a.case.parent
        inspect(a)
        return 0
    if a.command=='audit':
        from audit import audit
        return audit(a)
    a.plan=a.plan or a.work/'analysis_plan.json'
    if a.output.exists() and any(a.output.iterdir()):
        app.error('Choose a fresh output directory. Existing evidence preserved.')
    a.output.mkdir(exist_ok=True,parents=True)
    plan={}
    try:
        plan=read(a.plan)
        if plan.get('plan_status')!='CONFIRMED':raise ValueError('Review draft and set plan_status to CONFIRMED')
        if a.seed is not None:plan['seed']=a.seed
        from pipeline import run
        state=run(a.output,plan,a.plan.resolve().parent)
        print(state,a.output/'calculation.json')
        return 0 if state=='SUCCESS' else 2
    except Exception as exc:
        msg=str(exc)
        state=getattr(exc,'status',None) or ('MISSING_INPUT' if isinstance(exc,(FileNotFoundError,ImportError)) else
               'NEEDS_CONFIRMATION' if isinstance(exc,ValueError) else 'EXECUTION_ERROR')
        save(a.output/'failure.json',dict(case_id=plan.get('case_id'),status=state,error=msg,exception=type(exc).__name__))
        print(state,msg,file=sys.stderr)
        return 2

if __name__=='__main__':
    sys.exit(cli())
