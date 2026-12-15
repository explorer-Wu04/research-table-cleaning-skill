"""Compose editable process figures from a reviewed plan. Python 3.9+."""
import argparse, base64, hashlib, json, math, re, shutil, subprocess, unicodedata
from pathlib import Path
import xml.etree.ElementTree as ET

SVG = 'http://www.w3.org/2000/svg'
XL = 'http://www.w3.org/1999/xlink'
ET.register_namespace('', SVG)
ET.register_namespace('xlink', XL)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def element(parent, tag, **attrs):
    return ET.SubElement(parent, '{%s}%s' % (SVG, tag),
                         {k.replace('_', '-'): str(v) for k, v in attrs.items()})


def safe(root, name):
    p = (root / name).resolve()
    check(root.resolve() in p.parents, f'invalid output path {name}')
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def icon(parent, spec, base, box, prefix):
    file = base / spec['file']
    raw = file.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    check(spec.get('sha256', digest) == digest, f'asset drift: {file}')
    spec['sha256'] = digest
    parent.set('data-sha256', digest)
    x, y, w, h = box
    if raw.startswith((b'\x89PNG', b'\xff\xd8')):
        mime = 'png' if raw.startswith(b'\x89') else 'jpeg'
        im = element(parent, 'image', x=x, y=y, width=w, height=h, preserveAspectRatio='xMidYMid meet')
        im.set('{%s}href' % XL, 'data:image/'+mime+';base64,'+base64.b64encode(raw).decode())
        return
    check(b'<!ENTITY' not in raw, 'unexpected entity in icon')
    src = ET.fromstring(raw)
    check(src.tag.split('}')[-1] == 'svg', f'expected SVG: {file}')
    vb = src.get('viewBox')
    if not vb:
        vb = '0 0 ' + ' '.join(src.get(k, '').replace('px', '') for k in ('width','height'))
    a, b, iw, ih = map(float, vb.replace(',', ' ').split())
    check(min(iw, ih) > 0, 'bad viewBox')
    scale = min(w/iw, h/ih)
    layer = element(parent, 'g', transform=f'translate({x+w/2:g} {y+h/2:g}) scale({scale:.10g}) translate({-a-iw/2:g} {-b-ih/2:g})')
    ids = [e.get('id') for e in src.iter() if e.get('id')]
    check(len(set(ids)) == len(ids), f'duplicate id: {file}')
    for e in src.iter():
        tag = e.tag.split('}')[-1]
        check(tag not in ('script','foreignObject','style','animate','set','animateTransform'),
              f'prepare a static SVG with inline styles: {file}')
        if 'id' in e.attrib:
            e.set('id', prefix+e.get('id'))
        for k,v in list(e.attrib.items()):
            key = k.split('}')[-1]
            check(not key.lower().startswith('on'), 'event handler')
            if key == 'href':
                check(v.startswith(('#','data:image/png;base64,','data:image/jpeg;base64,')), 'external link')
                if v.startswith('#'):
                    check(v[1:] in ids, 'missing target')
                    e.set(k, '#'+prefix+v[1:])
            if 'url(' in v:
                def fix(m):
                    check(m[1] in ids, f'bad reference {m[1]}')
                    return 'url(#'+prefix+m[1]+')'
                v = re.sub(r"""url\(\s*['"]?#([^\s'")]+)['"]?\s*\)""", fix, v)
                check('url(' not in v.replace('url(#'+prefix, ''), 'unsupported URL')
                e.set(k,v)
    wrap = element(layer, 'g')
    for k,v in src.attrib.items():
        if k not in ('width','height','x','y','viewBox','preserveAspectRatio','version'):
            wrap.set(k,v)
    wrap.extend(list(src))


def preview(svg, png, width):
    if shutil.which('resvg'):
        cmd = ['resvg','--width',str(width),svg,png]
    elif shutil.which('rsvg-convert'):
        cmd = ['rsvg-convert','-w',str(width),'-o',png,svg]
    elif shutil.which('inkscape'):
        cmd = ['inkscape',svg,'--export-width='+str(width),'--export-filename='+str(png)]
    else:
        try:
            import cairosvg
        except (ImportError, OSError):
            if not shutil.which('node'):
                raise RuntimeError('render with a locally available SVG engine')
            js = "require('sharp')(process.argv[1],{density:144}).resize(+process.argv[3]).png().toFile(process.argv[2]).catch(e=>{console.error(e);process.exit(1)})"
            cmd = ['node','-e',js,svg,png,str(width)]
        else:
            cairosvg.svg2png(bytestring=svg.read_bytes(), write_to=str(png), output_width=width)
            return
    subprocess.run(list(map(str,cmd)),check=True,timeout=60)


def paint(fig, cfg, base, out):
    s = cfg['style']
    W,H = fig['size']
    direction = fig['direction']
    nodes = fig['nodes']
    check(direction in ['LR','RL','TB','BT','custom'] and len(nodes)>0, 'check direction and nodes')
    ids = [n['id'] for n in nodes]
    check(len(set(ids)) == len(nodes), 'duplicate nodes')
    for ident in ids:
        check(re.fullmatch(r'[A-Za-z_][\w.-]*',ident), 'use XML-safe instance ids')
    root = ET.Element('{%s}svg'%SVG, dict(width=str(W), height=str(H), viewBox=f'0 0 {W} {H}'))
    root.set('data-figure',fig['id'])
    root.set('data-direction',direction)
    if s.get('background'):
        element(root,'rect',width=W,height=H,fill=s['background'])
    edges = element(root,'g',id='connections')
    objects = element(root,'g',id='objects')
    labels = element(root,'g',id='labels',font_family=s['font'],font_size=s['size'],
                     font_weight=s.get('weight',400),fill=s['text'],text_anchor='middle')
    margin = s.get('margin',24)
    x0,y0,x1,y1 = fig.get('area',[margin,margin,W-margin,H-margin])
    boxes = {}
    def label(t,x,y,fs,ident,**kw):
        text = element(labels,'text',x=x,y=y,font_size=fs,id=ident,**kw)
        lines=t.split('\n')
        if len(lines)==1:
            text.text=t
        else:
            for i,line in enumerate(lines):
                element(text,'tspan',x=x,y=y+i*fs*1.22).text=line
        for line in lines:
            estimate=sum(1 if unicodedata.east_asian_width(c) in 'WF' else .57 for c in line)*fs
            anchor=kw.get('text_anchor','middle')
            left=x-estimate*{'start':0,'middle':.5,'end':1}[anchor]
            if left<0 or left+estimate>W or y-fs<0 or y+(len(lines)-1)*fs*1.22>H:
                print('Inspect label bounds:', fig['id'], ident, line)
    for index,n in enumerate(nodes):
        ident=n['id']
        stage=n['stage']
        aid=cfg['mapping'][stage]
        asset=cfg['assets'][aid]
        w,h=n.get('size',s['node'])
        if 'center' in n:
            x,y=n['center']
        else:
            check(direction!='custom','custom diagram needs centers')
            t=(index+.5)/len(nodes)
            if direction in ('RL','BT'):
                t=1-t
            x=x0+(x1-x0)*(t if direction in ('LR','RL') else .5)
            y=y0+(y1-y0)*(t if direction in ('TB','BT') else .5)
        check(0<w<=2*min(x,W-x) and 0<h<=2*min(y,H-y), f'node clipped: {ident}')
        for k,(u,v,p,q) in boxes.items():
            check(abs(x-u)>=(w+p)/2 or abs(y-v)>=(h+q)/2 or fig.get('allow_overlap'),
                  f'node overlap: {ident} / {k}')
        boxes[ident]=(x,y,w,h)
        g=element(objects,'g',id='node-'+ident,data_stage=stage,data_asset=aid,data_source=asset.get('source',asset['file']))
        frame=s.get('frame')
        pad=s.get('padding',0)
        if frame:
            element(g,'rect',x=x-w/2,y=y-h/2,width=w,height=h,rx=frame['radius'],
                    fill=frame['fill'],stroke=frame['color'],stroke_width=frame['width'])
        check(2*pad<min(w,h),'padding too large')
        icon(g,asset,base,(x-w/2+pad,y-h/2+pad,w-2*pad,h-2*pad),'i'+str(index)+'-')
        if n.get('label'):
            fs=s['size']
            default=[x+w/2+s.get('label_gap',10),y+.34*fs] if direction in ('TB','BT') else [x,y+h/2+s.get('label_gap',10)+fs]
            tx,ty=n.get('at',default)
            anchor=n.get('anchor','start' if 'at' not in n and direction in ('TB','BT') else 'middle')
            label(n['label'],tx,ty,fs,'label-'+ident,text_anchor=anchor)
    for i,e in enumerate(fig['edges']):
        a,b=e['from'],e['to']
        x,y,w,h=boxes[a]
        u,v,p,q=boxes[b]
        line={**s['edge'],**cfg.get('edge_styles',{}).get(e.get('kind',''),{})}
        def tip(x,y,w,h,dx,dy):
            ratio=max(abs(dx)/(w/2),abs(dy)/(h/2))
            check(ratio>0,'give explicit points for loops')
            r=1/ratio+line.get('gap',4)/math.hypot(dx,dy)
            return [x+r*dx,y+r*dy]
        pts=e.get('points')
        if not pts:
            start=tip(x,y,w,h,u-x,v-y)
            end=tip(u,v,p,q,x-u,y-v)
            check((end[0]-start[0])*(u-x)+(end[1]-start[1])*(v-y)>0, 'no edge space')
            pts=[start,end]
        check(all(0<=xx<=W and 0<=yy<=H for xx,yy in pts), 'edge outside canvas')
        head=e.get('head',line.get('head','arrow'))
        check(head in ('arrow','bar','none','both'),'unknown head')
        g=element(edges,'g',id=f'edge-{i}',data_from=a,data_to=b,data_head=head,data_kind=e.get('kind',''))
        col=line['color']
        sw=line['width']
        route=[list(t) for t in pts]
        for j,k in ([(0,1),(-1,-2)] if head=='both' else [(-1,-2)] if head!='none' else []):
            X,Y=pts[j]
            dx,dy=X-pts[k][0],Y-pts[k][1]
            length=math.hypot(dx,dy)
            L=line['length']
            check(length>L*(2 if head=='both' and len(pts)==2 else 1),'edge too short')
            dx,dy=dx/length,dy/length
            d=0 if head=='bar' else L
            X0,Y0=X-d*dx,Y-d*dy
            ax,ay=dy*L*.46,-dx*L*.46
            ends=f'{X0+ax},{Y0+ay} {X0-ax},{Y0-ay}'
            if head=='bar':
                element(g,'polyline',points=ends,stroke=col,stroke_width=sw,fill='none')
            else:
                route[j]=[X0+dx*.5,Y0+dy*.5]
                element(g,'polygon',points=f'{X},{Y} '+ends,fill=col)
        path=element(g,'polyline',points=' '.join(f'{a},{b}' for a,b in route),fill='none',stroke=col,
                     stroke_width=sw,stroke_linejoin='round')
        if line.get('dash'):
            path.set('stroke-dasharray',line['dash'])
    for i,t in enumerate(fig.get('notes',[])):
        role=s.get('roles',{}).get(t.get('role',''),{})
        label(t['text'],*t['at'],role.get('size',s['size']),f'note-{i}',fill=role.get('color',s['text']),
              font_weight=role.get('weight',s.get('weight',400)),text_anchor=t.get('anchor','middle'))
    svg=safe(out,fig['svg'])
    ET.ElementTree(root).write(svg,encoding='utf-8',xml_declaration=True)
    if fig.get('png'):
        preview(svg,safe(out,fig['png']),fig.get('png_width',W))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('plan', type=Path)
    ap.add_argument('out',type=Path)
    args=ap.parse_args()
    cfg=json.loads(args.plan.read_text(encoding='utf-8'))
    used=set()
    for f in cfg['figures']:
        for k in ('svg','png'):
            if f.get(k):
                p=safe(args.out,f[k])
                check(p not in used,'duplicate output')
                used.add(p)
        paint(f,cfg,args.plan.parent,args.out)
    if cfg.get('export'):
        dest=safe(args.out,cfg['export'])
        check(dest not in used, 'duplicate config path')
        for spec in cfg['assets'].values():
            file=(args.plan.parent/spec['file']).resolve()
            data=file.read_bytes()
            digest=hashlib.sha256(data).hexdigest()
            check(spec.get('sha256',digest)==digest,'asset drift')
            spec['sha256']=digest
            spec.setdefault('source',spec['file'])
            if cfg.get('copy_assets'):
                target=safe(args.out,str(dest.parent/'assets'/(digest[:16]+file.suffix)))
                check(target not in used and target!=dest, 'asset path collision')
                target.write_bytes(data)
                spec['file']=target.relative_to(dest.parent).as_posix()
            else:
                import os
                spec['file']=Path(os.path.relpath(file,dest.parent)).as_posix()
        dest.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Composed',len(cfg['figures']),'figures')


if __name__=='__main__':
    main()
