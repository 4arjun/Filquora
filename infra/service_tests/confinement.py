"""Execute a benign conformance check under the same broker-generated Docker profile."""

import os
import subprocess
from uuid import uuid4

from filquora_worker.launcher import command


def main() -> None:
    profile = command(os.environ["FQ_SANDBOX_IMAGE"], "fq-proof-" + uuid4().hex)
    check = """
import errno, fcntl, os, socket, resource
from pathlib import Path
assert os.getuid()==65534
flags=dict(l.split(':',1) for l in Path('/proc/self/status').read_text().splitlines() if ':' in l)
assert int(flags['CapEff'],16)==0 and int(flags['NoNewPrivs'])==1 and int(flags['Seccomp'])==2
assert not any(k.startswith(('FQ_','AWS_','FILQUORA_','MINIO_','POSTGRES_')) for k in os.environ)
assert all(not Path(p).exists() for p in ('/var/run/docker.sock','/work','/vault','/launcher'))
cg=Path('/sys/fs/cgroup')
assert int((cg/'memory.max').read_text())==768<<20
assert int((cg/'memory.swap.max').read_text())==0
assert int((cg/'pids.max').read_text())==24
quota,period=map(int,(cg/'cpu.max').read_text().split())
assert quota==period and resource.getrlimit(resource.RLIMIT_CPU)==(80,85)
disk=os.statvfs('/tmp')
assert disk.f_blocks*disk.f_frsize<=272<<20
assert os.statvfs('/').f_flag & os.ST_RDONLY
with socket.socket() as sock:
    sock.settimeout(1)
    assert sock.connect_ex(('192.0.2.1',443))==errno.ENETUNREACH
with os.fdopen(os.memfd_create('check',os.MFD_ALLOW_SEALING),'w+b',buffering=0) as f:
    fcntl.fcntl(f,fcntl.F_ADD_SEALS,fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL)
    try: f.write(b'x')
    except PermissionError: pass
    else: raise AssertionError('writable input')
print('Sandbox user, network denial, sealed input, mount isolation, seccomp, CPU, memory, PID and scratch limits passed.')
"""
    subprocess.run([*profile[:-2], "-c", check], check=True, timeout=30)


if __name__ == "__main__":
    main()
