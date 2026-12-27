#!/usr/bin/python3
"""The two systemd calls of t3os-space, on cgroups: a briq has no systemd.

`systemd-run --slice=S ... -- argv` starts argv in the cgroup S, and `systemctl --user stop S`
kills everything in it. Only the t3os-space daemon has these on its PATH.
"""

import fnmatch
import os
import subprocess
import sys
import time

ROOT = "/sys/fs/cgroup/t3os"
LOGS = "/tmp/t3os-units"


def write(path: str, value: str) -> None:
    with open(path, "w") as f:
        f.write(value)


def run(args: list[str]) -> int:
    env, cwd, unit, slice_ = dict(os.environ), None, None, ""
    while args:
        arg = args.pop(0)
        if arg == "--":
            break
        if arg.startswith("--slice="):
            slice_ = arg.partition("=")[2]
        elif arg.startswith("--working-directory="):
            cwd = arg.partition("=")[2]
        elif arg.startswith("--unit="):
            unit = os.path.basename(arg.partition("=")[2])
        elif arg == "-E":
            name, _, value = args.pop(0).partition("=")
            env[name] = value
    group = f"{ROOT}/{os.path.basename(slice_)}"
    if not os.path.isdir(group):
        os.makedirs(group)
        # A browser that runs away is stopped inside its screen, not the whole briq.
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        write(f"{group}/memory.max", str(min(6 << 30, total * 3 // 4)))
    os.makedirs(LOGS, mode=0o700, exist_ok=True)
    with open(f"{LOGS}/{unit or os.path.basename(slice_) + '.log'}{'.log' if unit else ''}", "ab") as log:
        subprocess.Popen(args, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True,
                         preexec_fn=lambda: write(f"{group}/cgroup.procs", str(os.getpid())))
    return 0


def stop(pattern: str) -> int:
    for name in fnmatch.filter(os.listdir(ROOT), os.path.basename(pattern)):
        group = f"{ROOT}/{name}"
        write(f"{group}/cgroup.kill", "1")
        for _ in range(100):
            try:
                os.rmdir(group)
                break
            except OSError:
                time.sleep(0.05)
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if os.path.basename(sys.argv[0]) == "systemd-run":
        sys.exit(run(args))
    if args[:2] == ["--user", "stop"] and len(args) == 3:
        sys.exit(stop(args[2]))
    sys.exit("no systemd in this briq")
