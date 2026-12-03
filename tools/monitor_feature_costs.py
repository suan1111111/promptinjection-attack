"""Flush low-frequency machine observations outside benchmark timing regions."""
import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

out=Path(sys.argv[1])
previous=None
while True:
    idle,kernel,user=(ctypes.c_ulonglong() for _ in range(3))
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle),ctypes.byref(kernel),ctypes.byref(user))
    total=kernel.value+user.value
    usage=None
    if previous and total>previous[1]:
        usage=100*(1-(idle.value-previous[0])/(total-previous[1]))
    previous=(idle.value,total)
    result=subprocess.run(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used,temperature.gpu,clocks.sm,power.draw','--format=csv,noheader,nounits'],capture_output=True,text=True)
    row=dict(time=time.strftime('%Y-%m-%d %H:%M:%S'),system_cpu_percent=usage,gpu=result.stdout.strip(),error=result.stderr.strip())
    with (out/'machine_telemetry.jsonl').open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(row)+'\n')
    progress=out/'progress.json'
    if (out/'stop_monitor').exists() or (progress.exists() and json.loads(progress.read_text(encoding='utf-8')).get('stage')=='completed'):
        break
    time.sleep(10)
