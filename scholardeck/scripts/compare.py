"""Pair two local outputs using input hashes; never extrapolate to platform scores."""
from pathlib import Path
from collections import Counter
import json,sys
from intake import read

def compare(a,b):
    def collect(d):
        result=read(d/'result.json')
        m=read(d/'manifest.json')
        issues=read(d/'quality_report.json')['issues']
        return dict(case_id=m['case_id'],inputs={k:v['sha256'] for k,v in m['sources'].items()},
                    engine=m.get('engine'),versions=m.get('versions'),environment=m['environment'],
                    constraints=result['constraints'],findings=Counter(i['code'] for i in issues),
                    pages=sorted({i['page'] for i in issues if i['page']}),
                    metrics=result['metrics'],status=result['status'])
    left,right=collect(Path(a)),collect(Path(b))
    differs=[k for k in ('case_id','inputs','constraints','engine','versions','environment') if left[k]!=right[k]]
    if not left['engine'] or not right['engine']:differs.append('no_export')
    keys=['inherited_pages','placeholder_pages','unverified_quantities','binding_coverage','evidence_coverage',
          'checked_cells','pdf_pages','elapsed_seconds','repair_passes']
    return dict(same_recorded_conditions=not differs,differences=differs,
                before=dict(findings=left['findings'],flagged_pages=left['pages'],status=left['status']),
                after=dict(findings=right['findings'],flagged_pages=right['pages'],status=right['status']),
                measurements={k:[left['metrics'].get(k),right['metrics'].get(k)] for k in keys},
                limits='Runtime excludes agent planning. Same recorded conditions do not establish identical intent or causal gain.')
if __name__=='__main__':
    print(json.dumps(compare(*sys.argv[1:]),indent=2,ensure_ascii=True))
