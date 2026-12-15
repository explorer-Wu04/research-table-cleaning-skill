"""Verify composed files against a reviewed plan, and optionally inspect result.json."""
from pathlib import Path
import argparse, json, struct, hashlib, tempfile
import xml.etree.ElementTree as ET
from compose import paint, check, SVG


def load(path):
    return json.loads(path.read_text(encoding='utf-8'), parse_constant=lambda x: check(False,x))


def existing(root,name):
    path=(root/name).resolve()
    check(root.resolve() in path.parents and path.is_file() and path.stat().st_size>0,'missing or outside output: '+str(name))
    return path


def compare(plan,root,vector):
    cfg=load(plan)
    seen=set()
    with tempfile.TemporaryDirectory() as tmp:
        for i,f in enumerate(cfg['figures']):
            check(f['id'] not in seen,'duplicate figure id')
            seen.add(f['id'])
            file=existing(root,f['svg'])
            tree=ET.parse(file).getroot()
            ids=[e.get('id') for e in tree.iter() if e.get('id')]
            check(len(ids)==len(set(ids)),f'{file}: duplicate XML ids')
            if vector:
                check(not any(e.tag.split('}')[-1]=='image' for e in tree.iter()),'raster image in vector-only file')
            objects=tree.find("./{%s}g[@id='objects']"%SVG)
            check(objects is not None and len(objects)==len(f['nodes']),f'{file}: node count')
            edges=tree.find("./{%s}g[@id='connections']"%SVG)
            check(edges is not None and len(edges)==len(f['edges']),f'{file}: edge count')
            ref=dict(f,svg=str(i)+'.svg',png=None)
            paint(ref,cfg,plan.parent,Path(tmp))
            expected=ET.parse(Path(tmp)/ref['svg']).getroot()
            check(ET.tostring(tree)==ET.tostring(expected),f'{file}: changed artwork, text, edge or style')
            if f.get('png'):
                png=existing(root,f['png'])
                with png.open('rb') as stream:
                    header=stream.read(24)
                check(header[:8]==b'\x89PNG\r\n\x1a\n' and header[12:16]==b'IHDR','bad PNG')
                w,h=struct.unpack('>II',header[16:24])
                W,H=f['size']
                check(w==f.get('png_width',W) and abs(h-w*H/W)<=1,'wrong PNG dimensions')
                try:
                    from PIL import Image
                except ImportError:
                    pass
                else:
                    with Image.open(png) as im:
                        im.load()
                        check(any(a!=b for a,b in im.convert('RGBA').getextrema()),'flat image')
            print(f['id'],len(objects),'nodes',len(edges),'edges',f['direction'],'OK')
    check(seen,'no figures')
    if cfg.get('export'):
        path=existing(root,cfg['export'])
        ex=load(path)
        for key in ('style','mapping','edge_styles','figures'):
            check(cfg.get(key)==ex.get(key),'changed export '+key)
        for key,a in cfg['assets'].items():
            saved=ex['assets'][key]
            digest=hashlib.sha256((plan.parent/a['file']).read_bytes()).hexdigest()
            check(saved['sha256']==digest==hashlib.sha256((path.parent/saved['file']).read_bytes()).hexdigest(),
                  'exported asset drift: '+key)
        print('Mapping, style and asset bytes OK')


def contract(case,root,keys,files):
    c=load(case)
    r=load(existing(root,'result.json'))
    check('case_id' in c and r.get('case_id')==c['case_id'],'case_id mismatch')
    spec=c.get('output_contract',{})
    required=set(keys)
    if isinstance(spec,dict):
        for name in ('required','required_fields','required_output_fields','required_keys'):
            seq=spec.get(name)
            if isinstance(seq,list) and all(isinstance(x,str) for x in seq):
                required.update(seq)
        if 'properties' in spec and isinstance(spec['properties'],dict) and spec.get('type')=='object':
            try:
                import jsonschema
            except ImportError:
                print('jsonschema unavailable: check all types and nested fields manually')
            else:
                jsonschema.validate(r,spec)
    for k in required:
        check(k in r,'missing field '+k)
    for f in files:
        existing(root,f)
    print('case_id OK, checked keys:',sorted(required),'explicit files:',files)
    print('Review path roles, semantics, nested constraints and visuals separately.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root',type=Path)
    ap.add_argument('--plan',type=Path)
    ap.add_argument('--case',type=Path)
    ap.add_argument('--vector-only',action='store_true')
    ap.add_argument('--keys',nargs='*',default=[])
    ap.add_argument('--files',nargs='*',default=[])
    a=ap.parse_args()
    check(a.plan or a.case,'specify --plan or --case')
    if a.plan:
        compare(a.plan,a.root,a.vector_only)
    if a.case:
        contract(a.case,a.root,a.keys,a.files)
