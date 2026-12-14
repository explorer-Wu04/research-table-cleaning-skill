"""Inspect evidence or check result shape and hashes. Standard library only."""
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

def read(p):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj)!=len(pairs):
            raise ValueError(f"Duplicate key in {p}")
        return obj
    def invalid(v):
        raise ValueError(f"Nonfinite number {v} in {p}")
    return json.loads(p.read_text(encoding="utf-8-sig"),object_pairs_hook=unique,parse_constant=invalid)

def inventory(folder):
    for f in sorted(folder.rglob("*")):
        if not f.is_file() or f.is_symlink():
            continue
        print(f.relative_to(folder),f.stat().st_size,"bytes")
        try:
            if f.suffix.lower() in (".db",".sqlite",".sqlite3"):
                with closing(sqlite3.connect(f.resolve().as_uri()+"?mode=ro",uri=True)) as c:
                    c.execute("PRAGMA query_only=ON")
                    c.execute("PRAGMA trusted_schema=OFF")
                    for name,ddl in c.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"):
                        print(ddl)
                        if not ddl or "VIRTUAL TABLE" in ddl.upper():
                            continue
                        table = '"'+name.replace('"','""')+'"'
                        print("n =",c.execute("SELECT count(*) FROM "+table).fetchone()[0])
                        print("sample =",c.execute("SELECT * FROM "+table+" LIMIT 2").fetchall())
            elif f.suffix.lower() in (".csv",".tsv",".txt",".md",".yaml"):
                with f.open(encoding="utf-8-sig",errors="replace") as h:
                    print(h.read(500))
        except Exception as exc:
            print("Inspection failed:",exc)

def check_schema(spec,obj,at,errors):
    if not isinstance(spec,dict):
        return
    tp = spec.get("type")
    types = {"string":str,"object":dict,"array":list,"boolean":bool,"integer":int,
             "number":(float,int),"null":type(None)}
    if isinstance(tp,str) and tp in types and (
            not isinstance(obj,types[tp]) or (tp in ("number","integer") and isinstance(obj,bool))):
        errors.append(at+" type expected "+tp)
        return
    if "enum" in spec and obj not in spec["enum"]:
        errors.append(at+" not in enum")
    if isinstance(obj,dict):
        for key in spec.get("required",[]) if isinstance(spec.get("required"),list) else []:
            if isinstance(key,str) and key not in obj:
                errors.append(at+" missing "+key)
        props = spec.get("properties",{})
        if isinstance(props,dict):
            for key,val in obj.items():
                if key in props:
                    check_schema(props[key],val,at+"."+key,errors)
                elif spec.get("additionalProperties") is False:
                    errors.append(at+" unexpected "+key)
    elif isinstance(obj,list):
        for i,val in enumerate(obj):
            check_schema(spec.get("items"),val,at+f"[{i}]",errors)

def validate(case,out):
    data = read(out/"result.json")
    if not isinstance(data,dict):
        raise ValueError("result.json must be an object")
    errors = []
    if "case_id" not in case or "case_id" not in data or data["case_id"]!=case["case_id"]:
        errors.append("case_id missing or changed")
    spec = case.get("output_contract")
    fields = []
    if isinstance(spec,dict):
        check_schema(spec,data,"$",errors)
        if isinstance(spec.get("properties"),dict):
            fields = list(spec["properties"])
        else:
            for name in ("fields","required_fields","required_keys","required","keys"):
                if isinstance(spec.get(name),(dict,list)):
                    fields = list(spec[name])
                    break
            else:
                fields = list(spec)
    elif isinstance(spec,list):
        fields = spec
    expected = []
    for key in fields:
        if isinstance(key,dict):
            key = key.get("name") or key.get("field") or key.get("key")
        if isinstance(key,str):
            expected.append(key)
    print("Inferred fields (verify against original, including nested fields):",expected)
    if not expected:
        print("Manual mapping needed. No machine-readable field list recognized.")
    for k in expected:
        if k not in data:
            errors.append("Check inferred missing field "+k)
        elif data[k] in (None,"",[],{}):
            print("Review empty value and explain if legitimate:",k)
    verified = 0
    for log in out.rglob("run.json"):
        run = read(log)
        if "files" not in run:
            print("No file hashes:",log)
            continue
        for rel, sha in run["files"].items():
            f = (log.parent/rel).resolve()
            if not f.is_relative_to(out.resolve()) or not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=sha:
                errors.append("Missing or changed evidence "+rel)
            else:
                verified+=1
        if run.get("status")!="rendered":
            print("Review run:",log,run.get("status"),run.get("failures"))
    print("Artifacts matching manifest:",verified)
    for e in errors:
        print("CHECK",e)
    print("Structural checks only. Inspect content, files, status and citations manually.")
    return int(bool(errors))

if __name__=="__main__":
    if len(sys.argv) not in (2,3):
        sys.exit("python casecheck.py /input/case.json [OUTPUT_DIR]")
    path = Path(sys.argv[1])
    c = read(path)
    if len(sys.argv)==2:
        print("Keys:",list(c),"case_id:",c.get("case_id"))
        print("Contract:",json.dumps(c.get("output_contract"),ensure_ascii=False,indent=2))
        inventory(path.parent)
    else:
        sys.exit(validate(c,Path(sys.argv[2])))
