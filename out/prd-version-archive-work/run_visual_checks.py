#!/usr/bin/env python3
import concurrent.futures,json,re,shutil,subprocess,os,time
from pathlib import Path
TOOL=Path('/Users/thatsririmacmini/Projects/prd-change-report')
WORK=TOOL/'out/prd-version-archive-work'
OUT=TOOL/'out/prd-version-archives-v2'
manifest=json.loads((WORK/'visual-manifest.json').read_text())
env=os.environ.copy(); env['LARKSUITE_CLI_NO_UPDATE_NOTIFIER']='1'

def one(rep):
    cfg=rep['config']; out=rep['out']
    cmd=['/opt/homebrew/bin/python3','prd_change_report.py','--config',cfg,'--out',out,'--check']
    try:
        r=subprocess.run(cmd,cwd=TOOL,capture_output=True,text=True,env=env,timeout=300)
        log=r.stdout+r.stderr
        ok=r.returncode==0 and 'CHECK OK' in log
    except subprocess.TimeoutExpired as e:
        log=(e.stdout or '')+(e.stderr or '')+'\nTIMEOUT'
        ok=False
    proto=len(re.findall(r'^proto ',log,re.M)); diagram=len(re.findall(r'^diagram ',log,re.M))
    text=''
    m=re.search(r'^text\s+.*?: (.*)$',log,re.M)
    if m:text=m.group(1).strip()
    final=OUT/rep['file']
    if ok:
        shutil.copyfile(Path(out)/'report.html',final)
    return {**rep,'ok':ok,'text':text,'proto_sections':proto,'diagram_sections':diagram,'final':str(final),'log_tail':'\n'.join(log.splitlines()[-12:])}

started=time.time()
results=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
    futs={ex.submit(one,rep):rep for rep in manifest['reports']}
    for fut in concurrent.futures.as_completed(futs):
        res=fut.result();results.append(res)
        print(('OK ' if res['ok'] else 'FAIL ')+res['kind']+f" v0.{res['prev']}->v0.{res['version']} proto={res['proto_sections']} diag={res['diagram_sections']}",flush=True)
(WORK/'visual-check-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
fail=[r for r in results if not r['ok']]
print('TOTAL',len(results),'FAIL',len(fail),'ELAPSED',round(time.time()-started,1))
if fail:
 print(json.dumps(fail,ensure_ascii=False,indent=2)[:10000])
 raise SystemExit(1)
