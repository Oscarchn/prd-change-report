#!/usr/bin/env python3
import concurrent.futures,json,re,shutil,subprocess,os
from pathlib import Path
TOOL=Path('/Users/thatsririmacmini/Projects/prd-change-report')
WORK=TOOL/'out/prd-version-archive-work'
OUT=TOOL/'out/prd-version-archives'
manifest=json.loads((WORK/'manifest.json').read_text())
env=os.environ.copy(); env['LARKSUITE_CLI_NO_UPDATE_NOTIFIER']='1'
jobs=[]
for kind,reps in manifest['reports'].items():
    for rep in reps:
        if rep['kind']=='diff': jobs.append((kind,rep))

def one(job):
    kind,rep=job
    cfg=rep['config']; out=rep['out']
    cmd=['/opt/homebrew/bin/python3','prd_change_report.py','--config',cfg,'--out',out,'--check']
    r=subprocess.run(cmd,cwd=TOOL,capture_output=True,text=True,env=env,timeout=120)
    log=r.stdout+r.stderr
    ok=r.returncode==0 and 'CHECK OK' in log
    m=re.search(r'text\s+.*?: (.*)',log)
    counts=m.group(1).strip() if m else ''
    if ok:
        shutil.copyfile(Path(out)/'report.html',rep['path'])
    return {'kind':kind,'version':rep['version'],'ok':ok,'counts':counts,'file':rep['file'],'log_tail':'\n'.join(log.splitlines()[-8:])}
results=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
    for res in ex.map(one,jobs):
        results.append(res)
        print(('OK ' if res['ok'] else 'FAIL ')+res['kind']+' '+res['version']+' '+res['counts'],flush=True)
# add missing explanation files as ok
for kind,reps in manifest['reports'].items():
    for rep in reps:
        if rep['kind']=='unavailable':
            results.append({'kind':kind,'version':rep['version'],'ok':Path(rep['path']).exists(),'counts':'不可完整还原','file':rep['file'],'log_tail':''})
(WORK/'check-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
fail=[r for r in results if not r['ok']]
print('TOTAL',len(results),'FAIL',len(fail))
if fail:
    print(json.dumps(fail,ensure_ascii=False,indent=2)[:6000])
    raise SystemExit(1)
