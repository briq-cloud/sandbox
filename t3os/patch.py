"""The few changes to the files of t3os, each of which must still find its text."""

from pathlib import Path


def patch(path: str, old: str, new: str) -> None:
    file = Path(path)
    text = file.read_text()
    if text.count(old) != 1:
        raise SystemExit(f"patch: expected once in {path}: {old!r}")
    file.write_text(text.replace(old, new))


SPACE = "/usr/local/bin/t3os-space"
MCP = "/usr/local/lib/t3os/desktop_mcp.py"

# A viewer must not receive what is copied on a screen.
patch(SPACE, '"-AcceptSetDesktopSize=0",', '"-AcceptSetDesktopSize=0", "-SendCutText=0",')

# A restart of the briq ends the screens, and a cold boot also empties /tmp, where t3os keeps which
# session has which screen. Note the session beside each browser profile, keep the profile under it,
# and give it back, with Chrome, when the session continues.
patch(SPACE, '''def daemon() -> None:''', '''def keep(n: int, key: str) -> None:
    profile = f"{HOME}/.cache/t3os/spaces/{n}/chrome"
    kept = f"{HOME}/.cache/t3os/kept/{key}"
    if os.path.isdir(profile) and re.fullmatch(r"[A-Za-z0-9-]{1,64}", key):
        shutil.rmtree(kept, ignore_errors=True)
        os.makedirs(os.path.dirname(kept), mode=0o700, exist_ok=True)
        os.rename(profile, kept)
        os.utime(kept)


def keep_all() -> None:
    # A profile whose session has not come back for a week goes, with its sign-ins.
    for path in glob.glob(f"{HOME}/.cache/t3os/kept/*"):
        if time.time() - os.path.getmtime(path) > 7 * 86400:
            shutil.rmtree(path, ignore_errors=True)
    for path in glob.glob(f"{HOME}/.cache/t3os/spaces/*/session"):
        with contextlib.suppress(OSError, ValueError), open(path) as f:
            keep(int(os.path.basename(os.path.dirname(path))), f.read())


def restore(n: int, key: str) -> bool:
    """True if screen n got a profile whose Chrome was running when the briq stopped."""
    kept = f"{HOME}/.cache/t3os/kept/{key}"
    if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", key) or not os.path.isdir(kept):
        return False
    profile = f"{HOME}/.cache/t3os/spaces/{n}/chrome"
    os.rename(kept, profile)
    for lock in glob.glob(f"{profile}/Singleton*"):
        os.remove(lock)
    with contextlib.suppress(OSError, ValueError, KeyError):
        with open(f"{profile}/Default/Preferences") as f:
            preferences = json.load(f)
        if preferences["profile"]["exit_type"] != "Normal":
            # Else Chrome asks "Restore pages?" and opens an empty tab.
            preferences["profile"]["exit_type"] = "Normal"
            with open(f"{profile}/Default/Preferences", "w") as f:
                json.dump(preferences, f)
            return True
    return False


def daemon() -> None:''')
patch(SPACE, '''    shutil.rmtree(f"{HOME}/.cache/t3os/spaces", ignore_errors=True)  # their Chrome profiles''',
      '''    keep_all()
    shutil.rmtree(f"{HOME}/.cache/t3os/spaces", ignore_errors=True)  # their Chrome profiles''')
patch(SPACE, '''        gpu = sorted(glob.glob("/dev/dri/renderD*"))[:1]
''', '''        gpu = sorted(glob.glob("/dev/dri/renderD*"))[:1]
        with open(f"{HOME}/.cache/t3os/spaces/{n}/session", "w") as f:
            f.write(key)  # before the profile moves here, so that a cold boot always finds it again
        reopen = restore(n, key)
''')
patch(SPACE, '''        in_space(n, "/usr/local/lib/t3os/panel", "agent")
''', '''        in_space(n, "/usr/local/lib/t3os/panel", "agent")
        if reopen:
            in_space(n, "google-chrome", f"--user-data-dir={HOME}/.cache/t3os/spaces/{n}/chrome",
                     "--restore-last-session", "--force-dark-mode", "--password-store=basic",
                     "--no-first-run", "--no-default-browser-check")
''')

patch(MCP, 'return told(f"started. Read output with: journalctl --user -u {unit}" if unit else "started")',
      'return told(f"started. Read output with: cat /tmp/t3os-units/{unit}.log" if unit else "started")')
patch(MCP, '''    if shared_on_tailnet(port):
        watch = f"To watch: vnc://{host}:{port} on the tailnet (without one, SSH tunnel to port {port})"
    else:
        watch = ("Could not confirm Tailscale sharing. To watch, use an SSH tunnel "
                 f"(`ssh -o ExitOnForwardFailure=yes -L {port}:localhost:{port} {host}`, then `vnc://localhost:{port}`)")
    return told(f"Private screen: space {s['n']}, DISPLAY={d}. {shell} {watch}, or t3os on the "
                f"main screen. The screen stops 30 minutes after this session ends.")''',
      '''    return told(f"Private screen: space {s['n']}, DISPLAY={d}. {shell} A person watches it and "
                f"takes it over on the screens page of this briq (/screens on the briq's URL). "
                f"The screen stops 30 minutes after this session ends.")''')
