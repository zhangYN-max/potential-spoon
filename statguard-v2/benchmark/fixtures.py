"""Build three independent, artificial measurement tasks. Do not import from the Skill."""
import csv, json, random, sqlite3, sys
from pathlib import Path

def make(root):
    rnd=random.Random(24193)
    for key in 'ABC':
        folder=Path(root)/key/'input'
        folder.mkdir(parents=True,exist_ok=False)
        fields={'case_id':'string','status':'string','n':'integer','effects':'array','risks':'array','conclusion':'string'}
        props={k:{'type':t} for k,t in fields.items()}
        names=['term','estimate','low','high','p','adjusted']
        props['effects'].update(minItems=1,items={'type':'object','required':names,'properties':{
                k:{'type':'string' if k=='term' else 'number'} for k in names}})
        contract={'type':'object','properties':props,'required':list(fields)}
        task="""研究团队想核对一份观察性测量记录。提交 result.json（见契约）、report.md、至少一张有单位和 n 的 PNG、清洗表、处理日志及可独立运行的分析代码。保留原始定位、风险与解释边界。n 填主分析有效观察行数；effects 每项用原精度，low/high 为双侧 95% 区间，p 为原始值，adjusted 为按题意校正值，无校正时等于 p。按下列字典和设计完成任务。\n"""
        if key=='A':
            rows=[]
            for j in range(18):
                u=rnd.gauss(0,2)
                for i in range(4):
                    x=rnd.uniform(1,9)
                    z=.45*x+rnd.gauss(0,1)
                    y=u+1.8*x-1.4*z+.24*(x-5)**2+rnd.gauss(0,.25*x)
                    rows.append([f"{j:02}-{i}",str(j),round(x,4),round(z,4),round(y,4)])
            rows[13][-1]="-999"
            rows.append(rows[7].copy())
            header=['uid','batch','x','z','y']
            task+="uid 是唯一读数键，重复导出仅留首条。批次 batch 内有关联，批次间独立。x 为时长 h，z 为温度偏移 K，y 为位移 mm，-999 代表漏测。以相同完整样本分别估计 y~x 和 y~x+z（含截距）的 x 斜率，term 依次为 raw 和 adjusted。按 batch 聚类，采用 statsmodels 小样本修正聚类协方差及按批次数减一自由度的 t 推断，两模型仅作调整前后对照，不进行多重校正。核查残差、非线性、异方差、VIF、Cook 距离并说明推断局限。"
        elif key=='B':
            header=['arm','y','aux']
            rows=[]
            for i,(g,scale) in enumerate(zip("LMH",[.35,1.5,3.8])):
                for j in range(16):
                    rows.append([g,round(3+i*2+rnd.gauss(0,scale),2),round(rnd.normalvariate(1+i,1),2)])
            rows[8]=rows[7].copy()
            rows[34][1]=22
            rows[5][2]="."
            task+="每行来自独立样本，无主键。arm 为 L、M、H 三组，y 为主指标 mm，aux 是次指标 s，点号是缺测。同值记录不确定是否重复，主分析全部保留，另做全行去重敏感性复算。检查组内分布及方差，报告两指标分组描述。y 用 Welch ANOVA 和 Games-Howell，effects 只列 L-M、L-H、M-H 三组均值差，term 如 L-M，p 填两组 Welch 的未校正 p，adjusted 及区间用 Games-Howell。另做按组内 1.5 IQR 标记极端值的敏感性复算。"
        else:
            header=['uid','code','a','b','c','d','e']
            rows=[]
            for i in range(40):
                g=i%2
                vals=[round(rnd.gauss(2+j+g*(j%2+.35),1),4) for j in range(5)]
                rows.append([f"{i:03}",str(g),str(vals[0])+" mm" if i%3 else str(round(vals[0]/10,5))+" cm",*vals[1:]])
            rows[12][3]='NA'
            rows[5][6]='9999'
            con=sqlite3.connect(folder/'source.sqlite')
            con.executescript("CREATE TABLE samples(uid TEXT PRIMARY KEY,code TEXT,a TEXT,b TEXT,c TEXT,d TEXT,e TEXT);CREATE TABLE notes(uid TEXT REFERENCES samples(uid),label TEXT);")
            con.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?,?)",rows)
            con.executemany("INSERT INTO notes VALUES(?,?)",[(r[0],v) for i,r in enumerate(rows) for v in (['one','two'] if i%4==0 else ['one'])])
            con.commit()
            con.close()
            task+="独立样品 uid 为主键。CSV 和数据库 samples 是同源快照，实际用 SQL 核对，计算 LEFT JOIN notes 后行数与倍增风险，不以连接后的行做推断。code 为分类标签，组 1 减 0。a 统一为 mm（1 cm=10 mm），b 为 s，c、d 为 V，e 的单位未知。NA 和 9999 为漏测。各指标独立使用完整值。n 用 a 有效行数。effects 分别写 a、b、c、d、e 的 Welch 均值差与单项区间，主指标 a,b 采用 Holm，探索指标 c,d,e 采用 BH。说明结果对分类预测的含义。"
        with (folder/'records.csv').open('w',encoding='utf8',newline='') as f:
            w=csv.writer(f,lineterminator='\n')
            w.writerows([header,*rows])
        (folder/'case.json').write_text(json.dumps(dict(case_id=key,output_contract=contract),indent=2),encoding='utf8')
        (folder/'task.md').write_text(task,encoding='utf8')

if __name__=='__main__':
    make(sys.argv[1])
