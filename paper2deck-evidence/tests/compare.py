"""Ablation on a fictional example. Compare file readability vs source-aware checks."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter
from pptx import Presentation

home=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(home/'scripts'))
import deck
import evidence
import run
import sources
import workflow

root=home/'examples'
base=run.load(root/'plan.json')
rows=[]
for name,mutation in [
    ('clean',lambda s:None),
    ('wrong value',lambda s:s['table'][1].__setitem__(2,'42 ms')),
    ('wrong unit',lambda s:s['table'][1].__setitem__(1,'18 s')),
    ('swapped rows',lambda s:s['table'].__setitem__(slice(1,3),s['table'][2:0:-1])),
    ('swapped values in one row',lambda s:s['table'][1].__setitem__(slice(1,3),s['table'][1][2:0:-1])),
    ('derived difference wrong',lambda s:s['points'].__setitem__(0,s['points'][0].replace('21 ms','20 ms'))),
    ('baseline and comparison reversed',lambda s:s['derivations'][0].update(baseline={'evidence':'B','value':'39 ms'},comparison={'evidence':'A','value':'18 ms'})),
    ('wrong source label',lambda s:s.update(caption='表 9')),
    ('unbound result',lambda s:s['bindings'].update({'points.0':['unknown']})),
    ('no talk cue',lambda s:s.update(notes=''))]:
    p=copy.deepcopy(base)
    mutation(p['slides'][2])
    with tempfile.TemporaryDirectory() as d:
        d=Path(d)
        deck.build(p,root,d)
        start=perf_counter()
        pptx=Presentation(d/'presentation.pptx')
        bad=len(pptx.slides)!=4 or not all(any(o.has_text_frame and o.text for o in s.shapes) for s in pptx.slides)
        opened=perf_counter()
        doc=sources.extract(root/'paper.md',d)
        qa,index,_=evidence.evaluate(p,{'P':doc},root)
        workflow.budget(p,run.load(root/'case.json'),{'P':doc},index,qa)
        hits=qa['errors']+qa['unverified']
        end=perf_counter()
        rows.append(dict(variant=name,basic_alert=bad,source_alert=bool(hits),details=hits,
                         basic_ms=round((opened-start)*1000,2),added_ms=round((end-opened)*1000,2)))
print(json.dumps(rows,ensure_ascii=False,indent=2))
if any(r['basic_alert'] or r['source_alert']!=(r['variant']!='clean') for r in rows):
    raise SystemExit(1)
