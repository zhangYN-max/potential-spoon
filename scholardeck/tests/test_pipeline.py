"""Regression controls, independent of an Office installation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest, json, sys, copy, os
from unittest.mock import patch
HOME=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HOME/'scripts'))
import run, audit, deck, sources, intake, layout
from office import Package,sha,xml,pack,shapes,text,q,NS
from zipfile import ZipFile

class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w=Path(self.tmp.name);self.path=run.demo(self.w)
        self.plan=intake.read(self.path)
        self.root=self.path.parent
        self.data={'S':sources.extract(self.root/'material.md',self.w)}
        self.out=self.w/'out';self.out.mkdir()
    def build(self):
        e=sources.check(self.plan,self.data)
        return deck.build(self.plan,self.root,self.w,self.out,e)
    def test_migration_and_time_contract(self):
        self.plan['constraints']['exact_slides']=3
        self.plan['constraints']['max_seconds']=105
        self.assertEqual({i['code'] for i in audit.requirements(self.plan)},{'TIME_BUDGET','SLIDE_BUDGET'})
        problems=[]
        run.contract_result(self.plan,{'output_contract':{'required_fields':['paper_decision']}},{},problems)
        self.assertEqual(problems[0]['code'],'CONTRACT_FIELD')
    def test_no_export_is_partial_and_preserves_actual_files(self):
        result=run.execute(self.path,self.w,self.out,'build',10)
        self.assertEqual(result['status'],'PARTIAL')
        self.assertEqual(result['metrics']['inherited_pages'],5)
        self.assertFalse((self.out/'presentation.pdf').exists())
        self.assertTrue((self.out/'presentation.pptx').exists())
    def test_invalid_source_never_passes(self):
        self.plan['sources']['S']='absent.pdf'
        intake.dump(self.path,self.plan)
        self.assertEqual(run.execute(self.path,self.w,self.out,'build',10)['status'],'MISSING_INPUT')
    def test_actual_template_tampering(self):
        spec=self.build();f=self.out/'presentation.pptx'
        def verify():
            return audit.verify(f,self.root/'template.pptx',self.plan,spec)
        self.assertEqual(verify()['issues'],[])
        src=Package(f)
        src.data[src.layouts[0]['theme']]+=b'\n'
        with ZipFile(f,'w') as z:
            for k,v in src.data.items():z.writestr(k,v)
        self.assertEqual(verify()['metrics']['inherited_pages'],0)
    def test_geometry_drift_and_overlap(self):
        self.plan['slides'][1]['boxes']={'body':[22,30,940,400]}
        spec=self.build()
        res=audit.verify(self.out/'presentation.pptx',self.root/'template.pptx',self.plan,spec)
        self.assertTrue({'OUT_OF_BOUNDS','OVERLAP'}<={i['code'] for i in res['issues']})
    def test_no_silent_font_shrink(self):
        self.plan['slides'][1]['body']=['研究条件需要完整保留。'*75]
        spec=self.build()
        s=spec['slides'][1]['shapes'][1]
        self.assertGreaterEqual(s['size'],spec['style']['min_body'])
        self.assertIn('TEXT_OVERFLOW',[i['code'] for i in spec['issues']])
    def test_template_auto_matching(self):
        for p in self.plan['slides']:p.pop('layout')
        first=self.build()
        self.assertTrue(first['slides'][0]['layout'].endswith('Layout1.xml'))
        self.assertTrue(first['slides'][2]['layout'].endswith('Layout3.xml'))
        self.assertEqual(first['issues'],[])
    def test_rerun_and_hashed_sources(self):
        one=self.build();f=self.out/'presentation.pptx';h=sha(f.read_bytes())
        two=self.build()
        self.assertEqual(sha(f.read_bytes()),h)
        self.assertEqual(one,two)
    def test_render_failure_is_retained(self):
        fake={'issues':[run.issue('RENDER_FAILED','test only')],'pdf':None,'previews':[],'metrics':{}}
        with patch.object(run.render,'render',return_value=fake):
            self.assertEqual(run.execute(self.path,self.w,self.out,'full',10)['status'],'RENDER_FAILED')
        self.assertTrue((self.out/'evidence_map.json').exists())
    def test_inspection_is_not_a_case_answer(self):
        intake.dump(self.root/'case.json',{'case_id':217,'output_contract':{'fields':['key1','key2']}})
        intake.discover(self.root/'case.json',self.w)
        p=intake.read(self.w/'skeleton.json')
        self.assertEqual(p['case_id'],217)
        self.assertEqual(p['slides'],[])
        self.assertEqual(p['result_fields'],dict(key1=None,key2=None))
    def test_nonlocal_pdf_figure_reference(self):
        item=dict(path='missing.png',ref='T',caption='表 1')
        self.plan['slides'][3].pop('chart')
        self.plan['slides'][3]['figures']=[item]
        spec=self.build()
        self.assertIn('FIGURE_FAILED',[i['code'] for i in spec['issues']])
if __name__=='__main__':unittest.main()
