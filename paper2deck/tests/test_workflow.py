"""Offline regression tests. All input data is fictional. No network or Office."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/'scripts'))
from pptx import Presentation
from pptx.util import Inches
from pptx.chart.data import CategoryChartData
from PIL import Image

import deck
import evidence
import review
import run
import sources


class TestWorkflow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.root=HERE/'examples'
        self.plan=run.load(self.root/'plan.json')
        self.docs={'P':sources.extract(self.root/'paper.md',self.out)}

    def qa(self):
        return evidence.evaluate(self.plan,self.docs,self.root)[0]

    def build(self):
        return deck.build(self.plan,self.root,self.out)

    @property
    def file(self):
        return self.out/'presentation.pptx'

    def test_gold(self):
        qa,idx,rows=evidence.evaluate(self.plan,self.docs,self.root)
        self.assertFalse(qa['errors']+qa['unverified']+qa['warnings'])
        self.assertEqual(qa['seconds'],120)
        self.assertEqual(qa['quote_matches'],5)
        self.assertEqual(idx['reverse']['L'],['s2','s3','s4'])
        for r in rows:
            if r[1]=='s3' and r[2].startswith('table.'):
                self.assertIn(r[4],{'table.1':['A'],'table.2':['B'],'table.0':['A','B','L']}[r[2]])
        self.assertTrue(any(r[2]=='table.1' and r[4]=='A' for r in rows))

    def test_fault_injection(self):
        clean=copy.deepcopy(self.plan)
        # Independent mutations of a single plan, one defect per run.
        for name,change,key,fragment in [
            ('wrong source',lambda p:p['evidence'][0].update(source='X'),'errors','not declared'),
            ('bad physical page',lambda p:p['evidence'][0].update(page=4),'errors','physical page'),
            ('false quote',lambda p:p['evidence'][2].update(quote='扫描 10 ms'),'errors','quote mismatch'),
            ('wrong number',lambda p:p['slides'][2]['table'][1].__setitem__(1,'81 ms'),'unverified','81ms'),
            ('wrong unit',lambda p:p['slides'][2]['table'][1].__setitem__(1,'18 s'),'unverified','18s'),
            ('bad reference',lambda p:p['slides'][2].update(caption='表 7'),'errors','unbound reference'),
            ('wrong binding',lambda p:p['slides'][2]['bindings'].update({'table.2':['A']}),'unverified','39ms'),
            ('notes omitted',lambda p:p['slides'][0].update(notes=''),'errors','missing talk cue'),
            ('page count',lambda p:p['constraints'].update(exact_slides=3),'errors','violates'),
            ('duration',lambda p:p['slides'][0].update(seconds=80),'errors','budget'),
            ('dangling id',lambda p:p['slides'][1].update(evidence=['X']),'errors','unresolved'),
            ('image absent',lambda p:p['slides'][1].update(image={'path':'missing.png','caption':'sample','evidence':'M'}),'errors','image missing')
        ]:
            with self.subTest(name=name):
                self.plan=copy.deepcopy(clean)
                change(self.plan)
                self.assertTrue(any(fragment in issue for issue in self.qa()[key]))
        self.assertEqual(list(evidence.refs('Fig. 2 shows Figure 3(b)')), [('fig','2',''),('fig','3','b')])

    def test_repeat_and_tamper(self):
        r1=self.build()
        first=review.review(self.plan,self.out,False)
        self.assertFalse(first['errors'])
        self.assertFalse(first['rendered'])
        self.assertEqual(r1,self.build())
        self.assertEqual(first['slides'],review.review(self.plan,self.out,False)['slides'])
        p=Presentation(self.file)
        p.slides[0].notes_slide.notes_text_frame.text='changed'
        next(x.table for x in p.slides[2].shapes if x.has_table).cell(1,1).text='85 ms'
        p.save(self.file)
        e=' '.join(review.review(self.plan,self.out,False)['errors'])
        self.assertIn('table cells',e)
        self.assertIn('native notes',e)

    def test_template_and_starter(self):
        p=Presentation()
        p.slide_width,p.slide_height=Inches(10),Inches(7.5)
        p.slide_layouts[1].name='Research-layout'
        p.slides.add_slide(p.slide_layouts[0]).shapes.title.text='Demo text to remove'
        template=self.out/'base.pptx'
        p.save(template)
        before=run.sha(template)
        self.plan['template']=str(template)
        self.plan['slides'][1].update(layout=1,slots={'title':0,'body':1})
        self.build()
        self.assertEqual(before,run.sha(template))
        p=Presentation(self.file)
        self.assertEqual(len(p.slides),4)
        self.assertEqual(p.slides[1].slide_layout.name,'Research-layout')
        self.assertIn('计时',p.slides[1].shapes.title.text)
        name=p.slides[1].shapes.title.name
        self.assertEqual(p.slide_width,Inches(10))
        self.plan['starter']=str(self.file.rename(self.out/'original.pptx'))
        for n,s in enumerate(self.plan['slides'],1):
            s.update(original=n,replace_notes=True)
            s.pop('table',None)
        self.plan['slides'][1].update(edits={name:{'find':'计时','replace':'耗时'}},relayout=True,layout=1)
        self.build()
        self.assertTrue(Presentation(self.file).slides[1].shapes.title.text.startswith('耗时'))
        self.assertTrue(Presentation(self.plan['starter']).slides[1].shapes.title.text.startswith('计时'))
        self.assertEqual(len(Presentation(self.file).slide_masters),2)
        diff=review.compare_starter(self.plan['starter'],self.file,self.plan)
        self.assertFalse(diff['errors'])
        self.assertEqual(diff["pages"][2]["native_tables"][0]["values"][1][1],"18 ms")
        self.plan['slides'].pop()
        with self.assertRaisesRegex(ValueError,'Missing starter'):
            self.build()

    def test_chart_and_picture(self):
        s=self.plan['slides'][2]
        s.pop('table')
        s.update(chart=dict(type='column',unit='ms',categories=['A','B'],series=[dict(name='scan',values=[18,39])]))
        pic=self.out/'img.png'
        Image.new('RGB',(640,320),'white').save(pic)
        self.plan['slides'][1]['image']=dict(path=str(pic),caption='test',evidence='M')
        self.build()
        report=review.review(self.plan,self.out,False)
        self.assertFalse(report['errors'])
        self.assertEqual(report['slides'][1]['image_sha256'],run.sha(pic))
        self.assertEqual(report['slides'][2]['chart_values'][0]['values'],[18,39])
        p=Presentation(self.file)
        data=CategoryChartData()
        data.categories=['A','B']
        data.add_series('scan',[19,39])
        next(x.chart for x in p.slides[2].shapes if x.has_chart).replace_data(data)
        p.save(self.file)
        self.assertIn('series differs',' '.join(review.review(self.plan,self.out,False)['errors']))

    def test_contract_and_early_save(self):
        sample=run.load(self.root/'case.json')
        sample['output_contract']['fields'].append('extra_field')
        case=self.out/'case.json'
        run.dump(case,sample)
        cmd=[sys.executable,'-B',str(HERE/'scripts/run.py'),'build',str(self.root/'plan.json'),
             '--case',str(case),'--work',str(self.out/'work'),'--out',str(self.out/'result'),'--no-render']
        r=subprocess.run(cmd,capture_output=True)
        self.assertEqual(r.returncode,1)
        data=run.load(self.out/'result/result.json')
        self.assertEqual(data['status'],'partial')
        self.assertIsNone(data['extra_field'])
        self.assertTrue((self.out/'result/presentation.pptx').is_file())
        self.assertIn('extra_field',' '.join(data['uncertainty']))

    def test_adverse_input(self):
        bad=self.out/'bad.pdf'
        self.assertEqual(sources.extract(bad,self.out)['status'],'missing')
        bad.write_bytes(b'not a PDF')
        self.assertEqual(sources.extract(bad,self.out)['status'],'failed')
        self.plan['slides'][0]['title']='很长的标题'*100
        self.assertTrue(any('overflow' in m for m in self.build()['warnings']))


if __name__=='__main__':
    unittest.main(verbosity=2)
