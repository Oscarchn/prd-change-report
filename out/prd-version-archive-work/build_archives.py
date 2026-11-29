#!/usr/bin/env python3
"""Build best-available per-version PRD diff archives from Feishu revisions and local evidence."""
import concurrent.futures
import datetime as dt
import difflib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

TOOL=Path('/Users/thatsririmacmini/Projects/prd-change-report')
WORK=TOOL/'out'/'prd-version-archive-work'
OUTBASE=TOOL/'out'/'prd-version-archives'
RAW=WORK/'raw-snapshots'
NORM=WORK/'normalized-snapshots'
CFG=WORK/'configs'
REPOS=WORK/'repos'
ZIP=Path('/Users/thatsririmacmini/Library/Mobile Documents/com~apple~CloudDocs/Projects/availability/outputs/房态3.0-1117b交付快照.zip')
AVAIL=Path('/Users/thatsririmacmini/Library/Mobile Documents/com~apple~CloudDocs/Projects/availability')
for p in (RAW,NORM,CFG,REPOS,OUTBASE): p.mkdir(parents=True,exist_ok=True)

SPECS={
 'HT':{
  'doc':'BpWPdPwa8oQ6rJxWmqVcMODWnFc','maxver':18,'latest_rev':566,
  'title':'房态任务 3.0 · 业务任务流（HT）PRD','short':'HT PRD',
  'current_file':AVAIL/'docs/房态3.0-业务任务流PRD-v0.1.md',
 },
 'EBK':{
  'doc':'SBjbdzZIaoNnqoxzsdlcKAbrnch','maxver':16,'latest_rev':425,
  'title':'房态任务 3.0 · 商户任务流（EBK 经营指导）PRD','short':'EBK PRD',
  'current_file':AVAIL/'docs/房态3.0-商户端经营指导方案-v0.1.md',
 }
}
ROWMAP=json.loads((TOOL/'out/prd-version-revision-map.json').read_text())

env=os.environ.copy();env['LARKSUITE_CLI_NO_UPDATE_NOTIFIER']='1'

def run(cmd,timeout=90,cwd=None):
    r=subprocess.run(cmd,capture_output=True,text=True,env=env,timeout=timeout,cwd=cwd)
    return r

def fetch_full(doc,rev):
    cache=RAW/f'{doc}-r{rev}.md'
    if cache.exists() and cache.stat().st_size>1000:
        return cache.read_text(encoding='utf-8')
    cmd=['lark-cli','docs','+fetch','--as','user','--doc',doc,'--revision-id',str(rev),
         '--detail','simple','--doc-format','markdown','--format','json']
    last=''
    for a in range(3):
        r=run(cmd,timeout=90)
        if r.returncode==0:
            try:
                d=json.loads(r.stdout)
                if d.get('ok') and d['data']['document']['content']:
                    s=d['data']['document']['content']
                    cache.write_text(s,encoding='utf-8')
                    return s
                last=(r.stdout or r.stderr)[:500]
            except Exception as e:
                last=f'{e}: {r.stdout[:300]}'
        else:
            last=(r.stderr or r.stdout)[:500]
        time.sleep(1+a)
    raise RuntimeError(f'fetch full failed {doc} r{rev}: {last}')

def normalize(s):
    # Focus the archive on business copy rather than link plumbing. Feishu exports
    # expand internal links while local handoff snapshots often keep plain text.
    s=s.replace('\r\n','\n').replace('\r','\n')
    s=re.sub(r'\[([^\]]+)\]\((?:https?:)?[^)\s]+(?:\s+"[^"]*")?\)', r'\1', s)
    s=re.sub(r'<a\s+[^>]*href="[^"]*"[^>]*>(.*?)</a>', r'\1', s, flags=re.S)
    s=re.sub(r'\sdata-ref="html5_\d+"', ' data-ref="html5"', s)
    out=[]
    for ln in s.split('\n'):
        ln=ln.rstrip()
        if re.fullmatch(r'\|[\s:|\-]+\|', ln):
            cols=ln.count('|')-1
            ln='|'+'---|'*max(1,cols)
        out.append(ln)
    return '\n'.join(out).strip()+'\n'

def zip_member(name):
    with zipfile.ZipFile(ZIP) as z:
        return z.read(name).decode('utf-8')

def git_show(repo,ref,path):
    r=subprocess.run(['git','-C',str(repo),'show',f'{ref}:{path}'],capture_output=True)
    if r.returncode: raise RuntimeError(r.stderr.decode(errors='replace'))
    return r.stdout.decode('utf-8')

# Exact local evidence where the online revision stream skipped or compressed a version.
def local_exact(kind,v):
    if kind=='HT':
        if v==11: return zip_member('before/房态3.0-业务任务流PRD-v0.1.md'),'本地 11-17 交付快照 zip（before，标为 v0.11）'
        if v==12: return zip_member('docs/房态3.0-业务任务流PRD-v0.1.md'),'本地 11-17 交付快照 zip（after，标为 v0.12）'
        if v==17: return git_show(AVAIL,'56089eb','docs/房态3.0-业务任务流PRD-v0.1.md'),'本地 git 基线 56089eb（HT v0.17）'
    else:
        if v==8: return (AVAIL/'outputs/price-guidance-research-2026-11-16/source-room-prd.md').read_text(encoding='utf-8'),'本地 11-16 调研快照（标为 EBK v0.8）'
        if v==9: return zip_member('before/房态3.0-商户端经营指导方案-v0.1.md'),'本地 11-17 交付快照 zip（before，标为 v0.9）'
        if v==10: return zip_member('docs/房态3.0-商户端经营指导方案-v0.1.md'),'本地 11-17 交付快照 zip（after，标为 v0.10）'
        if v==15: return git_show(AVAIL,'56089eb','docs/房态3.0-商户端经营指导方案-v0.1.md'),'本地 git 基线 56089eb（EBK v0.15）'
    return None,None

def version_rows(text):
    rows={}
    for ln in text.splitlines():
        m=re.match(r'^\|\s*(v0\.(\d+))\s*\|([^|]*)\|([^|]*)\|(.*)\|\s*$',ln)
        if m:
            rows[int(m.group(2))]={'version':m.group(1),'date':m.group(3).strip(),'editor':m.group(4).strip(),'desc':m.group(5).strip()}
    return rows

def strip_md_link(s):
    return re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',s)

def condensed(desc,limit=150):
    d=strip_md_link(desc)
    d=re.sub(r'\s+',' ',d).strip()
    # Prefer the first complete decision clause, but keep enough context for long leading references.
    for sep in '。；':
        pos=d.find(sep)
        if 35<=pos+1<=limit:
            return d[:pos+1]
    return d[:limit-1]+'…' if len(d)>limit else d

def esc(s): return html.escape(s,quote=True)

def write_missing(kind,spec,rows):
    v2desc=rows.get(2,{}).get('desc','')
    v1desc=rows.get(1,{}).get('desc','')
    name=f'房态3.0-{kind}-PRD-v0.1-v0.2-diff-不可完整还原.html'
    out=OUTBASE/name
    body=f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(spec['short'])} v0.1 → v0.2 变更档案（不可完整还原）</title>
<style>body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#f6f7fb;color:#172033;line-height:1.7}}main{{max-width:880px;margin:48px auto;padding:0 22px}}.card{{background:white;border:1px solid #e4e8f0;border-radius:18px;padding:28px 32px;box-shadow:0 12px 36px #34405c14}}h1{{font-size:26px;margin:0 0 12px}}h2{{font-size:18px;margin-top:28px}}.warn{{background:#fff7e6;border:1px solid #ffd591;border-radius:12px;padding:14px 16px}}code{{background:#f0f2f7;border-radius:5px;padding:1px 5px}}</style></head><body><main><div class="card">
<h1>{esc(spec['short'])} v0.1 → v0.2 变更档案</h1>
<p class="warn"><strong>结论：无法完整还原。</strong>飞书在线修订历史可读的最早正文 revision 已经是 v0.2；revision 1–2 没有正文。因此没有可信的 v0.1 快照，不能计算逐行 diff。本页是占位说明，不把 v0.2 全文伪装成 v0.1 变更。</p>
<h2>可确认的信息</h2>
<ul><li>文档创建后最早可读 revision：3。</li><li>revision 3 的版本元数据已经显示 v0.2。</li><li>版本表中 v0.1 说明：{esc(v1desc)}</li><li>版本表中 v0.2 说明：{esc(v2desc)}</li></ul>
<h2>归档口径</h2><p>从 v0.2 → v0.3 起，档案使用「版本表首次出现该版本行的在线 revision」作为 checkpoint；少数被在线历史压缩的版本用本地快照补齐。该口径已在每个 diff 页注明。</p>
</div></main></body></html>'''
    out.write_text(body,encoding='utf-8')
    return {'version':'v0.1 → v0.2','file':name,'path':str(out),'kind':'unavailable','note':'v0.1 无独立快照'}

def make_summary(spec,kind,prev,v,desc,meta_prev,meta_cur):
    shortdesc=condensed(desc)
    def src(meta):
        if meta['source']=='local': return meta['evidence']
        if meta['source']=='feishu-latest': return f"飞书当前最新 revision {meta['revision']}"
        return f"飞书 revision {meta['revision']}（版本表首次出现该版本行的 checkpoint）"
    return f"""## 一句话
v0.{v} 的核心变化：{shortdesc}

## 文字
- **版本表说明**：{strip_md_link(desc)}
- **对比范围**：v0.{prev} → v0.{v} 的 PRD 正文逐行差异；链接仅保留文字，不把链接格式变化当作业务变化。
- **快照来源**：改前 = {src(meta_prev)}；改后 = {src(meta_cur)}。

## 原型
- 未纳入：本档案只对比 PRD 正文，未逐屏对比原型。

## 图
- 未纳入：本档案只对比 PRD 正文，未逐图对比画板或泳道图。

## 需要你留意
- 这是最佳可用归档：飞书在线 revision 不等同于每次正式发版的完整快照；若版本在在线历史中被压缩，已优先用本地快照补齐。
"""

def build():
    manifest={'generated_at':dt.datetime.now(dt.timezone.utc).isoformat(),'docs':{},'reports':{},'limitations':[]}
    # Fetch online snapshots in parallel.
    jobs=[]
    for kind,spec in SPECS.items():
        rows=version_rows(spec['current_file'].read_text(encoding='utf-8'))
        spec['rows']=rows
        spec['snapshots']={}
        for v in range(1,spec['maxver']+1):
            local,evidence=local_exact(kind,v)
            if local is not None:
                meta={'source':'local','evidence':evidence,'available':True}
                spec['snapshots'][v]=(normalize(local),meta)
                continue
            if v==1:
                spec['snapshots'][v]=(None,{'source':'missing','available':False,'evidence':'飞书最早可读正文 revision 已是 v0.2'})
                continue
            if v==spec['maxver']:
                rev=spec['latest_rev']; source='feishu-latest'
            else:
                rev=int(ROWMAP[kind]['first_row_revisions'][str(v)]) if isinstance(ROWMAP[kind]['first_row_revisions'],dict) else int(ROWMAP[kind]['first_row_revisions'][v])
                source='feishu-row'
            spec['snapshots'][v]=(None,{'source':source,'revision':rev,'available':True})
            jobs.append((kind,v,spec['doc'],rev))
    def one(job):
        kind,v,doc,rev=job
        return kind,v,fetch_full(doc,rev)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for kind,v,s in ex.map(one,jobs):
            meta=SPECS[kind]['snapshots'][v][1]
            SPECS[kind]['snapshots'][v]=(normalize(s),meta)
    # Validate and save normalized snapshots; build one temporary git repo per document.
    for kind,spec in SPECS.items():
        repo=REPOS/kind.lower()
        if repo.exists(): shutil.rmtree(repo)
        repo.mkdir(parents=True)
        run(['git','init','-q'],cwd=repo)
        commits={}
        dmanifest={'snapshots':{},'unavailable':[1]}
        for v in range(1,spec['maxver']+1):
            s,meta=spec['snapshots'][v]
            dmanifest['snapshots'][str(v)]=meta
            if s is None: continue
            (NORM/f'{kind}-v0.{v}.md').write_text(s,encoding='utf-8')
            (repo/'prd.md').write_text(s,encoding='utf-8')
            run(['git','add','prd.md'],cwd=repo)
            msg=f'{kind} v0.{v} checkpoint'
            r=subprocess.run(['git','-c','user.name=archive-builder','-c','user.email=archive-builder@local','commit','--allow-empty','-q','-m',msg],cwd=repo,capture_output=True,text=True)
            if r.returncode: raise RuntimeError('git commit failed '+r.stderr)
            rr=subprocess.run(['git','rev-parse','HEAD'],cwd=repo,capture_output=True,text=True)
            commits[v]=rr.stdout.strip()
            meta['commit']=commits[v]
        manifest['docs'][kind]=dmanifest
        # Missing v0.1/v0.2 explanation report.
        reps=[write_missing(kind,spec,spec['rows'])]
        # Actual adjacent diffs starting v0.2 -> v0.3.
        for v in range(3,spec['maxver']+1):
            prev=v-1
            s_prev,m_prev=spec['snapshots'][prev]
            s_cur,m_cur=spec['snapshots'][v]
            if not s_prev or not s_cur:
                continue
            row=spec['rows'].get(v,{'desc':'版本表未找到本行','date':''})
            name=f'{kind.lower()}-v{prev:03d}-v{v:03d}'
            file_name=f'房态3.0-{kind}-PRD-v0.{prev}-v0.{v}-diff.html'
            cfg={
             'title':f'房态 3.0 · {kind} PRD v0.{prev} → v0.{v} 变更档案',
             'repo':str(repo),'base':m_prev['commit'],'head':m_cur['commit'],
             'base_label':f'{kind} PRD v0.{prev} checkpoint','head_label':f'{kind} PRD v0.{v} checkpoint',
             'summary':f'{name}.summary.md',
             'texts':[{'label':f'{spec["short"]}正文','path':'prd.md'}],
             'prototypes':[],'diagrams':[]}
            (CFG/f'{name}.json').write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8')
            (CFG/f'{name}.summary.md').write_text(make_summary(spec,kind,prev,v,row['desc'],m_prev,m_cur),encoding='utf-8')
            reps.append({'version':f'v0.{prev} → v0.{v}','file':file_name,'path':str(OUTBASE/file_name),'kind':'diff','config':str(CFG/f'{name}.json'),'out':str(OUTBASE/name),'note':condensed(row['desc'],100)})
        manifest['reports'][kind]=reps
    (WORK/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'snapshots':{k:len([x for x in SPECS[k]['snapshots'].values() if x[0]]) for k in SPECS},'reports':{k:len(v) for k,v in manifest['reports'].items()}},ensure_ascii=False))

if __name__=='__main__': build()
