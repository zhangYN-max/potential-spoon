"""Illustrative semantic projection for this example contract only."""
from pathlib import Path
import json,sys
d=Path(sys.argv[1])
c=json.loads((d/'calculation.json').read_text(encoding='utf8'))
a=c['analyses'][0]
t=a['tests'][0]
result=dict(case_id=c['case_id'],status=c['status'],n=a['n'],estimate=t['estimate'],p=t['p'],
            risks=[e['code'] for e in c['risks']],source='calculation.json',
            interpretation='时长差区间跨零。样本量有限，无法排除有实际意义的差异。')
(d/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
