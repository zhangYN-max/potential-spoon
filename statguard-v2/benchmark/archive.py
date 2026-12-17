"""Round-trip the two original sets of deliverables. No execution of archived code."""
from pathlib import Path
import hashlib,json,sys
from scoring import score
from fixtures import make

base=Path(__file__).resolve().parent
def sha(b):return hashlib.sha256(b).hexdigest()
def encode(group):
    root=Path(group)
    for k in 'ABC':
        origin=root/k
        record=dict(case=k,metrics=score(root,k),input={},output={})
        for kind in ('input','output'):
            folder=origin/kind
            for p in sorted(folder.rglob('*')):
                if not p.is_file():continue
                b=p.read_bytes()
                name=p.relative_to(folder).as_posix()
                obj=dict(sha256=sha(b),bytes=len(b))
                if p.suffix.lower() in ('.png','.sqlite','.db','.pyc'):
                    obj['storage']='binary digest only'
                elif name.startswith('code/') and (base.parent/'scripts'/p.name).read_bytes()==b:
                    obj['same_as']='scripts/'+p.name
                else:obj['text']=b.decode('utf8')
                record[kind][name]=obj
        yield record

def pack(root):
    for group in ('control','treatment'):
        parts=list(encode(Path(root)/group))
        for r in parts:
            path=base/(group+'-'+r['case']+'.jsonl')
            path.write_bytes((json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n').encode())

def check(root):
    root=Path(root)
    for group in ('control','treatment'):
        sub=root/group
        make(sub)
        for path in sorted(base.glob(group+'-?.jsonl')):
            line=path.read_text(encoding='utf8')
            r=json.loads(line)
            k=r['case']
            for name,obj in r['input'].items():
                if 'text' in obj:assert sha((sub/k/'input'/name).read_bytes())==obj['sha256']
            for name,obj in r['output'].items():
                p=(sub/k/'output'/name).resolve()
                assert p.is_relative_to((sub/k/'output').resolve())
                if 'storage' in obj:
                    if name.startswith('source/') and name.endswith('.sqlite'):
                        p.parent.mkdir(parents=True,exist_ok=True)
                        p.write_bytes((sub/k/'input'/Path(name).name).read_bytes())
                    continue
                b=(base.parent/obj['same_as']).read_bytes() if 'same_as' in obj else obj['text'].encode()
                assert sha(b)==obj['sha256'],name
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b)
            actual=score(sub,k)
            for key in ('correct','total','case_id','n_ok','terms_ok','report'):
                assert actual[key]==r['metrics'][key],key
            print(group,k,actual['correct'],actual['total'],'text verified')
if __name__=='__main__':
    if sys.argv[1]=='pack':pack(sys.argv[2])
    elif sys.argv[1]=='check':check(sys.argv[2])
    else:raise ValueError('pack | check and a directory')
