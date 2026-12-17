"""Controlled comparison on the very same rendered figures. No benchmark or agent scores."""
import io
import sys
import time
from pathlib import Path
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from draw import plt, horizontal_groups, coordinates, matrix, style, PALETTE
from checks import Audit
from PIL import Image
import pandas as pd
import numpy as np


def trial(which):
    style("DejaVu Sans")
    audit = Audit()
    fig, ax = plt.subplots(figsize=(4,3))
    table = pd.DataFrame(dict(g=["A","A","B","B"], x=[1,2,1,2], y=[1.,5.,5.,9.], __svrow=[1,2,3,4]))
    groups = dict(list((k,v) for k,v in table.groupby("g")))
    f = dict(group="g", x="x", y="y", kind="bar", error="sd")
    colors = dict(zip(groups,PALETTE))
    if which == "color_range":
        matrix(ax,table,dict(f,kind="heatmap",row="g"),audit,"A",{},[1,9])
        ax.images[0].set_clim(2,8)
    elif which in ("swapped_legend","point","series_color","line_order"):
        f["kind"]="line" if which=="line_order" else "scatter"
        coordinates(ax,groups,f,audit,"A",[],colors,dict(A="o",B="s"),None)
        if which=="swapped_legend":
            first, second = ax.get_legend().get_texts()
            old = first.get_text()
            first.set_text(second.get_text())
            second.set_text(old)
        elif which=="point":
            ax.collections[0].set_offsets([[1,1],[2,6]])
        elif which=="series_color":
            ax.collections[0].set_facecolor("#777777")
        else:
            ax.lines[0].set_xdata([2,1])
    else:
        horizontal_groups(ax,groups,f,audit,"A",[],colors)
        if which=="wrong_bar":
            ax.patches[0].set_height(3.5)
        elif which=="sem_as_sd":
            segment = ax.collections[0].get_segments()[0]
            segment[:,1] = 3+(segment[:,1]-3)/np.sqrt(2)
            ax.collections[0].set_segments([segment])
        elif which=="wrong_n":
            ax.set_xticks([0,1],["A\n(n=3)","B\n(n=2)"])
    buf=io.BytesIO()
    fig.savefig(buf,format="png",dpi=300)
    buf.seek(0)
    with Image.open(buf) as image:
        image.load()
        base = image.size == (1200,900) and abs(image.info["dpi"][0]-300)<1 and image.convert("L").getextrema()[0]<255
    start=time.perf_counter()
    failures=[probe["check"] for probe in audit.check() if probe["status"]=="FAIL"]
    elapsed=time.perf_counter()-start
    plt.close(fig)
    return {"change":which,"png_spec_ok":base,"probe_failures":failures,"probe_ms":round(elapsed*1000,3)}


if __name__=="__main__":
    trials=[trial(k) for k in ("unchanged","wrong_bar","sem_as_sd","wrong_n","swapped_legend","point",
                              "series_color","line_order","color_range")]
    print(json.dumps(trials,indent=2))
    assert all(t["png_spec_ok"] for t in trials)
    assert not trials[0]["probe_failures"]
    assert all(t["probe_failures"] for t in trials[1:])
