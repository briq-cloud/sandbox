"""Plays one agent session against the desktop MCP server, as Claude Code does: opens a page on
its own screen (or none, to see what is already there), saves a screenshot, and holds the session until /tmp/agents.stop exists."""
import base64, json, os, subprocess, sys, time
name, url = sys.argv[1], sys.argv[2]
p = subprocess.Popen(["/usr/bin/python3", "/usr/local/lib/t3os/desktop_mcp.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     env={**os.environ, "CLAUDE_CODE_SESSION_ID": name}, cwd="/home/agent/code", text=True)
n = 0
def call(method, params):
    global n
    n += 1
    p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n"); p.stdin.flush()
    return json.loads(p.stdout.readline())["result"]
def tool(tname, **args):
    r = call("tools/call", {"name": tname, "arguments": args})
    for c in r["content"]:
        if c["type"] == "text": print(tname, "->", c["text"], flush=True)
        else: open(f"/tmp/{name}.png", "wb").write(base64.b64decode(c["data"]))
call("initialize", {})
tool("screen_info")
if url:  # empty: only what the screen already shows
    tool("open_url", url=url)
tool("wait", seconds=6)
tool("screenshot")
tool("windows")
while not os.path.exists("/tmp/agents.stop"):
    time.sleep(1)
