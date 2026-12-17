"""Local files only. Paths in a delivery are always relative to its root."""
import hashlib, json, os, shutil, subprocess, tempfile
from pathlib import Path

def need(test, why):
    if not test:
        raise ValueError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def inside(root, name):
    p=Path(name)
    need(name and not p.is_absolute() and not p.drive and '..' not in p.parts and
         ':' not in str(name) and '\\' not in str(name), f"unsafe relative path {name}")
    dest=(root/p).resolve()
    need(root.resolve() in dest.parents, f"path escapes {root}: {name}")
    return dest

def read(p):
    def unique(rows):
        need(len(dict(rows))==len(rows), f"duplicate field in {p}")
        return dict(rows)
    return json.loads(p.read_text(encoding="utf-8-sig"),object_pairs_hook=unique,
                      parse_constant=lambda s: need(False,"non-finite JSON "+s))

def write(p,obj):
    p.parent.mkdir(parents=True,exist_ok=True)
    raw=obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as tmp:
        tmp.write(raw)
    os.replace(tmp.name,p)

def svg_png(data,dest):
    from draw import parse
    parse(data)
    try:
        import resvg_py
    except ImportError:
        try:
            import cairosvg
        except (ImportError,OSError):
            with tempfile.TemporaryDirectory() as t:
                src=Path(t)/'source.svg'
                src.write_bytes(data)
                if shutil.which('rsvg-convert'):
                    cmd=['rsvg-convert',str(src),'-o',str(dest)]
                elif shutil.which('inkscape'):
                    cmd=['inkscape',str(src),'--export-filename='+str(dest)]
                else:
                    raise RuntimeError("no usable SVG renderer")
                subprocess.run(cmd,check=True,timeout=25,capture_output=True)
                return cmd[0]
        write(dest,cairosvg.svg2png(bytestring=data))
        return 'cairosvg'
    write(dest,resvg_py.svg_to_bytes(svg_string=data.decode('utf-8-sig')))
    return 'resvg_py'

def kind(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:3]==b'\xff\xd8\xff':
        return 'image/jpeg'
    from draw import parse
    parse(data)
    return 'image/svg+xml'

def asset_key(obj):
    parts=[obj['class'],obj['state']]
    need(all(isinstance(x,str) and x.strip() and '@' not in x for x in parts),"supply class and state")
    return '@'.join(parts)

def verify_sources(root,facts):
    """Compare explicitly linked values with raw JSON, including array entries."""
    def pointer(obj,path):
        need(isinstance(path,str) and path.startswith('/'),'JSON Pointer must start with /')
        for segment in path[1:].split('/'):
            segment=segment.replace('~1','/').replace('~0','~')
            if isinstance(obj,list):
                need(segment.isdigit() and str(int(segment))==segment,'bad array index '+segment)
                segment=int(segment)
            obj=obj[segment]
        return obj
    cache={}
    for b in facts.get('bindings',[]):
        src=inside(root,b['file'])
        if src not in cache:
            cache[src]=read(src)
        original=pointer(cache[src],b['source'])
        expected=pointer(facts,b['fact'])
        need(json.dumps(original,sort_keys=True)==json.dumps(expected,sort_keys=True),
             f"raw source mismatch: {b['file']} {b['source']} -> {b['fact']}")

def distinct_states(book):
    for cls,states in book['protocol'].get('exclusive',{}).items():
        need(isinstance(states,list) and len(set(states))==len(states),'list distinct visual states for '+cls)
        keys=[cls+'@'+s for s in states if cls+'@'+s in book['assets']]
        need(len({book['assets'][k]['sha256'] for k in keys})==len(keys),
             'same master for visually exclusive states '+str(keys))

def require_truth(f):
    ids=set()
    counts={}
    for o in f['objects']:
        k=asset_key(o)
        counts[k]=counts.get(k,0)+1
        need(o['id'] not in ids, "duplicate object "+o['id'])
        ids.add(o['id'])
    for edge in f.get('edges',[]):
        need(edge['from'] in ids and edge['to'] in ids, "unknown endpoint "+edge['id'])
    for x in f.get('labels',[])+f.get('edges',[]):
        need(x['id'] not in ids,"duplicate element "+x['id'])
        ids.add(x['id'])
    declared=f['counts']
    need(all(type(v) is int and v>=0 for v in declared.values()) and
         {k:v for k,v in declared.items() if v}==counts, f"{f['id']} required {declared}, listed {counts}")
    need(len(f['size'])==2 and all(type(i) is int and i>0 for i in f['size'])
         and f['size'][0]*f['size'][1]<=50000000,"unsafe canvas size")
    for item in f['objects']+f.get('labels',[]):
        if 'class' in item or 'box' in item:
            x,y,w,h=item['box']
            need(min(x,y)>=0 and min(w,h)>0 and x+w<=f['size'][0]+.01 and y+h<=f['size'][1]+.01,
                 'outside viewport '+item['id'])
