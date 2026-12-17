"""Run the same saved-file mutations through two revisions of compare_starter."""
import argparse
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import sys
from pptx import Presentation
from pptx.util import Pt
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import deck
import review

def compare(label,check,src,dst,plan):
    t=perf_counter()
    result=check(src,dst,plan)
    return dict(implementation=label,ms=round(1000*(perf_counter()-t),2),
                errors=result['errors'],warnings=result['warnings'])

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--previous',type=Path,help='Optional trusted previous release directory, local only')
    args=cli.parse_args()
    checks={'current':review.compare_starter}
    if args.previous:
        spec=importlib.util.spec_from_file_location('previous_review',args.previous/'scripts/review.py')
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        checks['previous']=module.compare_starter
    results=[]
    with TemporaryDirectory() as name:
        root=Path(name)
        src=root/'original.pptx'
        dst=root/'presentation.pptx'
        demo=Presentation()
        for text in ('Method','Limitations'):
            slide=demo.slides.add_slide(demo.slide_layouts[1])
            slide.shapes.title.text=text
            slide.placeholders[1].text='Fixed input'
            slide.notes_slide.notes_text_frame.text='Original notes'
        demo.save(src)
        plan=dict(starter=src.name,evidence=[dict(id='A',source='paper',locator='Method',page=1)],
                  slides=[dict(original=i,id=str(i),role='method',title=t,evidence=['A'],notes='Discuss scope')
                          for i,t in enumerate(('Method','Limitations'),1)])
        key='#'+str(demo.slides[0].placeholders[1].shape_id)
        plan['slides'][0]['edits']={key:dict(find='input',replace='sample')}
        deck.build(plan,root,root)
        clean=dst.rename(root/'clean.pptx')
        for variant in ('clean','hidden','new_object','edited_shape_moved','changed_master',
                        'non_target_text','source_notes_removed','corrupted_replacement'):
            p=Presentation(clean)
            a,b=p.slides
            if variant=='hidden':
                b._element.set('show','0')
            if variant=='new_object':
                b.shapes.add_textbox(Pt(50),Pt(60),Pt(90),Pt(40)).text='Surprise'
            if variant=='edited_shape_moved':
                a.placeholders[1].top+=Pt(55)
            if variant=='changed_master':
                b.slide_layout.slide_master.shapes[0].name='Different'
            if variant=='non_target_text':
                b.shapes.title.text='Unrelated'
            if variant=='source_notes_removed':
                b.notes_slide.notes_text_frame.text='Discarded'
            if variant=='corrupted_replacement':
                a.placeholders[1].text='Fixed samples'
            p.save(dst)
            row={'variant':variant,'expected_alert':variant!='clean'}
            for label,fn in checks.items():
                row[label]=compare(label,fn,src,dst,plan)
                row[label]['alert']=bool(row[label]['errors'] or row[label]['warnings'])
            results.append(row)
    print(json.dumps(results,ensure_ascii=False,indent=2))
    if not all(x['current']['alert']==x['expected_alert'] for x in results):
        raise SystemExit(1)

if __name__=='__main__':
    main()
