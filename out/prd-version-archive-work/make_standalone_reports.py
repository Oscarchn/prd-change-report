#!/usr/bin/env python3
"""Embed generated screenshot PNGs into report HTML for single-file Feishu preview."""
import base64,re,shutil,json
from pathlib import Path
SRC=Path('/Users/thatsririmacmini/Projects/prd-change-report/out/prd-version-archives-v2')
DST=Path('/Users/thatsririmacmini/Projects/prd-change-report/out/prd-version-archives-v3-standalone')
DST.mkdir(parents=True,exist_ok=True)
rows=[]
for rp in sorted(SRC.glob('*/report.html')):
    name=rp.parent.name
    outdir=DST/name;outdir.mkdir(exist_ok=True)
    s=rp.read_text(encoding='utf-8')
    refs=sorted(set(re.findall(r'img/[A-Za-z0-9_.-]+',s)))
    missing=[];embedded=0;bytes_in=0
    for ref in refs:
        fp=rp.parent/ref
        if not fp.exists():
            missing.append(ref);continue
        data=fp.read_bytes();bytes_in+=len(data)
        uri='data:image/png;base64,'+base64.b64encode(data).decode('ascii')
        s=s.replace(ref,uri)
        embedded+=1
    # Copy text companion for local audit; report itself is standalone.
    ch=rp.parent/'changes.md'
    if ch.exists():shutil.copyfile(ch,outdir/'changes.md')
    out=(outdir/'report.html');out.write_text(s,encoding='utf-8')
    left=sorted(set(re.findall(r'img/[A-Za-z0-9_.-]+',s)))
    rows.append({'name':name,'refs':len(refs),'embedded':embedded,'missing':missing,'left_refs':left,'png_bytes':bytes_in,'report_bytes':out.stat().st_size})
print(json.dumps({'reports':len(rows),'total_png_mb':round(sum(r['png_bytes'] for r in rows)/1048576,1),'max_report_mb':round(max(r['report_bytes'] for r in rows)/1048576,2),'bad':[r for r in rows if r['missing'] or r['left_refs']]},ensure_ascii=False,indent=2))
open(DST/'standalone-manifest.json','w').write(json.dumps(rows,ensure_ascii=False,indent=2))
if any(r['missing'] or r['left_refs'] for r in rows):raise SystemExit(1)
