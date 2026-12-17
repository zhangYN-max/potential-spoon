"""Inject errors in a disposable copy of the illustrative plan. Do not use on real cases."""
import sys, json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from intake import read,dump
def create(folder):
    p=read(folder/'plan.json')
    p['slides'][2]['table']['rows'][1][1],p['slides'][2]['table']['rows'][2][1]='69','84'
    p['slides'][2]['table']['caption']='表 9  室内找路任务用时'
    p['slides'][2]['title']='高对比标记下，到达时间中位数少了 25 秒'
    p['slides'][4]['boxes']={'body':[48,58,864,366]}
    dest=folder/'injected.json'
    if dest.exists():raise FileExistsError(dest)
    dump(dest,p)
    return dest
if __name__=='__main__':print(create(Path(sys.argv[1])))
