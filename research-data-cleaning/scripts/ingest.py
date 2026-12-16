"""Project long/wide tables onto a lossless cell index. Input is always read-only."""
import csv
import io
import json
from pathlib import Path
from clean import require, load, digest, csv_out, unique_pairs
from storage import diagnose


def inside(root, file):
    p = Path(file)
    require(not p.is_absolute() and not p.drive and ".." not in p.parts and p.parts, "relative paths only")
    path = (root/p).resolve()
    require(path.is_relative_to(root.resolve()) and path.is_file(), f"missing or external input: {file}")
    return path


def read_rows(raw, entry):
    s = raw.decode(entry.get("encoding","utf-8-sig"),"strict")
    require(not any(c in s for c in ("\x00","\ufffd")), "check decoding")
    if "pointer" in entry:
        data=json.loads(s, object_pairs_hook=unique_pairs,parse_int=str,parse_float=str,
                        parse_constant=lambda k: require(False, "nonfinite "+k))
        for k in entry["pointer"]:
            data=data[k]
        require(isinstance(data,list) and data and all(isinstance(x,dict) for x in data),
                "pointer must select a nonempty array of row objects")
        headers=list(data[0])
        for i, row in enumerate(data):
            require(set(row)==set(headers) and all(isinstance(x,(str,bool)) or x is None for x in row.values()),
                    f"irregular or nested JSON row {i}")
            yield i,i,{k:("" if v is None else str(v)) for k,v in row.items()},[k for k,v in row.items() if v is None]
        return
    reader=csv.reader(io.StringIO(s,newline=""), delimiter=entry.get("delimiter",","),strict=True)
    header=next(reader,[])
    require(header and len(set(header))==len(header) and all(k.strip() for k in header),"empty/duplicate header")
    for i,row in enumerate(reader,2):
        require(len(row)==len(header),f"ragged input record {i}")
        yield i,reader.line_num,dict(zip(header,row)),[]


def stage(root, files, rules, dest):
    """The plan names the measurement fields. No discovery by numeric magnitude."""
    require(files and isinstance(files,list),"tables must be a non-empty list")
    index=[]
    columns=None
    source_rows=[]
    by_file={}
    used=set()
    for spec in files:
        if isinstance(spec,str):
            spec={"file":spec}
        require(not set(spec)-{"file","encoding","delimiter","pointer","columns","constants","wide"},"bad table option")
        name=Path(spec["file"]).as_posix()
        entry={"encoding":rules.get("encoding","utf-8-sig"),"delimiter":rules.get("delimiter",","),**spec}
        src=inside(root,name)
        raw=src.read_bytes()
        encoding_evidence=diagnose(raw,entry["encoding"])
        require(encoding_evidence["decodable"],f"{name}: {encoding_evidence.get('error')} {encoding_evidence.get('bad_hex')}")
        slot=json.dumps([name,entry.get("pointer")],ensure_ascii=False)
        require(slot not in used,"repeat input table "+slot)
        used.add(slot)
        block={"file":name,"sha256":digest(raw),"pointer":entry.get("pointer"),"source_rows":0,
               "cells":0,"encoding":entry["encoding"],"delimiter":entry["delimiter"],
               "storage":encoding_evidence}
        by_file[slot]=block
        for rec,line,record,null_keys in read_rows(raw,entry):
            block["source_rows"]+=1
            row_no=len(source_rows)
            source_rows.append(dict(raw=record,file=name,record=rec,line_end=line,null_keys=null_keys,
                                    pointer=entry.get("pointer")))
            wide=entry.get("wide")
            require(wide is None or isinstance(wide,list) and wide and "columns" in entry,
                    "wide tables require columns for shared fields and a nonempty wide list")
            mappings=entry.get("columns",{k:k for k in record})
            require(set(mappings.values())<=set(record),f"{name}: unknown source columns {set(mappings.values())-set(record)}")
            constants=entry.get("constants",{})
            require(not set(mappings)&set(constants),"constant shadows input")
            require(all(isinstance(v,str) for v in constants.values()), "constants must be strings")
            shared={**{k:record[v] for k,v in mappings.items()},**constants}
            occupied=set()
            for slot_spec in wide or [None]:
                row=dict(shared)
                provenance=dict(mappings)
                if slot_spec is not None:
                    require(not set(slot_spec)-{"value","metric","unit","unit_column","fields","constants"},
                            "unknown wide option")
                    local={rules["value"]:slot_spec["value"],**slot_spec.get("fields",{})}
                    fixed={rules["metric"]:slot_spec["metric"],**slot_spec.get("constants",{})}
                    if "unit_column" in slot_spec:
                        local[rules["unit"]]=slot_spec["unit_column"]
                    if "unit" in slot_spec:
                        fixed[rules["unit"]]=slot_spec["unit"]
                    require(not (set(local)&set(fixed) or set(row)&(set(local)|set(fixed))),
                            "wide fields must not overwrite one another")
                    require(all(isinstance(v,str) for v in fixed.values()),"wide constants must be strings")
                    row.update({k:record[v] for k,v in local.items()})
                    provenance.update(local)
                    row.update(fixed)
                require(rules["value"] in provenance,"value must come from a real source column")
                original=provenance[rules["value"]]
                require(original not in occupied,"same input cell selected twice")
                occupied.add(original)
                if columns is None:
                    columns=list(row)
                require(set(row)==set(columns),"align all projected tables to identical fields")
                block["cells"]+=1
                index.append(dict(source_row=row_no,source_column=original,columns=provenance,projected=row,
                                  location={"file":name,"pointer":entry.get("pointer"),"record":rec,
                                            "line_end":line,"column":original}))
        require(block["source_rows"]>0,f"empty table {name}")
    csv_out(dest,columns,([x["projected"][k] for k in columns] for x in index))
    return index,source_rows,list(by_file.values())
