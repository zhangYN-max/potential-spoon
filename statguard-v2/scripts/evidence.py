import hashlib,json,math,sys,platform,sqlite3,importlib.metadata,shutil
from pathlib import Path

def native(x):
    if isinstance(x,dict):
        return {str(k):native(v) for k,v in x.items()}
    if isinstance(x,(tuple,list)):
        return [native(v) for v in x]
    if hasattr(x,'tolist'):
        return native(x.tolist())
    if isinstance(x,float) and not math.isfinite(x):
        return None
    return x

def save(p,d):
    p=Path(p)
    p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_name(p.name+'.tmp')
    t.write_text(json.dumps(native(d),ensure_ascii=False,indent=2,allow_nan=False,default=str)+'\n',encoding='utf8')
    t.replace(p)

def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8-sig'),parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))

def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def inside(root,relative):
    p=(Path(root)/relative).resolve()
    if not p.is_relative_to(Path(root).resolve()):
        raise ValueError('path escapes input: '+str(relative))
    return p

def walk(x,path=''):
    if isinstance(x,(list,dict)):
        for k,v in (enumerate(x) if isinstance(x,list) else x.items()):
            yield from walk(v,path+'/'+str(k).replace('~','~0').replace('/','~1'))
    else:
        yield path,x

def risk(rows,code,action,detail,question=None):
    item=dict(code=code,action=action,detail=detail)
    if question:
        item['question']=question
    rows.append(item)

def freeze(out,plan,root):
    env=dict(python=sys.version,platform=platform.platform(),sqlite=sqlite3.sqlite_version)
    for name in ('numpy','pandas','scipy','statsmodels','matplotlib'):
        try:env[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:env[name]=None
    save(out/'environment.json',env)
    for f in Path(__file__).resolve().parent.glob('*.py'):
        shutil.copyfile(f,out/'code'/f.name)
    files={plan['source']['path'],*[s['path'] for s in plan.get('databases',[])],*plan.get('documents',[])}
    files.update(p for p in ('case.json','task.md') if (root/p).is_file())
    for name in files:
        if Path(name).is_absolute():raise ValueError('Use relative input names')
        p=inside(root,name)
        if p.is_file():
            dst=inside(out/'source',name)
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(p,dst)
    save(out/'plan.json',dict(plan,root='source'))
    (out/'reproduce.py').write_text("""from pathlib import Path
import sys,subprocess
base=Path(__file__).resolve().parent
dest=Path(sys.argv[1]).resolve()
subprocess.run([sys.executable,'-B',str(base/'code/statguard.py'),'run','--plan',str(base/'plan.json'),'--output',str(dest)],check=True)
""",encoding='utf8')
