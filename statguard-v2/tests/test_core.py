import sys,unittest,tempfile,sqlite3,copy,io,contextlib,subprocess,shutil,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from scipy import stats as st
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import data,database,design,effects,inference,figures,categorical,regression,contract,pipeline,audit,sensitivity
from evidence import read,save,digest,inside
from data import Stop

def rng():return np.random.default_rng(1703)
def col(**extra):return dict(type='numeric',unit='mm',basis='definition',**extra)
def clean(seq,meta=None):
    r=[]
    d,f,log=data.clean(pd.DataFrame(dict(x=seq)),dict(fields=dict(x=meta or col())),r)
    return d.x,f,log,r

class Fields(unittest.TestCase):
    def table(self,s,spec=None,encoding='utf8'):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'f.txt'
            f.write_text(s,encoding=encoding)
            return data.read_table(f,spec or {})
    def test_headerless(self):
        d,m=self.table('A,1\nB,2\nC,3')
        self.assertFalse(m['header'])
        self.assertEqual(d.iloc[0].tolist(),['A','1'])
    def test_delimiter_encoding(self):
        d,m=self.table('日期\t值\n甲\t1\n乙\t2',encoding='gb18030')
        self.assertEqual((m['sep'],len(d),d.columns[1]),('\t',2,'值'))
    def test_explicit_header(self):
        self.assertEqual(len(self.table('key|flag\na|y\nb|n',dict(header=True))[0]),2)
    def test_ragged(self):
        with self.assertRaises(Stop):self.table('a,b\n1,2,3',dict(sep=','))
    def test_duplicate_names(self):
        with self.assertRaises(Stop):self.table('a,a\n1,2',dict(header=True))
    def test_hidden(self):
        v,f,l,r=clean(['-999','9999','NA','.','<LOD','0'])
        self.assertEqual((sum(v.isna()),v.iloc[-1],f['blocked_fields']),(5,0,['x']))
        self.assertEqual({e['code'] for e in r},{'sentinel','censor'})
    def test_confirmed_missing(self):
        v,f,l,r=clean(['NA','9999','0'],col(missing=['NA'],valid_tokens=['9999']))
        self.assertEqual((f['blocked_fields'],v.iloc[1],len(l)),([],9999,1))
    def test_thousands_units(self):
        v,f,l,r=clean(['1,200 mm','2 cm','3'],col(scale={'cm':10},thousands=','))
        self.assertEqual(v.tolist(),[1200,20,3])
        self.assertEqual(len(l),2)
    def test_unit_unconfirmed(self):
        self.assertIn('x',clean(['1 mm','1 cm'])[1]['blocked_fields'])
    def test_unknown(self):
        v,f,l,r=clean(['2.1'],{'type':'numeric'})
        self.assertTrue(r[0]['question'] and v.iloc[0]==2.1)
    def test_coding(self):
        self.assertEqual(clean(['0','1'],dict(type='numeric',unit='1'))[1]['blocked_fields'],['x'])
    def test_date(self):
        v,_,_,r=clean(['2020-02-29','2019-02-29'],dict(type='date',format='%Y-%m-%d'))
        self.assertEqual(v.isna().tolist(),[False,True])
    def test_conflict(self):
        r=[]
        d,f,l=data.clean(pd.DataFrame(dict(i=['a','a','b','b','b',None],x=['1','1','3','4','4','9'])),
              dict(key=['i'],fields=dict(i=dict(type='id'),x=col())),r)
        self.assertEqual((d.index.tolist(),f['excluded'],len(l)),([1],5,6))
    def test_unkeyed(self):
        v,f,l,r=clean(['1','1','2'])
        self.assertEqual((len(v),f['unkeyed_repeats']),(3,[2]))
    def test_repeated_unit(self):
        d=pd.DataFrame(dict(i=['a','a'],x=[1,2],g=['L','H']))
        with self.assertRaisesRegex(Stop,'Repeated unit'):
            design.prepare(d,dict(kind='independent',unit_id='i',basis='x',y='x',group='g'),
                dict(x=col(),i=dict(type='id'),g=dict(type='category')),dict(blocked_fields=[]),[])
    def test_safe_path(self):
        with self.assertRaises(ValueError):inside(ROOT,'../x')
    def test_inspect_inventory(self):
        from inspect_case import inspect
        with tempfile.TemporaryDirectory() as t:
            w=Path(t)
            args=SimpleNamespace(input=ROOT/'examples',case=ROOT/'examples/case.json',source='records.csv',work=w,auto_plan=True)
            with contextlib.redirect_stdout(io.StringIO()):inspect(args)
            view=read(w/'inventory.json')['records.csv']
            self.assertNotIn('issue',view)
            self.assertEqual((view['views'][0]['same_values'],view['views'][0]['rows']),(2,12))
            self.assertEqual(read(w/'analysis_plan.json')['plan_status'],'DRAFT')
            self.assertTrue((w/'field_profile.csv').stat().st_size>50)
    def test_repeat_parallel(self):
        d=pd.DataFrame(dict(g=list('aaaabbbb'),x=list('11232458')))
        events=[]
        plan=dict(fields=dict(g=dict(type='category'),x=col()),alpha=.05,reps=250)
        f,flow,_=data.clean(d,plan,events)
        a=dict(kind='independent',group='g',y='x',basis='by row')
        ff,groups=design.prepare(f,a,plan['fields'],flow,events)
        r=inference.compute(ff,groups,a,.05,250,rng())
        alt=sensitivity.alternatives(f,ff,groups,a,r,plan,flow,17,events)
        self.assertEqual((r['n'],alt['deduplicate']['n']),(8,7))
        self.assertTrue(r['tests'] and alt['deduplicate']['tests'])
    def test_ordinal(self):
        f=pd.DataFrame(dict(g=list('aaaabbbb'),y=list('hhmllmhl')))
        a=dict(kind='independent',group='g',y='y',basis='by row',estimand='rank')
        ff,groups=design.prepare(f,a,dict(g=dict(type='category'),y=dict(type='ordinal',levels=list('lmh'))),dict(blocked_fields=[]),[])
        t=inference.compute(ff,groups,a,.05,250,rng())['tests'][0]
        self.assertTrue(t['effect']=='Cliff delta' and 'hl' not in t)

class DB(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.db=Path(t.name)/'example.sqlite'
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            c.executescript((ROOT/'tests/tables.sql').read_text())
    def test_join(self):
        j=database.inspect_db(self.db)['joins'][0]
        self.assertEqual([j[k] for k in ('pre','post','python_rows','extra','unmatched_nonnull')],[3,4,4,1,1])
    def test_readonly(self):
        with self.assertRaises(ValueError):database.fetch(self.db,dict(query='DELETE FROM m'))
        self.assertEqual(len(database.fetch(self.db,dict(table='m'))[0]),3)
    def test_bag_and_ids(self):
        f,_=database.fetch(self.db,dict(table='m'))
        check=lambda v:database.reconcile(f,v,dict(k='k',value='value'),['value'])['matches']
        self.assertTrue(check(f.iloc[::-1].astype(str)))
        self.assertFalse(check(pd.concat([f,f.iloc[:1]])))
        self.assertFalse(check(f.assign(k=['1','2','3'])))
    def test_sql_failure(self):
        with self.assertRaises(ValueError):database.fetch(self.db,dict(table='other'))

class Stats(unittest.TestCase):
    def setUp(self):
        gen=rng()
        self.xs=[gen.normal(i,1+i,size=12+i) for i in range(3)]
        self.x,self.y,self.z=self.xs
    def compare(self,xs=None,method='welch',paired=False):
        xs=xs or self.xs
        return inference.compare(xs,list('abc')[:len(xs)],dict(pairwise=True),paired,method,rng(),.05,350)
    def test_welch(self):
        t=self.compare(self.xs[:2])[0]
        ref=st.ttest_ind(self.x,self.y,equal_var=False)
        np.testing.assert_allclose([t['statistic'],t['df'],*t['ci']],[ref.statistic,ref.df,*ref.confidence_interval()])
        self.assertTrue(t['hedges_ci'])
    def test_games(self):
        a,b,*_=self.compare()
        self.assertEqual((a['method'],b['method']),('Welch ANOVA','Games-Howell'))
        self.assertGreater(b['simultaneous_p'],b['p'])
        self.assertAlmostEqual(b['p'],st.ttest_ind(self.x,self.y,equal_var=False).pvalue)
    def test_pooled(self):
        t=self.compare(method='pooled')
        self.assertEqual((t[0]['effect'],t[1]['method']),('omega squared','Tukey-Kramer'))
        self.assertTrue(t[0]['ci'])
    def test_rank(self):
        t=self.compare(method='rank')
        self.assertAlmostEqual(t[0]['statistic'],st.kruskal(*self.xs).statistic)
        self.assertEqual(t[1]['method'],'Dunn')
        self.assertAlmostEqual(t[1]['hl'],np.median(self.x[:,None]-self.y))
        self.assertTrue(t[0]['ci'] and t[1]['hl_ci'])
    def test_cliff_ties(self):
        x,y=np.array([1,2,2]),np.array([1,2,3])
        self.assertAlmostEqual(effects.delta(x,y),np.sign(x[:,None]-y).mean())
    def test_paired(self):
        t=self.compare([self.x,self.y[:12]],'paired_t',True)[0]
        self.assertAlmostEqual(t['p'],st.ttest_rel(self.x,self.y[:12]).pvalue)
        self.assertAlmostEqual(t['cohen_dz'],t['statistic']/np.sqrt(12))
    def test_signed(self):
        t=self.compare([x[:12] for x in self.xs],'rank',True)
        self.assertEqual((t[0]['method'],t[1]['effect']),('Friedman','matched rank-biserial'))
        self.assertTrue(t[1]['ci'])
    def test_zero(self):
        with self.assertRaises(Stop):self.compare([np.ones(4),np.arange(6)])
    def test_small(self):
        with self.assertRaises(Stop):self.compare([np.ones(1),np.arange(6)])
    def test_large(self):
        self.assertTrue(effects.shape(rng().normal(size=301))['large_n'])
        self.assertIn('skew',effects.shape(rng().normal(size=5001)))
    def test_outlier(self):
        self.assertEqual(effects.outliers(np.array([1,2,3,4,40]),'iqr')[0].tolist(),[False]*4+[True])
    def test_holm(self):
        for method,exp in [('holm',[.03,.04,.04]),('bh',[.03,.03,.04])]:
            batch=[dict(p=x) for x in [.01,.02,.04]]
            effects.adjust(batch,method,.05,'P')
            np.testing.assert_allclose([v['p_adjusted'] for v in batch],exp)
    def test_cluster(self):
        d=pd.DataFrame(dict(y=self.x,x=self.y[:12],z=self.z[:12],g=np.arange(12)//3))
        a=dict(kind='ols',y='y',cluster='g',predictors=['x','z'])
        t,c=regression.model(d,a,.05)
        self.assertEqual(t[0]['df'],3)
        self.assertTrue({'cooks_D','vif','BP_p','RESET_p'}<=set(c))
        with self.assertRaises(Stop):regression.model(d.assign(z=d.x),a,.05)
    def test_corr(self):
        t=regression.correlation(pd.DataFrame(dict(x=self.x,y=self.z[:12])),'x','y','pearson',rng(),.05,300)
        self.assertAlmostEqual(t['estimate'],np.corrcoef(self.x,self.z[:12])[0,1])
    def cat(self,table):
        d=pd.DataFrame([(str(i),str(j)) for i,row in enumerate(table) for j,v in enumerate(row) for _ in range(v)],columns=['g','y'])
        return categorical.table_test(d,dict(kind='categorical',event='0',group='g',y='y'),sorted(d.g.unique()),rng(),.05,500)
    def test_fisher(self):
        t=self.cat([[1,3],[4,2]])
        self.assertEqual(t['method'],'Fisher exact')
        self.assertAlmostEqual(t['p'],st.fisher_exact(t['table'])[1])
    def test_chi(self):
        t=self.cat([[15,12,20],[24,13,21]])
        self.assertEqual(t['method'],'Pearson chi-square')
        self.assertTrue(t['cramers_ci'] is not None)
    def test_sparse(self):
        self.assertEqual(self.cat([[1,3,2],[5,7,9]])['draws'],500)
    def test_mcnemar(self):
        d=pd.DataFrame(dict(g=list('a'*5+'b'*5),y=list('1110000011'),i=list(range(5))*2))
        t=categorical.table_test(d,dict(kind='mcnemar',event='1',group='g',y='y',id='i'),['a','b'],rng(),.05,500)
        self.assertAlmostEqual(t['estimate'],1.5)
        self.assertAlmostEqual(t['p'],st.binomtest(3,5).pvalue)

class Gates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.base=Path(cls.tmp.name)
        cls.plan=read(ROOT/'examples/plan.json')
        cls.out=cls.base/'out'
        cls.out.mkdir()
        pipeline.run(cls.out,copy.deepcopy(cls.plan),ROOT/'examples')
        subprocess.check_call([sys.executable,'-B',str(ROOT/'examples/project.py'),str(cls.out)])
        cls.args=SimpleNamespace(case=ROOT/'examples/case.json',output=cls.out,strict=True)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def check(self,expected=True):
        with contextlib.redirect_stdout(io.StringIO()):code=audit.audit(self.args)
        self.assertEqual(code==0,expected,read(self.out/'audit_report.json')['errors'])
    def inject(self,name,action):
        p=self.out/name
        b=p.read_bytes()
        try:
            p.write_bytes(action(b))
            self.check(False)
        finally:p.write_bytes(b)
    def corrupt(self,**updates):
        self.inject('result.json',lambda b:json.dumps(dict(json.loads(b),**updates)).encode())
    def test_example(self):
        self.check()
        self.assertEqual(read(self.out/'result.json')['n'],10)
    def test_wrong_n(self):self.corrupt(n=1003)
    def test_reversed(self):self.corrupt(estimate=-1)
    def test_fake_p(self):self.corrupt(p=.0000000012345)
    def test_adjusted(self):self.corrupt(adjusted=.015)
    def test_bad_id(self):self.corrupt(case_id='other')
    def test_canonical_edit(self):
        self.inject('report.md',lambda b:b.replace(b'mean difference 1 ',b'mean difference 10 '))
    def test_local_isolation(self):
        plan=copy.deepcopy(self.plan)
        plan['analyses'].insert(0,dict(kind='describe',y='id'))
        plan['analyses'][1]['stop_missing']=.01
        plan['plots']=False
        dest=self.base/'limited'
        dest.mkdir()
        self.assertEqual(pipeline.run(dest,plan,ROOT/'examples'),'PARTIAL')
        c=read(dest/'calculation.json')
        self.assertEqual([v['status'] for v in c['analyses']],['SUCCESS','INSUFFICIENT_DATA'])
    def test_fake_report(self):self.inject('report.md',lambda b:b+b'\nmean = 104.73')
    def test_wrong_causal(self):self.corrupt(conclusion='关联导致改善')
    def test_prose(self):
        for text in ['p>0.05 所以无差异','结果证明有效','CI 是个体范围','原始 p 值显著']:
            self.assertTrue(audit.language(text))
        self.assertIsNone(audit.language('不能证明有效，不能认为无差异'))
    def test_tampered(self):self.inject('clean.csv',lambda b:b+b'\n')
    def test_no_file(self):self.corrupt(chart='figures/missing.png')
    def test_bad_figure(self):self.inject('figures/A01.png',lambda b:b[:40])
    def test_png(self):
        for chart in read(self.out/'calculation.json')['figures']:
            self.assertEqual(chart['pixels'],figures.validate_png(self.out/chart['path']))
            self.assertTrue(chart['unit'] and chart['n'])
    def test_contract(self):
        spec=contract.schema({'fields':[dict(name='a',type='array'),dict(name='b',type='number',required=False)]})
        self.assertFalse(contract.check({'a':[]},spec))
        for bad in [{},{'a':1},{'a':[],'b':True}]:self.assertTrue(contract.check(bad,spec))
        self.assertTrue(contract.check([],dict(type='array',minItems=1)))
    def test_partial(self):
        plan=copy.deepcopy(self.plan)
        plan.update(databases=[dict(path='absent.sqlite',table='m')])
        plan['analyses']+=[dict(kind='describe',y='absent')]
        o=self.base/'partial'
        o.mkdir()
        with patch('figures.plot',side_effect=RuntimeError('plot failed')):
            self.assertEqual(pipeline.run(o,plan,ROOT/'examples'),'PARTIAL')
        c=read(o/'calculation.json')
        self.assertTrue({'query_failure','plot','analysis_failure'}<={r['code'] for r in c['risks']})
        self.assertEqual(c['analyses'][0]['tests'][0]['estimate'],1)
    def test_replay(self):
        o=self.base/'replay'
        subprocess.check_call([sys.executable,'-B',str(self.out/'reproduce.py'),str(o)])
        self.assertEqual(digest(o/'calculation.json'),digest(self.out/'calculation.json'))
    def test_text(self):
        files=[x for x in ROOT.rglob('*') if x.is_file()]
        self.assertLessEqual(len(files),50)
        self.assertLessEqual(sum(x.stat().st_size for x in files),2_000_000)
        for x in files:
            self.assertFalse(x.is_symlink())
            self.assertIn(x.suffix.lower(),('.txt','.md','.py','.json','.jsonl','.csv','.sql'))
            self.assertLess(x.stat().st_size,500000)
            self.assertNotIn('\0',x.read_text(encoding='utf8'))
if __name__=='__main__':unittest.main()
