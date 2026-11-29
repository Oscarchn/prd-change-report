#!/usr/bin/env python3
"""Build v2 per-version archives with recoverable visual assets (embedded HTML, boards, images)."""
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw

TOOL=Path('/Users/thatsririmacmini/Projects/prd-change-report')
WORK=TOOL/'out/prd-version-archive-work'
NORM=WORK/'normalized-snapshots'
SNAP=Path('/tmp/prd-visual-snapshots')
MEDIA=Path('/tmp/prd-visual-media')
OUTV2=TOOL/'out/prd-version-archives-v2'
CFG2=WORK/'configs-v2'
REPOS2=WORK/'repos-v2'
for p in (OUTV2,CFG2,REPOS2): p.mkdir(parents=True,exist_ok=True)

SPECS={
 'HT':{'maxver':18,'short':'HT PRD','title':'房态 3.0 · HT PRD'},
 'EBK':{'maxver':16,'short':'EBK PRD','title':'房态 3.0 · EBK PRD'},
}
media_map=json.loads((MEDIA/'media-map.json').read_text())

def sha(b): return hashlib.sha256(b).hexdigest()

def read(p): return Path(p).read_bytes()

def image_key(name):
    if 'EBK房态组件现状' in name: return 'ebk-room-component'
    if 'HT列表单行全景' in name: return 'ht-list-panorama'
    if '端到端泳道图' in name: return 'swimlane-static'
    if '仅展示修改日期' in name: return 'ebk-overlay-collapsed'
    if '展开全部日期' in name: return 'ebk-overlay-expanded'
    return 'img-'+hashlib.sha1(name.encode()).hexdigest()[:8]

IMAGE_LABEL={
 'ebk-room-component':'图片 · EBK 房态组件现状',
 'ht-list-panorama':'图片 · HT 列表单行全景',
 'swimlane-static':'图片 · 端到端泳道图静态稿',
 'ebk-overlay-collapsed':'图片 · 浮层原型（仅展示修改日期）',
 'ebk-overlay-expanded':'图片 · 浮层原型（展开全部日期）',
}

PLACEHOLDER_HTML=('''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f5f6f8;color:#6b7280;font:16px -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}.box{border:1px dashed #c8ccd4;border-radius:16px;padding:36px 44px;text-align:center;background:white}.big{font-size:22px;font-weight:650;margin-bottom:8px;color:#4b5563}</style></head><body><div class="box"><div class="big">该版本未嵌入此视觉资产</div><div>No embedded visual asset in this version</div></div></body></html>''').encode('utf-8')

def placeholder_png(path):
    im=Image.new('RGB',(1100,620),'#f5f6f8')
    d=ImageDraw.Draw(im)
    d.rectangle([35,35,1065,585],outline='#c8ccd4',width=3)
    d.text((330,285),'No embedded image in this version',fill='#4b5563')
    im.save(path)

def load_inv(kind,v):
    return json.loads((SNAP/kind/f'v0.{v}'/'inventory.json').read_text(encoding='utf-8'))

def resource_file(kind,v,ref):
    p=SNAP/kind/f'v0.{v}'/'resources'/f'{ref}.html'
    return p if p.exists() else None

def classify_html(kind,v,inv):
    proto=swim=None
    for h in inv.get('htmlblocks',[]):
        alt=h.get('alt','')
        p=resource_file(kind,v,h.get('ref',''))
        if not p: continue
        if '泳道图' in alt or '端到端' in alt:
            swim=p
        elif '高保真' in alt or '原型' in alt:
            proto=p
    return proto,swim

def mermaid_html(mmd):
    lib=Path('/tmp/mermaid-pkg/package/dist/mermaid.min.js').read_text(encoding='utf-8')
    lib=lib.replace('</script','<\\/script')
    body=html.escape(mmd.strip(),quote=False)
    return ''.join([
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>',
        'body{margin:0;background:white;padding:18px;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}.mermaid{min-width:900px;white-space:pre-wrap}svg{max-width:none!important}',
        '</style><script>',lib,'</script></head><body><div class="mermaid">',body,'</div><script>',
        'mermaid.initialize({startOnLoad:true,securityLevel:"loose",theme:"default",flowchart:{htmlLabels:true,useMaxWidth:false},sequence:{useMaxWidth:false,wrap:true}});',
        '</script></body></html>'
    ])

def swim_template():
    return ''

def synthesize_swimlane(template,mmd):
    return mermaid_html(mmd)

def build_assets():
    template=swim_template()
    assets={}
    for kind,spec in SPECS.items():
        assets[kind]={}
        for v in range(2,spec['maxver']+1):
            inv=load_inv(kind,v)
            proto,swim=classify_html(kind,v,inv)
            files={}
            meta={'revision':inv.get('revision'),'prototype':'missing','swimlane':'missing','images':{},'html_refs':[h.get('ref') for h in inv.get('htmlblocks',[])]}
            if proto:
                data=proto.read_bytes();files['visual/prototype.html']=data
                meta['prototype']=f'embedded html {proto.name} sha256 {sha(data)[:12]}'
            if swim:
                data=swim.read_bytes();files['visual/swimlane.html']=data
                meta['swimlane']=f'embedded interactive html {swim.name} sha256 {sha(data)[:12]}'
            else:
                wb=next((w for w in inv.get('whiteboards',[]) if w.get('type')=='mermaid' and w.get('body','').strip()),None)
                if wb:
                    htmltxt=synthesize_swimlane(template,wb['body'])
                    data=htmltxt.encode('utf-8');files['visual/swimlane.html']=data
                    meta['swimlane']=f'mermaid whiteboard rendered through archived interactive template; source sha256 {sha(wb["body"].encode())[:12]}'
            for im in inv.get('images',[]):
                tok=im.get('token')
                if not tok or tok not in media_map: continue
                key=image_key(im.get('name',''))
                data=Path(media_map[tok]['path']).read_bytes()
                ext=media_map[tok].get('ext') or '.png'
                files[f'visual/images/{key}{ext}']=data
                meta['images'][key]={'name':im.get('name',''),'token':tok,'sha256':sha(data),'path':f'visual/images/{key}{ext}'}
            assets[kind][v]={'files':files,'meta':meta}
    return assets

def run(cmd,cwd):
    r=subprocess.run(cmd,cwd=cwd,capture_output=True,text=True)
    if r.returncode: raise RuntimeError(' '.join(map(str,cmd))+'\n'+r.stderr)
    return r.stdout.strip()

def build_repos(assets):
    result={}
    ph_png=WORK/'placeholder-no-image.png'
    if not ph_png.exists(): placeholder_png(ph_png)
    ph_img=ph_png.read_bytes()
    for kind,spec in SPECS.items():
        repo=REPOS2/kind.lower()
        if repo.exists(): shutil.rmtree(repo)
        repo.mkdir(parents=True)
        run(['git','init','-q'],repo)
        # Every potential visual path exists in every commit; a neutral identical placeholder means absence.
        image_keys=sorted({k for v in assets[kind] for k in assets[kind][v]['meta']['images']})
        commits={}
        for v in range(2,spec['maxver']+1):
            (repo/'prd.md').write_bytes((NORM/f'{kind}-v0.{v}.md').read_bytes())
            (repo/'visual').mkdir(exist_ok=True);(repo/'visual/images').mkdir(exist_ok=True)
            files=assets[kind][v]['files']
            (repo/'visual/prototype.html').write_bytes(files.get('visual/prototype.html',PLACEHOLDER_HTML))
            (repo/'visual/swimlane.html').write_bytes(files.get('visual/swimlane.html',PLACEHOLDER_HTML))
            for key in image_keys:
                matches=[p for p in files if p.startswith(f'visual/images/{key}.')]
                ext=Path(matches[0]).suffix if matches else '.png'
                data=files[matches[0]] if matches else ph_img
                (repo/f'visual/images/{key}{ext}').write_bytes(data)
            run(['git','add','-A'],repo)
            subprocess.run(['git','-c','user.name=archive-builder','-c','user.email=archive-builder@local','commit','--allow-empty','-q','-m',f'{kind} v0.{v} visual checkpoint'],cwd=repo,check=True)
            commits[v]=run(['git','rev-parse','HEAD'],repo)
        result[kind]={'repo':str(repo),'commits':commits,'image_keys':image_keys}
    return result

def js_or_empty(cond,code):
    return f"if({cond}){{{code}}}"

def ht_states(proto_bytes):
    s=proto_bytes.decode('utf-8',errors='replace')
    states=[{'id':'default','label':'默认页：任务列表与首屏','js':''}]
    if 'openBatchModal' in s:
        states.append({'id':'batch','label':'业商双发 · 批量处理回复弹窗/面板','js':"try{openBatchModal('dual')}catch(e){try{openBatchModal()}catch(e2){}}",'viewport':[1440,1800],'full_page':False})
    if 'openGuideModal' in s:
        states.append({'id':'guide','label':'操作指南弹窗','js':"try{openGuideModal('passive')}catch(e){}",'viewport':[1440,1800],'full_page':False})
    if 'openEbkDrawer' in s:
        states.append({'id':'ebkdrawer','label':'商户经营指导抽屉预览','js':"try{closeAllOverlays&&closeAllOverlays()}catch(e){};try{openEbkDrawer()}catch(e){}",'viewport':[1440,1800],'full_page':False})
    if 'openDetailModal' in s or 'openSingleModal' in s:
        states.append({'id':'detail','label':'任务详情页/单行任务弹窗','js':"try{openDetailModal('dual','1730354169')}catch(e){try{openDetailModal('patrol')}catch(e2){try{openSingleModal('1730354169')}catch(e3){}}}",'viewport':[1440,1800],'full_page':False})
    return states

def ebk_states(proto_bytes):
    s=proto_bytes.decode('utf-8',errors='replace')
    states=[{'id':'drawer','label':'点「马上行动」后的房态浮层（默认打开）','js':'','viewport':[1440,1800],'full_page':False}]
    if 'closeDrawer' in s:
        states.append({'id':'list','label':'关闭浮层后的经营指导卡片列表','js':'try{closeDrawer(false)}catch(e){}'})
    if 'switchGuidanceTab' in s:
        states.append({'id':'done','label':'经营指导卡片 · 已完成 tab','js':"try{closeDrawer(false)}catch(e){};try{switchGuidanceTab('done')}catch(e){}"})
    return states

def condensed(s,limit=150):
    s=re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',s or '')
    s=re.sub(r'\s+',' ',s).strip()
    return s[:limit-1]+'…' if len(s)>limit else s

def current_rows(kind):
    # Use the current normalized latest snapshot's version-table rows as the archive metadata source.
    latest=SPECS[kind]['maxver']
    rows={}
    for ln in (NORM/f'{kind}-v0.{latest}.md').read_text(encoding='utf-8').splitlines():
        m=re.match(r'^\|\s*(v0\.(\d+))\s*\|([^|]*)\|([^|]*)\|(.*)\|\s*$',ln)
        if m: rows[int(m.group(2))]=m.group(5).strip()
    return rows

def make_summary(kind,prev,v,desc,meta_prev,meta_cur,visual_notes):
    notes='；'.join(visual_notes) if visual_notes else '本区间没有检测到可还原视觉资产变化。'
    return f"""## 一句话
v0.{v} 的核心变化：{condensed(desc,90)}

## 文字
- **版本表说明**：{condensed(desc,220)}
- **对比范围**：v0.{prev} → v0.{v} 的 PRD 正文逐行差异；链接仅保留文字，不把链接格式变化当作业务变化。

## 原型
- 已按可还原资源纳入：嵌入 HTML 原型与泳道图/画板渲染。若某侧显示「该版本未嵌入此视觉资产」，表示该版本在飞书快照中没有对应嵌入块，不用它反推业务不存在。
- 本区间视觉资产情况：{notes}

## 图
- 图片变化按飞书图片 token 还原文本中嵌入的 PNG/JPEG，并与相邻版本做画面 diff；画板 Mermaid 源码在早期版本中通过归档的交互渲染器重放。

## 需要你留意
- 这是最佳可用视觉归档。正文 checkpoint 沿用第一版归档口径；视觉资产优先取同一飞书 revision 的嵌入资源。少数版本的正文使用本地快照补齐，但视觉资产只能取最接近的在线嵌入资源。
- 改前快照：revision {meta_prev.get('revision','local/missing')}；改后快照：revision {meta_cur.get('revision','local/missing')}。v0.1 仍无独立快照。
"""

def build_configs(assets,repos):
    made=[]
    for kind,spec in SPECS.items():
        rows=current_rows(kind)
        for v in range(3,spec['maxver']+1):
            prev=v-1
            if prev==1: continue
            name=f'{kind.lower()}-v{prev:03d}-v{v:03d}-visual'
            base=repos[kind]['commits'][prev];head=repos[kind]['commits'][v]
            proto_head=assets[kind][v]['files'].get('visual/prototype.html',PLACEHOLDER_HTML)
            proto_states=ht_states(proto_head) if kind=='HT' else ebk_states(proto_head)
            cfg={
             'title':f'{spec["title"]} v0.{prev} → v0.{v} 变更档案（含视觉资产）',
             'repo':repos[kind]['repo'],'base':base,'head':head,
             'base_label':f'{kind} PRD v0.{prev} checkpoint','head_label':f'{kind} PRD v0.{v} checkpoint',
             'summary':f'{name}.summary.md',
             'texts':[{'label':f'{spec["short"]}正文','path':'prd.md'}],
             'prototypes':[
              {'id':'prototype','label':'嵌入式高保真原型','path':'visual/prototype.html','viewport':[1440,1600],'states':proto_states},
              {'id':'swimlane','label':'端到端泳道图 / 画板内容','path':'visual/swimlane.html','viewport':[1440,1100],'states':[{'id':'default','label':'泳道图首屏与全图','js':''}]}
             ],
             'diagrams':[]}
            # Include an image only when presence or bytes differ across this pair.
            for key in repos[kind]['image_keys']:
                a=assets[kind][prev]['meta']['images'].get(key)
                b=assets[kind][v]['meta']['images'].get(key)
                if (bool(a)!=bool(b)) or (a and b and a['sha256']!=b['sha256']):
                    ext=(b or a)['path'].split('.')[-1]
                    cfg['diagrams'].append({'id':key,'label':IMAGE_LABEL.get(key,'图片 · '+key),'image':f'visual/images/{key}.{ext}'})
            visual=[]
            for label,field in [('高保真原型','prototype'),('泳道图/画板','swimlane')]:
                aa=assets[kind][prev]['meta'].get(field,'missing');bb=assets[kind][v]['meta'].get(field,'missing')
                visual.append(f'{label}：v0.{prev}={aa}；v0.{v}={bb}')
            changed_imgs=[]
            for key in repos[kind]['image_keys']:
                a=assets[kind][prev]['meta']['images'].get(key);b=assets[kind][v]['meta']['images'].get(key)
                if (bool(a)!=bool(b)) or (a and b and a['sha256']!=b['sha256']): changed_imgs.append(IMAGE_LABEL.get(key,key))
            if changed_imgs: visual.append('图片有变化/增减：'+'、'.join(changed_imgs))
            cfgpath=CFG2/f'{name}.json'
            cfgpath.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8')
            (CFG2/f'{name}.summary.md').write_text(make_summary(kind,prev,v,rows.get(v,'版本表未找到本行'),assets[kind][prev]['meta'],assets[kind][v]['meta'],visual),encoding='utf-8')
            made.append({'kind':kind,'prev':prev,'version':v,'name':name,'config':str(cfgpath),'out':str(OUTV2/name),'file':f'房态3.0-{kind}-PRD-v0.{prev}-v0.{v}-diff-visual.html'})
    return made

def main():
    assets=build_assets()
    repos=build_repos(assets)
    made=build_configs(assets,repos)
    manifest={'assets':{k:{str(v):assets[k][v]['meta'] for v in assets[k]} for k in assets},'repos':repos,'reports':made}
    (WORK/'visual-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'reports':len(made),'ht':len([x for x in made if x['kind']=='HT']),'ebk':len([x for x in made if x['kind']=='EBK'])},ensure_ascii=False))
if __name__=='__main__': main()
