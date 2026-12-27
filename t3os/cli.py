#!/usr/bin/python3
"""t3os-briq: what a person or an agent asks this briq about itself.

  t3os-briq status            what is installed and running, and the screens
  t3os-briq pair              a one-time T3 Code pairing link (5 minutes)
  t3os-briq restart-screens   closes every agent screen and starts the screens service again
"""

import json
import os
import signal
import subprocess
import sys
import urllib.request

HOME = "/home/agent"
RUN = "/run/t3os-briq"


def agent(*argv: str) -> None:
    if os.getuid() == 0:
        argv = ("runuser", "-u", "agent", "--", "env", f"HOME={HOME}", *argv)
    os.execvp(argv[0], argv)


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "status":
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/_t3os/api/state", timeout=10) as r:
                state = json.load(r)
        except OSError as e:
            sys.exit(f"the screens server does not answer: {e}")
        for name, status in state["steps"].items():
            print(f"{name}: {status}")
        print(f"ready: {'yes' if state['ready'] else 'no'}")
        for screen in state["screens"]:
            print(f"screen {screen['id']}: {screen['label']}")
    elif command == "pair":
        try:
            with open(f"{RUN}/origin") as f:
                origin = f.read().strip()
        except OSError:
            origin = ""
        base = ["--base-url", origin] if origin else []
        agent("t3", "auth", "pairing", "create", "--base-dir", f"{HOME}/.t3", "--ttl", "5m", *base)
    elif command == "restart-screens":
        # The supervisor starts it again.
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    argv = f.read().split(b"\0")
            except OSError:
                continue
            if argv[1:3] == [b"/usr/local/bin/t3os-space", b"daemon"]:
                os.kill(int(pid), signal.SIGTERM)
                print("screens service restarted")
                return
        sys.exit("the screens service is not running")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
