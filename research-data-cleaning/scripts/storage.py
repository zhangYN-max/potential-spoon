"""Read-only byte diagnostics. Coordinates are zero-based half-open byte ranges."""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import re

BOMS=[("UTF-32 LE",codecs.BOM_UTF32_LE),("UTF-32 BE",codecs.BOM_UTF32_BE),
      ("UTF-8",codecs.BOM_UTF8),("UTF-16 LE",codecs.BOM_UTF16_LE),("UTF-16 BE",codecs.BOM_UTF16_BE)]
SUSPECT=re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\ufffd\x00]|Â[°µ]|Î[¼±]|â€.|[−－，．０-９]")

def diagnose(raw,encoding):
    name=codecs.lookup(encoding).name
    info={"sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw),"codec":name,
          "bom":next((n for n,b in BOMS if raw.startswith(b)),None)}
    try:
        s=raw.decode(name,errors="strict")
    except UnicodeDecodeError as err:
        info.update(decodable=False,error=str(err),byte_range=[err.start,err.end],
                    bad_hex=raw[err.start:err.end].hex())
        return info
    codec="utf-8" if name=="utf-8-sig" else name
    skip=3 if name=="utf-8-sig" and raw.startswith(codecs.BOM_UTF8) else 0
    crlf=s.count("\r\n")
    endings={"CRLF":crlf,"LF":s.count("\n")-crlf,"CR":s.count("\r")-crlf}
    info.update(decodable=True,line_endings=endings,mixed_endings=sum(n>0 for n in endings.values())>1,
                roundtrip=(s.encode(codec)==raw[skip:]))
    exact=info["roundtrip"] and codec in ("utf-8","gb18030","gbk","ascii","iso8859-1","cp1252")
    findings=[]
    cursor=skip
    count=0
    for i,line in enumerate(re.findall(r"[^\r\n]*(?:\r\n|\r|\n|$)",s),1):
        for m in SUSPECT.finditer(line):
            count+=1
            if len(findings)>=100:
                continue
            entry=dict(line=i,char_column=m.start()+1,token=m.group(),
                       codepoints=["U+%04X"%ord(c) for c in m.group()])
            if exact:
                start=cursor+len(line[:m.start()].encode(codec))
                end=start+len(m.group().encode(codec))
                if raw[start:end]==m.group().encode(codec):
                    entry.update(byte_range=[start,end],raw_hex=raw[start:end].hex())
            findings.append(entry)
        if exact:
            cursor+=len(line.encode(codec))
    info.update(candidate_count=count,first_100_candidates=findings,
                interpretation="Candidates for inspection only. A glyph alone does not prove corruption.")
    return info


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file",type=Path)
    ap.add_argument("--encoding",default="utf-8-sig")
    args=ap.parse_args()
    report=diagnose(args.file.read_bytes(),args.encoding)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    raise SystemExit(0 if report["decodable"] else 2)
