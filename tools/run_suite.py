"""Isolate each Qt test module in its own process and private app data directory."""
import os
import re
import site
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dest = root / 'build' / 'test-results'
dest.mkdir(exist_ok=True)

def run(module):
    work = dest / module.stem
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=os.pathsep.join([site.getusersitepackages(),str(root)]))
    env.pop('MEDIACATEGORIZER_HOME', None)
    for var, name in [('APPDATA','roaming'), ('LOCALAPPDATA','local'), ('TEMP','temp'), ('TMP','temp')]:
        path = work / name
        path.mkdir(parents=True,exist_ok=True)
        env[var] = str(path)
    with (dest / (module.stem+'.log')).open('wb') as log:
        try:
            job = subprocess.run([sys.executable,'-B','-m','unittest','discover','-s','tests','-p',module.name,'-v'],
                cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=420)
            code = job.returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    log_text = (dest/(module.stem+'.log')).read_text(encoding='utf-8',errors='replace')
    count = re.search(r'^Ran (\d+) tests? in ([^\r\n]+)',log_text,re.M)
    result = f'{module.stem}: {code}, {count.group(0) if count else "did not finish"}'
    print(result, flush=True)
    return code

if __name__ == '__main__':
    modules = sorted((root/'tests').glob('test_*.py')) if len(sys.argv)==1 else [root/'tests'/(m+'.py') for m in sys.argv[1:]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(run, modules))
    sys.exit(int(any(statuses)))
