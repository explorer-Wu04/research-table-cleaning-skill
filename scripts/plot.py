"""Evidence-linked scientific plots. See SKILL.md and METHOD.md. Python 3.9+."""
import csv
import hashlib
import json
import math
import platform
import shutil
import sqlite3
import sys
import warnings
from contextlib import closing
from pathlib import Path
from statistics import fmean, stdev

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as dates
from matplotlib import font_manager
from matplotlib.text import Text
import numpy as np
import pandas as pd
import PIL
from PIL import Image, ImageOps

COLORS = ["#005889", "#B34814", "#006C52", "#803F82", "#343A47", "#866500"]
SHAPES = "o^sDXv"
STYLES = ["-", "--", "-.", ":", (0, (5, 2, 1, 2)), (0, (2, 2))]
DB = {".db", ".sqlite", ".sqlite3"}
KINDS = {"scatter", "mean", "count", "hist", "line", "corr", "box"}

def require(ok, msg):
    if not ok:
        raise ValueError(msg)

def write(path, data):
    path.write_text(json.dumps(data, allow_nan=False, indent=2, ensure_ascii=False,
                               default=lambda x: x.item()) + "\n", encoding="utf-8")

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def load(path, p):
    ext = path.suffix.lower()
    if ext in DB:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as c:
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA trusted_schema=OFF")
            sql = p["sql"]
            require(sql.lstrip().lower().startswith(("select ", "select\n", "with ")),
                    "Supply one deterministic SELECT with ORDER BY and a stable source key")
            cur = c.execute(sql)
            fields = [i[0] for i in cur.description]
            data = pd.DataFrame(cur.fetchall(), columns=fields, dtype=object)
    elif ext in (".xlsx", ".xls"):
        data = pd.read_excel(path, sheet_name=p.get("sheet", 0), header=None,
                             dtype=object, keep_default_na=False)
        fields = data.iloc[0].tolist()
        data = data.iloc[1:].reset_index(drop=True)
        data.columns = fields
    else:
        with path.open(encoding=p.get("encoding","utf-8-sig"), newline="") as f:
            rows = csv.reader(f, delimiter=p.get("sep", "\t" if ext==".tsv" else ","), strict=True)
            fields = next(rows)
            body = []
            for i, row in enumerate(rows, 1):
                require(len(row)==len(fields), f"ragged record {i}: {len(row)} fields")
                body.append(row)
        data = pd.DataFrame(body, columns=fields)
    fields = list(map(str, fields))
    require(len(set(fields))==len(fields) and all(s.strip() for s in fields),
            "Empty/duplicate column names")
    require(not data.empty and "_record" not in fields, "Empty input or reserved _record")
    data.columns = fields
    return data

def clean(raw, p, out):
    d = raw.copy()
    d.index = np.arange(1,len(d)+1)
    d.index.name = "_record"
    dup = d.duplicated(keep=False)
    issues = []
    def log(mask, col, reason):
        for i in d.index[mask]:
            issues.append([i,col,raw.at[i-1,col] if col else "",reason])
    log(dup, "", "identical row; retained")
    numeric = set(p.get("numeric",[]))
    times = p.get("dates",{})
    for v in p["plots"]:
        k = v["kind"]
        require(k in KINDS, f"Unknown kind {k}")
        if k in {"scatter","line","hist"} and v["x"] not in times:
            numeric.add(v["x"])
        if k in {"scatter","mean","line","box"}:
            numeric.add(v["y"])
        if k=="corr":
            numeric.update(v["fields"])
    needed = numeric | set(times) | set(p.get("missing",{})) | set(p.get("bounds",{}))
    needed.update(v[key] for v in p["plots"] for key in ("x","y","group") if key in v)
    require(not needed.difference(d.columns), f"Missing columns: {needed.difference(d.columns)}")
    require(not numeric.intersection(times), "Date must not be a measure")
    for col in d:
        codes = list(map(str,p.get("missing",{}).get(col,[])))
        missing = d[col].isna() | d[col].astype(str).isin([""]+codes)
        log(missing,col,"null/blank/declared code")
        s = d[col].mask(missing)
        if col in numeric:
            z = pd.to_numeric(s, errors="coerce").astype(float)
            bad = ~np.isfinite(z)
            log(bad & ~missing, col, "invalid/nonfinite; excluded for this field")
            s = z.mask(bad)
            if col in p.get("bounds",{}):
                lo, hi = p["bounds"][col]
                log(s.notna() & ~s.between(lo,hi), col, "outside dictionary range; retained for review")
            q1,q3 = s.quantile([.25,.75])
            if q3>q1:
                log(s.notna() & ~s.between(q1-1.5*(q3-q1),q3+1.5*(q3-q1)), col,
                    "1.5 IQR screen only; retained")
        elif col in times:
            s = pd.to_datetime(s,format=times[col],errors="coerce")
            log(s.isna() & ~missing,col,"invalid date")
        d[col] = s
    d.to_csv(out/"clean.csv")
    pd.DataFrame(issues, columns=["_record","field","original","reason"]).to_csv(out/"issues.csv",index=False)
    return d, {"rows":len(d),"duplicate_members":int(dup.sum()),"events":len(issues),
               "nulls_after":d.isna().sum().to_dict()}

def plot(d, p, v, root):
    k = v["kind"]
    x,y,g = (v.get(i) for i in ("x","y","group"))
    require(not g or k in ("line","scatter"), "Facet separate figures for this grouping")
    labels = p.get("labels",{})
    def label(f):
        unit = p.get("units",{}).get(f)
        return labels.get(f,f) + (" ("+unit+")" if unit and unit!="1" else "")
    cols = v["fields"] if k=="corr" else [f for f in (x,y,g) if f]
    require(len(set(cols))==len(cols), "Duplicate roles")
    good = d.dropna(subset=cols)
    require(len(good)>0, "No complete observations")
    width,height = v.get("mm",p.get("mm",[150,96]))
    dpi = int(p.get("dpi",400))
    require(300<=dpi<=1200 and 60<=width<=350 and 45<=height<=350, "Check mm or dpi")
    fig,ax = plt.subplots(figsize=(width/25.4,height/25.4),layout="constrained")
    ax.set_axisbelow(True)
    ax.grid(axis="y",lw=.5,color="#DBE3E8")
    ax.spines[["right","top"]].set_visible(False)
    ax.tick_params(length=3)
    ax.set_title(v["title"],loc="left",pad=10,weight="bold")
    marks,stats,notes = [],[],[]
    def record(a, **kv):
        marks.append(dict(records=[int(i) for i in a.index],**kv))
    def describe(a, name, f):
        s = a[f].astype(float)
        stat = dict(series=name,field=f,n=len(s),mean=fmean(s),median=s.median(),
                    sd=stdev(s) if len(s)>1 else None,minimum=s.min(),maximum=s.max())
        stats.append(stat)
        return stat
    def check(a,b):
        np.testing.assert_allclose(a,b,rtol=1e-10,atol=1e-12,equal_nan=True)
    xlabel,ylabel = label(x) if x else "",label(y) if y else ""
    n = len(good)
    legend = []
    if k in ("scatter","line"):
        isdate = x in p.get("dates",{})
        base = d.dropna(subset=[x]+([g] if g else [])) if k=="line" else good
        names = list(pd.unique(base[g])) if g else ["All"]
        require(len(names)<=6,"More than six series: split by facet with shared limits")
        for i,name in enumerate(names):
            a = base[base[g]==name] if g else base
            if k=="line":
                require(not a[x].duplicated().any(),"Ambiguous trajectory: repeated x; group or aggregate explicitly")
                a = a.sort_values(x)
            valid = a.dropna(subset=[y])
            require(len(valid)>0, f"No valid y in {name}")
            xx = dates.date2num(a[x].to_numpy()) if isdate else a[x].to_numpy(float)
            yy = a[y].to_numpy(float)
            series = f"{labels.get(str(name),str(name))}  (n={len(valid)})"
            if k=="line":
                artist, = ax.plot(xx,yy,marker=SHAPES[i],ms=4,color=COLORS[i],
                                  ls=STYLES[i],lw=1.2,label=series)
                check(artist.get_xydata(),np.column_stack([xx,yy]))
            else:
                artist = ax.scatter(xx,yy,marker=SHAPES[i],s=20,color=COLORS[i],
                                    alpha=.8,linewidths=.35,edgecolors="white",label=series)
                check(artist.get_offsets(),np.column_stack([xx,yy]))
            describe(valid,str(name),y)
            for idx,xv,yv in zip(a.index, xx, yy):
                marks.append(dict(records=[int(idx)],series=str(name),x=xv,
                                  y=yv if np.isfinite(yv) else None))
            legend.append(dict(name=series,color=COLORS[i],marker=SHAPES[i]))
        if g:
            lg = ax.legend(title=label(g),frameon=False,loc="center left",bbox_to_anchor=(1,.5))
            require([t.get_text() for t in lg.get_texts()]==[m["name"] for m in legend],"Legend mismatch")
        if isdate:
            loc = dates.AutoDateLocator(minticks=3,maxticks=6)
            ax.xaxis.set_major_locator(loc)
            ax.xaxis.set_major_formatter(dates.ConciseDateFormatter(loc))
            notes.append("x in ledger = Matplotlib date days from "+dates.get_epoch())
        notes.append("Raw observations; coincident marks may overlap." if k=="scatter" else
                     "Ordered observations; null y breaks the line. Check absent time slots separately.")
    elif k in ("mean","box","count"):
        require(k!="count" or not y,"Count needs x only")
        groups = list(pd.unique(good[x]))
        order = v.get("order",groups)
        require(len(order)==len(groups)<=12 and set(order)==set(groups),"Verify order or split categories")
        names = []
        for i,name in enumerate(order):
            a = good.loc[good[x]==name]
            names.append(labels.get(str(name),str(name))+f"\nn={len(a)}")
            if k=="count":
                bar = ax.bar(i,len(a),width=.62,color=COLORS[0])[0]
                check(bar.get_height(),len(a))
                record(a,category=name,count=len(a))
                stats.append(dict(series=name,n=len(a)))
                ylabel="Count"
                ax.set_ylim(bottom=0)
                ax.yaxis.set_major_locator(mpl.ticker.MaxNLocator(integer=True))
                continue
            st = describe(a,str(name),y)
            z = a[y].to_numpy(float)
            if k=="mean":
                e = st["sd"]
                art = ax.errorbar(i,st["mean"],yerr=e,fmt="o",color=COLORS[0],capsize=4,lw=1.4)
                check(art.lines[0].get_ydata()[0],np.mean(z))
                if e is not None:
                    check(art.lines[2][0].get_segments()[0][:,1],np.mean(z)+np.array([-1,1])*np.std(z,ddof=1))
                else:
                    notes.append(f"{name}: SD unavailable (n=1).")
                record(a,category=name,mean=st["mean"],sd=e)
            else:
                b = ax.boxplot([z],positions=[i],widths=.52,whis=1.5,patch_artist=True,
                                boxprops={"facecolor":"#CDE7F2"},medianprops={"color":"#913604","linewidth":1.8},
                                flierprops={"markersize":3})
                q1,med,q3 = np.percentile(z,[25,50,75])
                check(b["medians"][0].get_ydata(),[med,med])
                wh = [line.get_ydata()[-1] for line in b["whiskers"]]
                points = []
                if len(a)<=40:
                    offsets = np.linspace(.31,.44,len(a)) if len(a)>1 else np.array([.37])
                    px = i+offsets
                    dots = ax.scatter(px,z,color=COLORS[0],s=12,edgecolors="white",
                                      linewidths=.3,zorder=4)
                    check(dots.get_offsets(),np.column_stack([px,z]))
                    points = [dict(record=int(j),x=u,y=w) for j,u,w in zip(a.index,px,z)]
                record(a,category=name,q1=q1,median=med,q3=q3,whiskers=wh,points=points,
                       fliers=a.index[(z<wh[0])|(z>wh[1])].tolist())
        ax.set_xticks(range(len(names)),names,rotation=v.get("rotation",0))
        ax.set_xlim(-.55,len(names)-.45)
        notes.append({"mean":"Dots = group means; bars = ±1 sample SD (ddof=1), not confidence intervals.",
                      "box":"Median and quartiles; whiskers to most extreme values within 1.5 IQR; outside points shown. Side dots repeat all observations for groups of up to 40; horizontal offsets only separate marks.",
                      "count":"Bar height = record count; zero baseline."}[k])
    elif k=="hist":
        require(not y and x not in p.get("dates",{}),"Numeric x only")
        z = good[x].to_numpy(float)
        h,edges,patches = ax.hist(z,bins=v.get("bins","fd"),color=COLORS[0],edgecolor="white",lw=.6)
        require(sum(h)==n,"Histogram edges exclude records")
        ix = np.searchsorted(edges,z,side="right")-1
        ix[z==edges[-1]]=len(h)-1
        for i,bar in enumerate(patches):
            a = good.iloc[ix==i]
            check([bar.get_x(),bar.get_width(),bar.get_height()],[edges[i],edges[i+1]-edges[i],len(a)])
            record(a,left=edges[i],right=edges[i+1],count=len(a))
        describe(good,"All",x)
        ylabel="Count"
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(mpl.ticker.MaxNLocator(integer=True))
        notes.append("Counts in left-closed bins, final right edge included. Edges recorded in audit.")
    else:
        require(2<=len(cols)<=16 and n>=2,"Correlation needs 2–16 columns and ≥2 complete rows")
        require(good[cols].nunique().min()>1,"Constant column: correlation undefined")
        r = good[cols].corr(method="pearson")
        im = ax.imshow(r.to_numpy(),cmap="RdBu_r",vmin=-1,vmax=1,interpolation="nearest")
        check(im.get_array(),np.corrcoef(good[cols].to_numpy().T))
        check(im.get_clim(),[-1,1])
        ax.grid(False)
        fig.colorbar(im,ax=ax,label="Pearson r",shrink=.8,ticks=[-1,-.5,0,.5,1])
        names = [labels.get(f,f) for f in cols]
        ax.set_xticks(range(len(cols)),names,rotation=45,ha="right")
        ax.set_yticks(range(len(cols)),names)
        for i,col in enumerate(cols):
            for j,row in enumerate(cols):
                val = r.iloc[j,i]
                marks.append(dict(row=row,column=col,r=val,records="complete_records"))
                if len(cols)<=10:
                    ax.text(i,j,f"{val:.2f}",ha="center",va="center",fontsize=8,
                            color="white" if abs(val)>.62 else "#101820")
        r.to_csv(root/"correlation.csv")
        notes.append("Pearson r (unitless), listwise complete observations, fixed scale −1 to +1; descriptive only.")

    ax.set(xlabel=xlabel,ylabel=ylabel)
    for axis in ("x","y"):
        scale = v.get(axis+"scale","linear")
        require(scale in ("linear","log"),"Unknown scale")
        if scale=="log":
            field = v[axis]
            require(k in ("scatter","line") and field not in p.get("dates",{})
                    and good[field].min()>0, "Log requires strictly positive numeric coordinates")
            getattr(ax,"set_"+axis+"scale")("log",base=10)
            notes.append(axis+" axis: log10")
        if axis+"lim" in v:
            lo,hi = v[axis+"lim"]
            bounds = ax.dataLim.intervalx if axis=="x" else ax.dataLim.intervaly
            require(k!="corr" and lo<hi and lo<=bounds[0] and hi>=bounds[1],"Limits clip data")
            require(scale!="log" or lo>0,"Log limits must be positive")
            getattr(ax,"set_"+axis+"lim")(lo,hi)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    alerts = []
    def box(t):
        return t.get_window_extent(renderer)
    hidden = set()
    for ax2 in fig.axes:
        for axis in (ax2.xaxis,ax2.yaxis):
            lo,hi = sorted(axis.get_view_interval())
            for tick in axis.get_major_ticks()+axis.get_minor_ticks():
                if not lo<=tick.get_loc()<=hi:
                    hidden.update((tick.label1,tick.label2))
            ticks = [t for t in axis.get_ticklabels() if t not in hidden]
            for a,b in zip(ticks,ticks[1:]):
                if box(a).overlaps(box(b)):
                    alerts.append("Adjacent tick collision: "+a.get_text()+"/"+b.get_text())
    for t in fig.findobj(Text):
        if t not in hidden and t.get_visible() and t.get_text() and t.get_transform() is not None:
            b = box(t)
            if b.width and (b.x0<-.5 or b.y0<-.5 or b.x1>fig.bbox.x1+.5 or b.y1>fig.bbox.y1+.5):
                alerts.append("Check canvas boundary: "+t.get_text())
    fig.savefig(root/"figure.png",dpi=dpi)
    fig.savefig(root/"figure.svg",metadata={"Date":None})
    fig.savefig(root/"figure.pdf",metadata={"CreationDate":None})
    with Image.open(root/"figure.png") as im:
        im.load()
        require(all(abs(a-dpi)<.2 for a in im.info["dpi"]), "DPI mismatch")
        require(max(abs(a-b*dpi/25.4) for a,b in zip(im.size,(width,height)))<1.1,"Canvas mismatch")
        pixels = im.size
        gray = ImageOps.grayscale(im)
        require(gray.getextrema()[0]<230,"Blank raster")
        gray.thumbnail((1100,850))
        gray.save(root/"gray.png")
    pdf = (root/"figure.pdf").read_bytes()
    if b"/FontFile" not in pdf or b"/Type3" in pdf:
        alerts.append("Check PDF font embedding")
    axes = {a:dict(label=getattr(ax,"get_"+a+"label")(),scale=getattr(ax,"get_"+a+"scale")(),
                   limits=getattr(ax,"get_"+a+"lim")(),ticks=getattr(ax,"get_"+a+"ticks")().tolist(),
                   tick_text=[t.get_text() for t in getattr(ax,"get_"+a+"ticklabels")()])
            for a in ("x","y")}
    plt.close(fig)
    caption = " ".join([v["title"]+".",v["why"]," / ".join([s for s in (xlabel,ylabel) if s] or names)+".",
                       f"Complete records n={n}/{len(d)}; {len(d)-n} incomplete for these variables.",
                       *notes, "Source: "+p["source"]+".",p["policy"]])
    (root/"caption.txt").write_text(caption+"\n",encoding="utf-8")
    write(root/"audit.json",dict(plan=v,axes=axes,legend=legend,complete_records=good.index.tolist(),
          omitted=d.index.difference(good.index).tolist(),statistics=stats,marks=marks,
          export=dict(mm=[width,height],dpi=dpi,pixels=pixels),alerts=sorted(set(alerts))))
    return dict(kind=k,n=n,marks=len(marks),review=sorted(set(alerts)),stats=stats)

def run(plan, out):
    require(not out.exists() or not any(out.iterdir()),"Use a fresh output directory")
    p = json.loads(plan.read_text(encoding="utf-8-sig"))
    require(p["plots"] and p["source"] and p["policy"],"Specify plots, source and policy")
    out.mkdir(parents=True,exist_ok=True)
    source = plan.parent/p["file"]
    snapshot = out/("source"+source.suffix.lower())
    shutil.copyfile(source,snapshot)
    shutil.copyfile(__file__,out/"plot.py")
    write(out/"plan.json",dict(p,file=snapshot.name))
    report = dict(status="partial",original=p["file"],sha256=digest(snapshot),
        versions=dict(python=platform.python_version(),numpy=np.__version__,pandas=pd.__version__,
                      matplotlib=mpl.__version__,pillow=PIL.__version__,sqlite=sqlite3.sqlite_version),
        plots={},failures={})
    write(out/"run.json",report)
    raw = load(snapshot,p)
    d,report["cleaning"] = clean(raw,p,out)
    font = p.get("font","DejaVu Sans")
    font_manager.findfont(font_manager.FontProperties(family=font),fallback_to_default=False)
    mpl.rcParams.update({"font.family":font,"font.size":9,"axes.titlesize":11,"axes.labelsize":10,
        "text.color":"#192F41","axes.labelcolor":"#192F41","axes.edgecolor":"#506070",
        "pdf.fonttype":42,"svg.fonttype":"path","svg.hashsalt":"row-review","axes.unicode_minus":False,
        "savefig.facecolor":"white","text.parse_math":False})
    for i,v in enumerate(p["plots"],1):
        name = f"F{i:02}"
        root = out/name
        root.mkdir()
        try:
            with warnings.catch_warnings(record=True) as ws:
                warnings.simplefilter("always")
                result = plot(d,p,v,root)
                result["review"] += sorted({str(w.message) for w in ws})
                report["plots"][name]=result
        except Exception as exc:
            report["failures"][name] = f"{type(exc).__name__}: {exc}"
        finally:
            plt.close("all")
            write(out/"run.json",report)
    report["status"] = ("partial" if report["failures"] else
                        "review" if report["cleaning"]["events"] or
                        any(r["review"] for r in report["plots"].values()) else "rendered")
    report["files"] = {f.relative_to(out).as_posix():digest(f) for f in sorted(out.rglob("*"))
                       if f.is_file() and f.name!="run.json"}
    write(out/"run.json",report)
    print(json.dumps({k:v for k,v in report.items() if k!="files"},ensure_ascii=False,default=lambda x:x.item()))
    return int(bool(report["failures"]))

if __name__=="__main__":
    if len(sys.argv)!=3:
        sys.exit("Usage: python plot.py PLAN.json NEW_DIRECTORY")
    destination = Path(sys.argv[2])
    try:
        sys.exit(run(Path(sys.argv[1]),destination))
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        if destination.is_dir() and not (destination/"error.txt").exists() and str(exc)!="Use a fresh output directory":
            (destination/"error.txt").write_text(msg,encoding="utf-8")
        sys.exit(msg)
