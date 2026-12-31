#!/usr/bin/python3
"""The process of a t3os briq. It prepares the volume, makes this briq's own screen password,
starts the screens, the screens page, T3 Code and Docker, gets Google Chrome and Claude Code on
the first boot, and starts again whatever stops.

Runs as root. Everything an agent or a person drives runs as `agent`.
"""

import contextlib
import glob
import hashlib
import json
import os
import pwd
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

USER = "agent"
HOME = f"/home/{USER}"
RUN = "/run/t3os-briq"
STATE = f"{RUN}/state.json"
LOGS = "/var/log/t3os-briq"
CGROUP = "/sys/fs/cgroup"
MCP = ["/usr/bin/python3", "/usr/local/lib/t3os/desktop_mcp.py"]
# There from a new volume until T3 Code has its first project.
PROJECT_PENDING = f"{HOME}/.config/t3os/first-project"
CHROME = "/opt/google/chrome/chrome"
CHROME_URL = "https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
# Google's package, kept from the unpacking of its files until dpkg knows about them.
CHROME_DEB = "/var/cache/t3os-briq/google-chrome.deb"
VERSIONS = dict(
    line.strip().split("=", 1)
    for line in open("/opt/t3os-briq/versions.env")
    if "=" in line and not line.startswith("#")
)

account = pwd.getpwnam(USER)
steps: dict[str, str] = {}
state_lock = threading.Lock()
stopping = threading.Event()


def say(text: str) -> None:
    print(f"t3os: {text}", flush=True)


def step(name: str, status: str) -> None:
    with state_lock:
        steps[name] = status
        with open(f"{STATE}.new", "w") as f:
            json.dump(steps, f)
        os.chmod(f"{STATE}.new", 0o644)
        os.replace(f"{STATE}.new", STATE)
    say(f"{name}: {status}")


def agent_env(**extra: str) -> dict[str, str]:
    uid = account.pw_uid
    return {
        **os.environ,
        "HOME": HOME,
        "USER": USER,
        "LOGNAME": USER,
        "SHELL": "/bin/bash",
        "LANG": "C.UTF-8",
        "PATH": f"{HOME}/.local/bin:{HOME}/go/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "DISABLE_AUTOUPDATER": "1",
        **extra,
    }


def as_agent(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(argv, user=USER, group=account.pw_gid, extra_groups=os.getgrouplist(USER, account.pw_gid),
                          env=agent_env(), cwd=HOME, **kwargs)


def own(path: str, mode: int = 0o700) -> None:
    os.makedirs(path, exist_ok=True)
    os.chown(path, account.pw_uid, account.pw_gid)
    os.chmod(path, mode)


def prepare() -> None:
    os.makedirs(RUN, exist_ok=True)
    os.chmod(RUN, 0o755)
    # The screens server, which runs as the agent, keeps the public address of the briq here.
    with open(f"{RUN}/origin", "a"):
        os.chown(f"{RUN}/origin", account.pw_uid, account.pw_gid)
    os.makedirs(LOGS, mode=0o700, exist_ok=True)
    # Left by processes that a restart of the briq ended.
    for path in glob.glob("/tmp/.X*-lock") + glob.glob("/tmp/.X11-unix/X*"):
        os.remove(path)
    os.makedirs("/tmp/.X11-unix", exist_ok=True)
    os.chmod("/tmp/.X11-unix", 0o1777)
    own(f"/run/user/{account.pw_uid}")
    # /home is the volume: on a new one the agent's home is not there yet.
    if not os.path.exists(HOME):
        shutil.copytree("/etc/skel", HOME)
        for folder, folders, files in os.walk(HOME):
            for name in [folder, *(os.path.join(folder, f) for f in folders + files)]:
                os.chown(name, account.pw_uid, account.pw_gid, follow_symlinks=False)
    own(HOME, 0o750)
    for path in ("code", ".config", ".config/t3os", ".cache", ".local", ".local/bin", ".codex", ".claude",
                 ".t3", ".t3/userdata"):
        own(f"{HOME}/{path}")
    password()


def password() -> None:
    """This briq's own screen passwords, for the screens server and t3os-space. The second one
    only lets a viewer watch: the X server enforces it."""
    path = f"{HOME}/.config/t3os/vncpasswd"
    if os.path.exists(path) and os.path.getsize(path) == 16:
        return
    alphabet = "abcdefghijkmnopqrstuvwxyz23456789"
    pair = "".join(f"{''.join(secrets.choice(alphabet) for _ in range(8))}\n" for _ in range(2))
    hidden = subprocess.run(["vncpasswd", "-f"], input=pair.encode(), capture_output=True, check=True).stdout
    if len(hidden) != 16:
        raise SystemExit("t3os: vncpasswd did not write two passwords")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(hidden)
    os.chown(path, account.pw_uid, account.pw_gid)


def cgroups() -> None:
    """A group per agent screen, as the systemd slices of t3os, delegated to the agent user."""

    def enable(path: str) -> None:
        with open(f"{path}/cgroup.subtree_control", "w") as f:
            f.write("+memory +pids")

    try:
        enable(CGROUP)
    except OSError:
        # In a container, the top group is not the real root: it can only hand out controllers
        # when it has no process of its own.
        os.makedirs(f"{CGROUP}/init", exist_ok=True)
        with open(f"{CGROUP}/cgroup.procs") as f:
            pids = f.read().split()
        for pid in pids:
            with contextlib.suppress(OSError), open(f"{CGROUP}/init/cgroup.procs", "w") as f:
                f.write(pid)
        enable(CGROUP)
    os.makedirs(f"{CGROUP}/t3os/daemon", exist_ok=True)
    enable(f"{CGROUP}/t3os")
    for path in (f"{CGROUP}/t3os", f"{CGROUP}/t3os/cgroup.procs", f"{CGROUP}/t3os/cgroup.subtree_control"):
        os.chown(path, account.pw_uid, account.pw_gid)


class Service:
    def __init__(self, name: str, argv: list[str], *, root: bool = False, env: dict[str, str] | None = None,
                 cgroup: str | None = None, ready=None) -> None:
        self.name, self.argv, self.root, self.env, self.cgroup = name, argv, root, env or {}, cgroup
        self.process: subprocess.Popen | None = None
        self.started = 0.0
        self.failures = 0
        self.retry_at = 0.0
        self.start()
        if ready:
            for _ in range(600):
                if ready() or self.process.poll() is not None:
                    break
                time.sleep(0.05)

    def start(self) -> None:
        self.started = time.monotonic()
        log = os.open(f"{LOGS}/{self.name}.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        user = {} if self.root else {"user": USER, "group": account.pw_gid,
                                     "extra_groups": os.getgrouplist(USER, account.pw_gid)}
        env = {**os.environ, **self.env} if self.root else agent_env(**self.env)
        cwd = f"{HOME}/code" if not self.root and os.path.isdir(f"{HOME}/code") else "/"
        try:
            self.process = subprocess.Popen(self.argv, env=env, cwd=cwd,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                            start_new_session=True, **user)
        finally:
            os.close(log)
        if self.cgroup:
            with open(f"{self.cgroup}/cgroup.procs", "w") as f:
                f.write(str(self.process.pid))

    def check(self) -> None:
        if self.process.poll() is None:
            return
        if not self.retry_at:  # once for each stop: wait longer after each quick one
            self.failures = 0 if time.monotonic() - self.started > 60 else self.failures + 1
            self.retry_at = self.started + min(2 ** self.failures, 30)
        if time.monotonic() < self.retry_at:
            return
        self.retry_at = 0.0
        say(f"{self.name} stopped ({self.process.returncode}), starting it again")
        try:
            self.start()
        except OSError as e:
            say(f"{self.name} did not start: {e}")


def x_up() -> bool:
    return os.path.exists("/tmp/.X11-unix/X99")


def screens_services() -> list[Service]:
    passwd = f"{HOME}/.config/t3os/vncpasswd"
    main = {"DISPLAY": ":99"}
    return [
        Service("xvnc", ["Xvnc", ":99", "-geometry", "1440x900", "-depth", "24", "-localhost", "-rfbport", "5999",
                         "-SecurityTypes", "VncAuth", "-PasswordFile", passwd, "-AlwaysShared",
                         "-AcceptSetDesktopSize=0", "-SendCutText=0", "-desktop", "t3os main screen"], ready=x_up),
        Service("openbox", ["openbox", "--config-file", "/etc/xdg/t3os/openbox-rc.xml"], env=main),
        Service("panel", ["/usr/local/lib/t3os/panel", "main"], env=main),
        Service("spaces", ["/usr/bin/python3", "/usr/local/bin/t3os-space", "daemon"],
                env={"PATH": f"/opt/t3os-briq/shim:{agent_env()['PATH']}"}, cgroup=f"{CGROUP}/t3os/daemon"),
        Service("screens", ["/usr/bin/python3", "/opt/t3os-briq/screens.py"]),
    ]


def docker_service() -> Service:
    os.makedirs("/etc/docker", exist_ok=True)
    with open("/etc/docker/daemon.json", "w") as f:
        json.dump({"data-root": "/home/.docker"}, f)
    for path in ("/run/docker.pid", "/run/docker/containerd/containerd.pid"):
        if os.path.exists(path):
            os.remove(path)
    return Service("dockerd", ["dockerd"], root=True)


def download(url: str, path: str, sha256: str | None = None) -> None:
    digest = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "t3os-briq"}), timeout=60) as r, \
            open(f"{path}.part", "wb") as f:
        while chunk := r.read(1 << 20):
            digest.update(chunk)
            f.write(chunk)
    if sha256 and digest.hexdigest() != sha256:
        os.remove(f"{path}.part")
        raise RuntimeError(f"{url}: not the expected file")
    os.replace(f"{path}.part", path)


def unpack(url: str, deb: str) -> None:
    """Unpacks the files of a package over / while it downloads, and keeps the package at `deb`."""
    request = urllib.request.Request(url, headers={"User-Agent": "t3os-briq"})
    with urllib.request.urlopen(request, timeout=60) as r, open(f"{deb}.part", "wb") as kept, \
            open(f"{LOGS}/chrome.log", "ab") as log:

        def read(size: int) -> bytes:
            chunk = r.read(size)
            if not chunk:
                raise RuntimeError(f"{url}: the download ended early")
            kept.write(chunk)
            return chunk

        def take(size: int) -> bytes:
            data = b""
            while len(data) < size:
                data += read(size - len(data))
            return data

        if take(8) != b"!<arch>\n":
            raise RuntimeError(f"{url}: not a package")
        while True:
            header = take(60)
            size = int(header[48:58])
            if header.startswith(b"data.tar.xz"):
                break
            take(size + size % 2)
        # The package has entries for / and /usr too: their owners and modes must stay.
        tar = subprocess.Popen(["tar", "-x", "--xz", "--no-overwrite-dir", "--keep-directory-symlink", "-C", "/"],
                               stdin=subprocess.PIPE, stdout=log, stderr=log)
        try:
            while size:
                chunk = read(min(size, 1 << 20))
                tar.stdin.write(chunk)
                size -= len(chunk)
        finally:
            tar.stdin.close()
            tar.wait()
        if tar.returncode:
            raise RuntimeError(f"{url}: did not unpack")
        kept.write(r.read())
    os.replace(f"{deb}.part", deb)


def register_chrome() -> None:
    """Installs the unpacked package with apt: its menu entries, and the source that updates it."""
    if not os.path.exists(CHROME_DEB):
        return
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    with open(f"{LOGS}/chrome.log", "ab") as log:
        # A restart of the briq can cut dpkg short, and it then refuses every install.
        subprocess.run(["dpkg", "--configure", "-a"], env=env, stdout=log, stderr=log)
        apt = ["nice", "apt-get", "install", "-y", "--reinstall", "--no-install-recommends",
               "-o", "DPkg::Lock::Timeout=300", CHROME_DEB]
        # The image has what Chrome needs today. A newer Chrome can need more.
        if subprocess.run(apt, env=env, stdout=log, stderr=log).returncode:
            subprocess.run(["apt-get", "update"], env=env, stdout=log, stderr=log, check=True)
            subprocess.run(apt, env=env, stdout=log, stderr=log, check=True)
    os.remove(CHROME_DEB)


def install_chrome() -> None:
    """Unpacks Chrome, which is enough to run it and much faster than apt. `register_chrome` does
    the rest once the briq is ready."""
    # A .part file is a download or an unpacking that a restart of the briq cut short.
    if not os.path.exists(CHROME_DEB):
        if not os.path.exists(CHROME) or os.path.exists(f"{CHROME_DEB}.part"):
            os.makedirs(os.path.dirname(CHROME_DEB), exist_ok=True)
            unpack(CHROME_URL, CHROME_DEB)
    if not os.path.exists(CHROME) or as_agent([CHROME, "--version"], capture_output=True).returncode:
        register_chrome()  # a library is missing: apt brings it
        as_agent([CHROME, "--version"], capture_output=True, check=True)


def install_claude() -> None:
    link = f"{HOME}/.local/bin/claude"
    if os.path.exists(link):  # on the volume: a `claude update` of the person stays
        return
    version = VERSIONS["CLAUDE_VERSION"]
    folder = f"{HOME}/.local/share/claude/versions"
    for path in (f"{HOME}/.local/share", f"{HOME}/.local/share/claude", folder):
        own(path)
    target = f"{folder}/{version}"
    download(f"https://downloads.claude.ai/claude-code-releases/{version}/linux-x64/claude", target,
             VERSIONS["CLAUDE_SHA256"])
    os.chmod(target, 0o755)
    os.chown(target, account.pw_uid, account.pw_gid)
    if os.path.islink(link):
        os.remove(link)
    os.symlink(target, link)
    os.lchown(link, account.pw_uid, account.pw_gid)


def register_desktop() -> None:
    """The `desktop` MCP server for both agents, in the person's own config, once."""
    config = f"{HOME}/.claude.json"
    registered = False
    if os.path.exists(config):
        with open(config) as f:
            registered = "desktop" in json.load(f).get("mcpServers", {})
    if not registered and os.path.exists(f"{HOME}/.local/bin/claude"):
        as_agent(["claude", "mcp", "add", "--scope", "user", "desktop", "--", *MCP],
                 capture_output=True, check=True, timeout=120)
    codex = f"{HOME}/.codex/config.toml"
    text = ""
    if os.path.exists(codex):
        with open(codex) as f:
            text = f.read()
    if "[mcp_servers.desktop]" not in text:
        # Codex asks before each MCP call and `codex exec` cannot answer. These tools only
        # touch the session's own screen.
        with open(codex, "a") as f:
            f.write(f'\n[mcp_servers.desktop]\ncommand = "{MCP[0]}"\nargs = ["{MCP[1]}"]\n'
                    'default_tools_approval_mode = "approve"\n')
        os.chown(codex, account.pw_uid, account.pw_gid)


def set_up_t3() -> None:
    """T3 Code's settings on a new volume, before it first starts."""
    settings = f"{HOME}/.t3/userdata/settings.json"
    if os.path.exists(settings):
        return
    open(PROJECT_PENDING, "w").close()
    # The briq decides when it sleeps, not T3 Code.
    with open(settings, "w") as f:
        f.write('{"keepAwakeWhileAgentsWork":false}\n')
    os.chown(settings, account.pw_uid, account.pw_gid)


def add_first_project() -> None:
    """A first project, so that a thread can start right away. Added to the running T3 Code, so
    that the briq is ready without waiting for it."""
    if not os.path.exists(PROJECT_PENDING):
        return
    for _ in range(600):
        try:
            with urllib.request.urlopen("http://127.0.0.1:3773/api/auth/session", timeout=2):
                break
        except OSError:
            time.sleep(0.1)
    if as_agent(["t3", "project", "add", f"{HOME}/code", "--base-dir", f"{HOME}/.t3"],
                capture_output=True, timeout=60).returncode == 0:
        os.remove(PROJECT_PENDING)


def attempt(name: str, task) -> None:
    step(name, "installing")
    for wait in (5, 15, 0):
        try:
            task()
        except Exception as e:  # shown on the screens page; the rest of the briq still works
            say(f"{name}: {type(e).__name__}: {e}")
            time.sleep(wait)
        else:
            step(name, "ready")
            return
    step(name, "failed")


def reopen_chrome() -> None:
    """Opens Chrome on the main screen again, with its tabs, if it was open when the briq stopped."""
    profile = f"{HOME}/.config/google-chrome"
    try:
        with open(f"{profile}/Default/Preferences") as f:
            preferences = json.load(f)
        if preferences["profile"]["exit_type"] == "Normal":
            return
        # Else Chrome asks "Restore pages?" and opens an empty tab.
        preferences["profile"]["exit_type"] = "Normal"
        with open(f"{profile}/Default/Preferences", "w") as f:
            json.dump(preferences, f)
    except (OSError, ValueError, KeyError):
        return
    for lock in glob.glob(f"{profile}/Singleton*"):
        os.remove(lock)
    subprocess.Popen(["google-chrome", "--restore-last-session", "--password-store=basic", "--force-dark-mode",
                      "--no-first-run", "--no-default-browser-check"],
                     env=agent_env(DISPLAY=":99"), cwd=HOME, user=USER, group=account.pw_gid,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def keep_time() -> None:
    """A briq that wakes from its memory can have a clock that is behind by the time it slept,
    and sign-ins and certificates then fail. Sets it from the host's clock."""
    try:
        device = os.open("/dev/ptp0", os.O_RDONLY)
    except OSError:
        return
    clock = (~device << 3) | 3
    while not stopping.wait(2):
        try:
            host = time.clock_gettime(clock)
            if abs(host - time.time()) > 30:
                time.clock_settime(time.CLOCK_REALTIME, host)
                say("corrected the clock after a sleep")
        except OSError:
            return


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    if os.path.exists(STATE):
        os.remove(STATE)
    prepare()
    cgroups()
    threading.Thread(target=keep_time, daemon=True).start()
    services = screens_services()
    step("Screens", "ready")
    services.append(docker_service())

    def chrome() -> None:
        attempt("Google Chrome", install_chrome)
        if steps["Google Chrome"] == "ready":
            reopen_chrome()

    def claude() -> None:
        attempt("Claude Code", install_claude)
        attempt("Desktop tools", register_desktop)
        set_up_t3()
        # After Claude Code, so that T3 Code finds it when it looks.
        services.append(Service("t3", ["t3", "serve", "--host", "127.0.0.1", "--port", "3773",
                                       "--base-dir", f"{HOME}/.t3"]))
        step("T3 Code", "starting")
        try:
            add_first_project()
        except Exception as e:  # the person can add one in T3 Code
            say(f"T3 Code: no first project: {type(e).__name__}: {e}")

    installs = [threading.Thread(target=chrome, daemon=True), threading.Thread(target=claude, daemon=True)]
    for thread in installs:
        thread.start()

    def register() -> None:
        for thread in installs:
            thread.join()
        try:
            register_chrome()
        except Exception as e:  # Chrome runs from its files; the next boot tries again
            say(f"Google Chrome: not registered: {type(e).__name__}: {e}")

    threading.Thread(target=register, daemon=True).start()
    while not stopping.wait(0.5):
        for service in list(services):
            service.check()
    for service in services:
        if service.process.poll() is None:
            service.process.terminate()
    deadline = time.monotonic() + 8
    for service in services:
        try:
            service.process.wait(max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            service.process.kill()


if __name__ == "__main__":
    sys.exit(main())
