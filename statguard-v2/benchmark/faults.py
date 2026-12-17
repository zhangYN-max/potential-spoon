"""Post-run audit challenge on disposable copies of the original treatment outputs."""
import sys,shutil,json,tempfile,contextlib,io
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from audit import audit
from evidence import read,save

def verify(base):
    for key in 'ABC':
        root=Path(base)/key
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'trial'
            shutil.copytree(root/'output',out)
            args=SimpleNamespace(case=root/'input/case.json',output=out,strict=True)
            with contextlib.redirect_stdout(io.StringIO()):assert audit(args)==0
            p=out/'result.json'
            obj=read(p)
            if key=='A':obj['effects'][0]['low']=obj['effects'][1]['low']
            elif key=='B':
                t=next(t for t in obj['effects'] if t['term']=='M-H')
                t['adjusted']=t['p']
            else:
                with (out/'report.md').open('a',encoding='utf8') as f:f.write('\n结果证明有效。\n')
            save(p,obj)
            with contextlib.redirect_stdout(io.StringIO()):assert audit(args)==2
            errs=read(out/'audit_report.json')['errors']
            assert any({'A':'/low','B':'/adjusted','C':'unsupported inference'}[key] in e for e in errs),errs
            print(key,errs[0])
if __name__=='__main__':verify(sys.argv[1])
