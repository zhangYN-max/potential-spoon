"""Offline direct comparison of the two released command paths on the same synthetic records."""
import csv,json,pathlib,tempfile,subprocess,sys,argparse
p=pathlib.Path
root=p(__file__).resolve().parents[1]
prompt=argparse.ArgumentParser(description=__doc__)
prompt.add_argument('--baseline',type=p,help='Optional trusted local first-version root')
args=prompt.parse_args()
with tempfile.TemporaryDirectory() as d:
    t=p(d)
    demo=root/'examples'
    table=t/'table.csv'
    rules=t/'rules.json'
    with table.open('w',newline='',encoding='utf8') as fp:
        w=csv.writer(fp)
        w.writerow(['id','table','arm','batch','metric','reported','unit','flag'])
        for i,(g,x,u,f) in enumerate([('a','2.20','mg/L','ok'),('b','0','mg/L','ok'),('c','ND','mg/L','ok'),
                                      ('d','-9.99E2','g/L','ok'),('e','2.20','Âµg/mL','ok'),
                                      ('f','2\u200b.20','mg/L','ok'),('g','ND','mg/L','bad'),
                                      ('h','1','mg/L','ok'),('h','1.05','mg/L','ok')],1):
            w.writerow([str(i),'T1',g,'01','mass',x,u,f])
    gold=[('observed','keep'),('observed','keep'),('not_detected','keep'),('missing','keep'),
          ('observed','keep'),('observed','keep'),('unresolved','review'),('observed','keep'),
          ('observed','exclude_duplicate')]
    for version,folder in ([('v1',args.baseline)] if args.baseline else [])+[('v2',root)]:
        cfg=json.loads((demo/'rules.json').read_text(encoding='utf8'))
        # Give both engines the known lexical variants and unit spelling.
        cfg['metrics']['mass']['markers']['-9.99E2']='missing'
        cfg['metrics']['mass']['units']['Âµg/mL']='1'
        cfg['metrics']['mass']['substitutions']={'2\u200b.20':'2.20'}
        if version=='v2':
            cfg['metrics']['mass'].update(numeric_markers={'-999':'missing'},unit_aliases={'Âµg/mL':'μg/mL'},
                    literal_repairs={'\u200b':''},duplicate_atol='0.1',duplicate_evidence='synthetic comparison')
        rules.write_text(json.dumps(cfg),encoding='utf8')
        subprocess.run([sys.executable,'-B',folder/'scripts/clean.py',table,rules,t/version],capture_output=True,check=True)
        with (t/version/'actions.csv').open(encoding='utf8') as f:
            rows=list(csv.DictReader(f))
        assert len(rows)==len(gold)
        mismatches=[(r['record'],r['state'],r['action']) for r,e in zip(rows,gold) if (r['state'],r['action'])!=e]
        print(version, len(gold)-len(mismatches),'of',len(gold),'correct; discrepancies:',mismatches)
        if version=='v2':assert not mismatches
