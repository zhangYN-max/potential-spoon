"""Run from a completed delivery, targeting a fresh directory."""
from pathlib import Path
import sys
import tempfile

if __name__=="__main__":
    here=Path(__file__).resolve().parent
    sys.dont_write_bytecode=True
    sys.path.insert(0,str(here/"viz"/"reproduce"))
    from case import local, read, sha
    from main import deliver
    if len(sys.argv)!=2:
        sys.exit("python replay.py FRESH_OUTPUT")
    for name,digest in read(here/"input_hashes.json").items():
        if sha(local(here/"inputs",name))!=digest:
            sys.exit("Input hash mismatch "+name)
    with tempfile.TemporaryDirectory() as work:
        if (here/"draft_notes.json").exists():
            sys.exit("Unresolved draft. Confirm the input selection and plan before replay.")
        result=deliver(here/"inputs",work,sys.argv[1],read(here/"plan.json"))
    print(result)
    sys.exit(2 if result["issues"] else 0)
