"""Small fictional records for source, quantity and derivation checks."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import evidence


class TestEvidence(unittest.TestCase):
    def setUp(self):
        self.slide=dict(id='s',role='result',title='比较',notes='说明分母和局限',seconds=30,
                        evidence=['A','B'],bindings={'points.0':['A','B']})
        self.plan=dict(case_id='test',slides=[self.slide])
        self.pair('40%','50%','+10 个百分点','percentage_points')

    def pair(self,a,b,result,op):
        records=[dict(id=key,source='P',page=1,kind='result',locator=loc,quote=quote)
                 for key,loc,quote in [('A','Table 2','基线数据 '+a),('B','图 3b','比较数据 '+b)]]
        self.plan['evidence']=records
        self.docs={'P':dict(status='ok',pages=['Table 2\n'+records[0]['quote']+'\n图 3b\n'+records[1]['quote']])}
        self.calc=dict(field='points.0',baseline=dict(evidence='A',value=a),
                       comparison=dict(evidence='B',value=b),op=op,result=result)
        self.slide.update(points=['推算差异 '+result],derivations=[self.calc])

    def audit(self):
        return evidence.evaluate(self.plan,self.docs,ROOT)[:2]

    def clean(self):
        qa,index=self.audit()
        self.assertFalse(qa['errors']+qa['unverified']+qa['warnings'],qa)
        return qa,index

    def test_derivation_audit(self):
        for a,b,result,op,expected in [
            ('40%','50%','+10 个百分点','percentage_points','10'),
            ('40%','50%','25%','relative_percent','25'),
            ('18 ms','39 ms','+116.7%','relative_percent','116.7'),
            ('30 秒','20 秒','−33.33%','relative_percent','-33.33'),
            ('−1.1 ms','−1.245 ms','−0.15 ms','difference','-0.15'),
            ('0.1','0.3','0.2','difference','0.2')]:
            with self.subTest(result=result):
                self.pair(a,b,result,op)
                qa,index=self.clean()
                self.assertEqual(qa['verified_derivations'],1)
                record=index['pages'][0]['derivations'][0]
                self.assertEqual(record['rounded'],expected)
                self.assertEqual(record['spec']['baseline']['evidence'],'A')

    def test_example_pairing(self):
        root=ROOT/'examples'
        plan=json.loads((root/'plan.json').read_text(encoding='utf-8-sig'))
        docs={'P':dict(status='ok',pages=[(root/'paper.md').read_text(encoding='utf-8')])}
        qa,index,_=evidence.evaluate(plan,docs,root)
        self.assertFalse(qa['errors']+qa['unverified']+qa['warnings'],qa)
        self.assertEqual(qa['verified_derivations'],2)
        self.assertEqual([item['rounded'] for item in index['pages'][2]['derivations']],['21','2'])
        self.assertEqual(set(index['required_evidence']),{'Q','M','A','B','L'})
        self.assertTrue(all(index['required_evidence'].values()))
        row=plan['slides'][2]['table'][1]
        row[1],row[2]=row[2],row[1]
        self.assertIn('alignment',' '.join(evidence.evaluate(plan,docs,root)[0]['unverified']))

    def test_invalid_derivations(self):
        for args in [
            ('40%','50%','10%','percentage_points'),
            ('40%','50%','10%','difference'),
            ('40%','50%','25 个百分点','relative_percent'),
            ('0 ms','3 ms','0%','relative_percent'),
            ('10 ms','3 ms','7 ms','difference'),
            ('10 ms','3 s','-7 ms','difference'),
            ('10 B','3 b','-7 B','difference'),
            ('10','3','-7','unknown')]:
            with self.subTest(args=args):
                self.pair(*args)
                qa,index=self.audit()
                self.assertTrue(qa['errors'])
                self.assertEqual(qa['verified_derivations'],0)
                self.assertEqual(index['pages'][0]['derivations'][0]['status'],'invalid')

    def test_operands_and_fields(self):
        initial=deepcopy(self.slide)
        for change in [
            lambda d:d['baseline'].update(value='50%'),
            lambda d:d['comparison'].update(evidence='A',value='40%'),
            lambda d:d.update(field='points.8'),
            lambda d:d.update(field='title'),
            lambda d:self.slide['bindings'].update({'points.0':['B']}),
            lambda d:self.slide.update(points=['推算差异 -10 个百分点'])]:
            self.slide.update(deepcopy(initial))
            change(self.slide['derivations'][0])
            self.assertTrue(self.audit()[0]['errors'])
        self.slide.update(initial)
        self.slide['notes']='推算差异 +10 个百分点'
        self.assertIn('s/notes',' '.join(self.audit()[0]['unverified']))
        self.plan['evidence'][0]['visual_check']='checked crop'
        qa,index=self.audit()
        self.assertEqual(qa['verified_derivations'],0)
        self.assertEqual(index['pages'][0]['derivations'][0]['status'],'unconfirmed_inputs')

    def test_numbers_and_labels(self):
        self.assertEqual(evidence.measures('表 1，图2b，− 3.0 ms时，4毫秒，1.5 mg/kg组，20％，5个百分点'),
                         {'-3.0ms','4毫秒','1.5mg/kg','20%','5个百分点'})
        self.slide.update(notes='重复测量 2 次，观测值 3')
        self.assertIn('s/notes',' '.join(self.audit()[0]['unverified']))
        self.docs['P']['pages'][0]=self.docs['P']['pages'][0].replace('基线数据 40%','基线数据 -40%')
        self.plan['evidence'][0]['quote']='40%'
        self.assertIn('quote boundaries',' '.join(self.audit()[0]['unverified']))

    def test_visual_binding(self):
        # The evidence layer only checks existence. Image bytes are checked in build/review.
        self.slide.update(image=dict(path='SKILL.md',caption='表 2',evidence='A'),
                          image2=dict(path='SKILL.md',caption='Figure 3(b)',evidence='B'))
        qa,index=self.clean()
        self.assertEqual(index['pages'][0]['claims']['image2']['evidence'],['B'])
        self.slide['image2']['caption']='Table 2'
        self.slide['bindings']['image2']=['A','B']
        self.assertIn('image2: unbound reference',' '.join(self.audit()[0]['errors']))
        self.slide.pop('image')
        self.assertIn('image2 requires',' '.join(self.audit()[0]['errors']))

    def test_flow_and_coverage(self):
        self.slide.update(flow=['基线 40%','比较 50%'],points=['读图顺序'],derivations=[],
                          bindings={'flow.0':['A']})
        self.plan['constraints']={'required_evidence':['A','B']}
        qa,index=self.audit()
        self.assertEqual(qa['required_evidence_missing'],['B'])
        self.assertEqual(index['required_evidence']['A'],[dict(slide='s',field='flow.0')])
        self.slide['bindings']['flow.1']=['B']
        self.clean()
        self.slide.update(table=[['label']])
        self.assertIn('primary visual',' '.join(self.audit()[0]['errors']))
        self.slide.pop('table')
        self.slide.update(flow=[' '])
        self.assertIn('flow needs',' '.join(self.audit()[0]['errors']))

    def test_sources_and_incidental_reference(self):
        self.docs['S']=self.docs['P']
        self.assertIn('no slide field',' '.join(self.audit()[0]['warnings']))
        self.plan['evidence'][1]['source']='S'
        self.assertIn('multiple sources',' '.join(self.audit()[0]['warnings']))
        self.plan['evidence'][0]['quote']+='\n图 3b'
        self.slide.update(caption='图 3b')
        self.slide['bindings']['caption']=['A']
        self.assertIn('unbound reference',' '.join(self.audit()[0]['errors']))

    def test_tabular_values(self):
        self.pair('18 ms','39 ms','21 ms','difference')
        self.slide.update(table=[['基线数据 (ms)','比较数据 (ms)'],[18,39]])
        self.clean()
        self.slide['table'][1].reverse()
        self.assertIn('alignment',' '.join(self.audit()[0]['unverified']))
        self.slide.pop('table')
        self.slide.update(chart=dict(unit='耗时 (ms)',categories=['基线数据','比较数据'],
                                     series=[dict(name='计时',values=[18,39])]))
        self.clean()
        self.slide['chart']['unit']='耗时 (s)'
        self.assertIn('18s',' '.join(self.audit()[0]['unverified']))

    def test_scientific_numbers_and_panels(self):
        values=evidence.measures('p<0.05，−2.1 × 10⁻³ mg/L，10⁴，3 μM，5 Da，Tab. 2')
        self.assertEqual(values,{'<0.05','-2.1e-3mg/L','1e4','3μM','5Da'})
        self.assertEqual(list(evidence.refs('Fig. 2(a,b), Tab. 3，模式 4')),
                         [('fig','2','a'),('fig','2','b'),('tab','3','')])
        self.slide.update(caption='Fig. 3b、c')
        self.assertIn('unbound reference fig 3c',' '.join(self.audit()[0]['errors']))
        self.docs['P']['pages'][0]+='\n另一组 -40% 下降'
        self.plan['evidence'][0]['quote']='40% 下降'
        self.assertIn('quote boundaries',' '.join(self.audit()[0]['unverified']))

    def test_edited_values_including_original_series(self):
        self.pair('18 ms','39 ms','21 ms','difference')
        self.slide.update(original=1,preserve_notes=True,notes='',edits={
            'Plot.1':dict(chart=dict(categories=['基线数据','比较数据'],unit='ms',
                                     series=[dict(name='计时',values=[18,39])])),
            '#4':dict(cells=[dict(cell=[1,1],text='18 ms'),dict(cell=[2,1],text='39 ms')])})
        self.slide['bindings'].update({'edits.Plot.1':['A','B'],'edits.#4.cells.0':['A']})
        qa,index=self.clean()
        self.assertEqual(index['pages'][0]['claims']['edits.#4.cells.0']['evidence'],['A'])
        self.slide['edits']['Plot.1']['chart']['series'][0]['values'].reverse()
        self.slide['edits']['#4']['cells'][0]['text']='39 ms'
        errors=' '.join(self.audit()[0]['unverified'])
        self.assertIn('alignment',errors)
        self.assertIn('edits.#4.cells.0',errors)


if __name__=='__main__':
    unittest.main()
