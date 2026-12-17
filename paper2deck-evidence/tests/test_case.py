"""Case-level tests use only the synthetic interface fixture and temporary files."""
from pathlib import Path
import tempfile
import unittest
import sys
from types import SimpleNamespace

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'scripts'))
import run, sources, evidence, workflow


class Case(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir=Path(td.name)
        self.root=BASE/'examples'
        self.p=run.load(self.root/'plan.json')
        self.case=run.load(self.root/'case.json')
        self.docs={'P':sources.extract(self.root/'paper.md',self.dir)}

    def info(self):
        qa,index,_=evidence.evaluate(self.p,self.docs,self.root)
        coverage=workflow.budget(self.p,self.case,self.docs,index,qa)
        return qa,coverage

    def test_budget_source_and_coverage(self):
        qa,c=self.info()
        self.assertEqual((qa['verified_marks'],len(c['requirements']),c['planned_seconds']),(4,5,120))
        self.assertTrue(all(it['linked'] for it in c['requirements']))
        self.assertFalse(qa['errors'])
        self.case['constraints']={'max_seconds':90,'exact_slides':3}
        self.p['constraints']['required_sources']=['missing']
        self.p['requirements'][0]['field']='notes'
        errors=' '.join(self.info()[0]['errors'])
        for item in ('case.constraints.max_seconds','case.constraints.exact_slides','missing','Unmet requirement'):
            self.assertIn(item,errors)

    def test_marks_and_axis(self):
        s=self.p['slides'][2]
        s['table'][1][1],s['table'][1][2]=s['table'][1][2],s['table'][1][1]
        self.assertEqual(self.info()[0]['verified_marks'],2)
        s.pop('table')
        s['chart']=dict(type="bar",unit="ms",categories=['预排序','乱序'],
                        series=[dict(name="扫描",values=[18,39])])
        s['marks']=[dict(series_point=[0,1],value="39",evidence="B",fragment="扫描 39 ms")]
        s['bindings']={k:v for k,v in s['bindings'].items() if not k.startswith('table.')}
        s['bindings']['chart.0']=['A','B']
        self.p['requirements']=[]
        self.assertEqual(self.info()[0]['verified_marks'],1)
        s['chart']['series'][0]['values'][1]=18
        self.assertTrue(any('expected 39' in e for e in self.info()[0]['errors']))

    def test_object_contract_optional_and_wrong_type(self):
        issues=[]
        c={'type':'object','properties':{'case_id':{'type':'integer'},'x':{'type':'string'}},'required':['case_id']}
        d={'case_id':43}
        run.status_contract({'output_contract':c},d,{},issues)
        self.assertNotIn('x',d)
        self.assertNotIn('output_contract: fill x',issues)
        run.status_contract({'output_contract':{'fields':[{'name':'lab','type':'list'}]}},d,{'lab':'foo'},issues)
        self.assertIn('must be list',' '.join(issues))

    def test_check_refuses_changed_sources_before_writing(self):
        path=self.dir/'input.md'
        path.write_bytes((self.root/'paper.md').read_bytes())
        self.p['sources']['P']=path.name
        args=SimpleNamespace(action='build',plan=self.dir/'plan.json',case=self.root/'case.json',
            work=self.dir/'work',out=self.dir/'out',no_render=True,signoff=None)
        run.dump(args.plan,self.p)
        self.assertEqual(run.process(args),1)  # this contract requires a real export
        self.assertIn('export_artifact',' '.join(run.load(args.out/'result.json')['exceptions']))
        self.assertEqual(run.load(args.out/'result.json')['status'],'partial')
        snapshot={p.name:run.sha(p) for p in args.out.iterdir() if p.is_file()}
        path.write_text('different',encoding='utf8')
        args.action='check'
        with self.assertRaisesRegex(ValueError,'Inputs changed'):
            run.process(args)
        self.assertEqual(snapshot,{p.name:run.sha(p) for p in args.out.iterdir() if p.is_file()})
        self.assertEqual(run.verify(args.out,args.case),1)
        (args.out/'presentation.pptx').write_bytes(b'changed')
        self.assertEqual(run.verify(args.out,args.case),1)

    def test_review_needs_real_export(self):
        run.dump(self.dir/'run_report.json',{})
        run.dump(self.dir/'render_report.json',{'rendered':False})
        with self.assertRaisesRegex(ValueError,'real inspected'):
            workflow.sign_template(self.dir,self.dir/'sign.json')
        bad=self.dir/'dupe.json'
        bad.write_text('{"id":"x","id":"y"}',encoding='utf8')
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            run.load(bad)


if __name__=='__main__':
    unittest.main(verbosity=2)
