"""Synthetic raw tables exercise provenance, no Excel or cloud service required."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import evidence
import sources
import workflow


class TestCells(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.csv=self.root/'log.csv'
        self.csv.write_text('group,Delay (ms),Time (ms)\n"run,1",18,19\nfast,21,27\n',encoding='utf-8-sig')
        self.doc=sources.extract(self.csv,self.root)
        rows=sources.bind(self.doc,'D',1,'B2:B3',1,'A')
        self.slide=dict(id='result',title='比较',role='result',notes='解释组别与分母',
                        seconds=30,evidence=[row['id'] for row in rows],
                        chart=dict(type='bar',unit='ms',categories=['run,1','fast'],
                                   series=[dict(name='Delay',values=[18,21])]))
        self.plan=dict(case_id='cells',evidence=rows,slides=[self.slide])

    def qa(self):
        return evidence.evaluate(self.plan,{'D':self.doc},self.root)[0]

    def clean(self):
        qa=self.qa()
        self.assertFalse(qa['errors']+qa['unverified']+qa['warnings'],qa)
        self.assertEqual(qa['verified_cells'],len(self.plan['evidence']))

    def test_bind_command(self):
        output=self.root/'anchors.json'
        command=[sys.executable,'-B',str(ROOT/'scripts/sources.py'),'bind',str(self.csv),
                 '--source','D','--range','B2:B3','--header-row','1','--label-column','A',
                 '--out',str(output)]
        subprocess.run(command,check=True,capture_output=True)
        decoded=json.loads(output.read_text(encoding='utf8'))
        self.assertEqual(decoded,self.plan['evidence'])
        self.assertEqual(decoded[0]['cell_ref']['label_text'],'run,1')
        self.assertNotEqual(subprocess.run(command,capture_output=True).returncode,0)

    def test_grid_and_direction(self):
        self.clean()
        s=self.slide
        s['chart']['series'][0]['values'].reverse()
        self.assertIn('alignment',' '.join(self.qa()['unverified']))

    def test_ready_to_merge(self):
        records=sources.bind(self.doc,'D',1,'B2:C3',1,'A')
        for visual in ('column','bar','line','table'):
            with self.subTest(visual=visual):
                frag=sources.native_fragment(self.doc,records,visual)
                s=dict(id='s',role='result',title='比较',seconds=30,notes='核对基线',**frag['slide'])
                p=dict(case_id='native',evidence=frag['evidence'],slides=[s])
                qa,index,_=evidence.evaluate(p,{'D':self.doc},self.root)
                workflow.check_marks([s],index,qa)
                self.assertFalse(qa['errors']+qa['unverified'],qa)
                self.assertEqual(qa['verified_marks'],4)
                if visual=='table':
                    self.assertEqual(s['table'][2],['fast','21','27'])
                else:
                    self.assertEqual(s['chart']['series'][1]['values'],[19,27])
        self.doc['sheets'][0]['cells']['C1']='Time (s)'
        mixed=sources.bind(self.doc,'D',1,'B2:C3',1,'A')
        with self.assertRaisesRegex(ValueError,'mixed units'):
            sources.native_fragment(self.doc,mixed,'bar')
        self.doc['sheets'][0]['cells']['A2']='=2+2'
        labels=sources.bind(self.doc,'D',1,'B2:B3',1,'A')
        with self.assertRaisesRegex(ValueError,'formula-like labels'):
            sources.native_fragment(self.doc,labels,'bar')

    def test_unit_errors(self):
        s=self.slide
        s['chart']['unit']='s'
        self.assertIn('18s',' '.join(self.qa()['unverified']))
        s.pop('chart')
        s['table']=[['group','Delay (ms)','Time (ms)'],['run,1',18,19],['fast',21,27]]
        self.plan['evidence']=sources.bind(self.doc,'D',1,'B2:C3',1,'A')
        s['evidence']=[e['id'] for e in self.plan['evidence']]
        self.clean()
        s['table'][1][1:]=[19,18]
        self.assertIn('alignment',' '.join(self.qa()['unverified']))

    def test_cell_tamper(self):
        ref=copy.deepcopy(self.plan['evidence'][0])
        for key,value in [('sheet','t'),('header','C1'),('address','C2'),('label','A3'),
                          ('header_text','Delay (s)'),('label_text','fast')]:
            with self.subTest(key=key):
                item=copy.deepcopy(ref)
                item['cell_ref'][key]=value
                self.plan['evidence'][0]=item
                self.assertIn('cell_ref',' '.join(self.qa()['errors']))
        self.plan['evidence'][0]=ref
        ref['quote']='18.0'
        self.assertIn('cell mismatch',' '.join(self.qa()['errors']))

    def test_xlsx_flags_and_styles(self):
        import xlsxwriter
        path=self.root/'study.xlsx'
        with xlsxwriter.Workbook(str(path)) as book:
            book.add_worksheet('Readme').write('A1','units')
            tab=book.add_worksheet('测量')
            tab.write_row('A1',['group','accuracy','raw','display'])
            fmt=book.add_format({'num_format':'0.00%'})
            tab.write_row('A2',['run,1',0.405])
            tab.write('B2',0.405,fmt)
            tab.write('C2','=2+3')
            tab.write('D2',0.12345,fmt)
        self.doc=sources.extract(path,self.root)
        self.assertEqual(self.doc['status'],'partial',self.doc)
        self.assertIn('C2',self.doc['sheets'][1]['flags'])
        self.assertIn('B2=0.405',self.doc['pages'][1])
        with self.assertRaisesRegex(ValueError,'formula'):
            sources.bind(self.doc,'D',2,'C2',1,'A')
        self.slide.pop('chart')
        self.plan['evidence']=sources.bind(self.doc,'D',2,'B2',1,'A')
        self.slide.update(points=['观察值 40.50%'],evidence=['D_p2_B2'])
        qa=self.qa()
        self.assertFalse(qa['errors']+qa['unverified'],qa)
        self.slide['points']=['观察值 0.405%']
        self.assertIn('check quantity',' '.join(self.qa()['unverified']))
        self.plan['evidence']=sources.bind(self.doc,'D',2,'D2',1,'A')
        self.slide.update(points=['观察值 12.35%'],evidence=['D_p2_D2'])
        self.assertIn('rounds',' '.join(self.qa()['unverified']))

    def test_tsv_precision_and_formula_inputs(self):
        path=self.root/'study.tsv'
        path.write_text('group\tDelay (ms)\nX\t-1.10\nY\t-1.20\n',encoding='utf8')
        self.doc=sources.extract(path,self.root)
        self.plan['evidence']=sources.bind(self.doc,'D',1,'B2:B3',1,'A')
        self.slide.pop('chart')
        self.slide.update(points=['变化 -0.10 ms'],derivations=[dict(field='points.0',op='difference',
                          baseline=dict(evidence='D_p1_B2',value='-1.10 ms'),
                          comparison=dict(evidence='D_p1_B3',value='-1.20 ms'),result='-0.10 ms')])
        self.clean()
        self.assertEqual(self.qa()['verified_derivations'],1)
        self.slide['derivations'][0]['baseline']['value']='-1.1 ms'
        self.assertIn('absent',' '.join(self.qa()['errors']))

    def test_empty_ranges_and_headers(self):
        for area in ('B1:A2','0','B2:C5','XFE1','B2:B3:B4'):
            with self.assertRaises(ValueError):
                sources.bind(self.doc,'D',1,area)
        self.assertEqual(sources.address_parts('AA22'),(27,22))


if __name__=='__main__':
    unittest.main()
