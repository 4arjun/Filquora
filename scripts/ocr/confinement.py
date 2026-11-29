"""Probe the actual OCR profile without document input or secrets."""

import os
import subprocess

from filquora_worker.launcher import command

PROBE = """
import json,os,socket
from pathlib import Path
blocked={}
for label,path in [('root','/forbidden'),('models','/opt/ocr/models/forbidden')]:
    try:
        Path(path).write_text('probe')
        blocked[label]=False
    except OSError:
        blocked[label]=True
try:
    socket.create_connection(('1.1.1.1',443),timeout=1)
    blocked['network']=False
except OSError:
    blocked['network']=True
status=Path('/proc/self/status').read_text()
blocked['nonroot']=os.getuid()==65534
blocked['capabilities']='CapEff:\\t0000000000000000' in status
blocked['no_new_privileges']='NoNewPrivs:\\t1' in status
blocked['seccomp']='Seccomp:\\t2' in status
blocked['credentials']=not any(k in os.environ for k in ('AWS_SECRET_ACCESS_KEY','FILQUORA_DATABASE_URL'))
blocked['memory']=int(Path('/sys/fs/cgroup/memory.max').read_text())==1536*1024*1024
blocked['pids']=int(Path('/sys/fs/cgroup/pids.max').read_text())==64
assert all(blocked.values()),blocked
print(json.dumps(blocked))
"""


def main() -> None:
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", "filquora-ocr:part4"], text=True
    ).strip()
    args = command(image, "fq-ocr-profile-" + str(os.getpid()), visual=True)
    # Replace only the entry point to measure the fixed isolation profile.
    args = args[:-1] + ["--entrypoint", "python", image, "-c", PROBE]
    output = subprocess.check_output(args, text=True, timeout=30)
    print(output.strip())


if __name__ == "__main__":
    main()
