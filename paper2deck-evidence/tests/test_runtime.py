"""Full local work orders with actual templates and an editable starting file."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

from pptx import Presentation
from pptx.util import Inches
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import run, intake, records

class TestWorkorder(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        w=self.w=Path(folder.name)
        src=w/'input'
        art=src/'artifacts'
        art.mkdir(parents=True)
        self.case=src/'case.json'
        self.order=art/'slide-workorder.json'
        self.task=dict(case_id=11,output_contract=['case_id','status','editable_source','export_artifact',
                                                  'content_map','compliance_checks','exceptions'])
        run.dump(self.case,self.task)
        (src/'task.md').write_text('Adapt two pages to one, retaining the method.',encoding='utf8')
        run.dump(self.order,dict(mode='adapt',total_slides=1,duration_minutes=1))
        run.dump(src/'material.json',dict(note='Both methods used the same host.'))
        doc=Presentation()
        for title in ('Study design','Results'):
            slide=doc.slides.add_slide(doc.slide_layouts[1])
            slide.shapes.title.text=title
            slide.placeholders[1].text='same host'
        before=art/'starting-deck.pptx'
        doc.save(before)
        doc=Presentation()
        doc.slide_width=Inches(13.33)
        doc.slide_layouts[1].name='Colloquium'
        after=art/'target-template.pptx'
        doc.save(after)
        self.plan=dict(case_id=11,mode='adapt',starter=str(before),template=str(after),
                       recompose=True,sources={'P':str(src/'material.json')},source_review={'P':'Read note'},
                       summary='The comparison held the host fixed.',changes=['Condensed two source pages.'],
                       evidence=[dict(id='E',source='P',page=1,locator='note',kind='method',
                                      quote='Both methods used the same host.')],
                       slides=[dict(id='a',adapted_from=[1,2],title='Study design',points=['Both methods used the same host.'],
                                    layout=1,keep_text=['same host'],evidence=['E'],role='method',seconds=60,
                                    notes='A shared host controls one source of variation.')])

    def build(self,name):
        p=self.w/(name+'.json')
        run.dump(p,self.plan)
        out=self.w/name
        args=SimpleNamespace(action='build',plan=p,case=self.case,work=self.w/'cache',out=out,
                             no_render=True,signoff=None)
        with contextlib.redirect_stdout(io.StringIO()):
            run.process(args)
        return run.load(out/'result.json')

    def test_order_and_actual_target(self):
        with contextlib.redirect_stdout(io.StringIO()):
            intake.prepare(self.case,self.w/'index')
        plan=run.load(self.w/'index/skeleton.json')
        self.assertEqual(plan['slides'][0]['seconds'],60)
        self.assertTrue(Path(plan['starter']).samefile(self.plan['starter']))
        inventory=run.load(self.w/'index/intake.json')
        self.assertEqual(len(inventory['office']),2)
        result=self.build('v1')
        self.assertTrue(set(self.task['output_contract'])<=result.keys())
        self.assertIsNone(result['export_artifact'])
        self.assertEqual(result['content_map'][0]['layout'],'Colloquium')
        self.assertEqual(result['compliance_checks']['errors'],[])
        self.assertEqual(result['editable_source'],'presentation.pptx')
        actual=Presentation(self.w/'v1'/result['editable_source'])
        self.assertEqual(len(actual.slides),1)
        self.assertEqual(actual.slide_width,Inches(13.33))
        self.assertIn('shared host',(self.w/'v1/speaker_notes.md').read_text(encoding='utf8'))
        self.assertEqual(run.load(self.w/'v1/slide_diff.json')['text_lineage'][0]['from_pages'],[1,2])

    def test_drop_or_loss_reported(self):
        self.plan['slides'][0].update(adapted_from=[1],keep_text=['absent phrase'])
        result=self.build('bad')
        errors=' '.join(result['compliance_checks']['errors'])
        self.assertIn('Unaccounted starter pages',errors)
        self.assertIn('protected text missing',errors)

    def test_budget_mismatch_and_interrupt(self):
        self.plan['slides'][0]['seconds']=61
        result=self.build('over')
        self.assertIn('order.duration_minutes',' '.join(result['exceptions']))
        self.assertIsNone(result['editable_source'])
        self.assertEqual(result['status'],'failed')
        self.assertTrue((self.w/'over/storyboard.json').is_file())
        self.assertTrue((self.w/'over/evidence_map.json').is_file())

    def test_impact_and_tampering(self):
        self.build('v1')
        self.plan['evidence'][0]['locator']='note, first sentence'
        self.build('v2')
        d=records.compare(self.w/'v1',self.w/'v2')
        self.assertEqual(d['revisit'],['a'])
        self.assertEqual(d['pages'][0]['changed_fields'],[])
        self.assertIsNone(d['pages'][0]['preview_changed'])
        (self.w/'v2/presentation.pptx').write_bytes(b'altered')
        with self.assertRaises(ValueError):
            records.compare(self.w/'v1',self.w/'v2')

    def test_timing_and_contract_types(self):
        self.assertEqual(sum(intake.allocate([1,3,3,1],93)),93)
        with self.assertRaises(ValueError):
            intake.allocate([1,2],1)
        self.task['output_contract']={'fields':[dict(name='content_map',type='object'),
                                               dict(name='editable_source',type='object'),
                                               dict(name='compliance_checks',type='array')]}
        run.dump(self.case,self.task)
        out=self.build('types')
        self.assertEqual(out['editable_source']['path'],'presentation.pptx')
        self.assertIsInstance(out['content_map']['pages'],list)
        self.assertIsInstance(out['compliance_checks'],list)

    def test_status_enum_and_invalid_binding(self):
        c=dict(type='object',properties={'status':{'enum':['success','partial','failed']}})
        result=dict(status='complete')
        run.status_contract(dict(output_contract=c),result,{},[])
        self.assertEqual(result['status'],'success')
        self.plan['slides'][0]['bindings']={'title':['X']}
        errors=' '.join(self.build('wrong')['exceptions'])
        self.assertIn("not in this slide evidence: ['X']",errors)
        self.assertNotIn('unknown field in bindings: title',errors)

if __name__=='__main__':
    unittest.main(verbosity=2)

