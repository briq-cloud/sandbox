#!/usr/bin/python3
"""The web side of a t3os briq.

Port 8080, the briq's URL: the screens page, take-over, and T3 Code behind it.
Port 8081, published on its own URL when wanted: the same screens, to watch only. The X server
itself refuses input there, because it signs in with the view-only password.

Only the briq's URL reaches these ports: a connection is accepted from the gateway, where briq's
router comes from after it checked the URL's token, and from inside the briq. Other briqs of a
stack are refused.
"""

import asyncio
import json
import os
import socket
import struct
import urllib.parse
import urllib.request
from importlib.machinery import SourceFileLoader

import aiohttp
from aiohttp import WSMsgType, web

HOME = os.path.expanduser("~")
RUN = "/run/t3os-briq"
APP = "/opt/t3os-briq"
T3 = "127.0.0.1:3773"
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
       "transfer-encoding", "upgrade", "host", "content-length"}
PAGE_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}

# t3os-space has the VNC sign-in and the list of screens.
space = SourceFileLoader("t3os_space", "/usr/local/bin/t3os-space").load_module()


def gateway() -> str:
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000":
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    return "127.0.0.1"


ALLOWED = {"127.0.0.1", "::1", gateway()}


def password(view: bool) -> bytes:
    with open(f"{HOME}/.config/t3os/vncpasswd", "rb") as f:
        hidden = f.read(16)
    # vncpasswd hides the two passwords with this fixed key.
    part = hidden[8:] if view else hidden[:8]
    return space.des(bytes([23, 82, 107, 6, 35, 78, 88, 7]), part, encrypt=False)


def not_forwarded(headers) -> set[str]:
    """The headers of one hop: the known ones, and those the Connection header names."""
    return HOP | {name.strip().lower() for value in headers.getall("Connection", []) for name in value.split(",")}


def public_host(request: web.Request) -> str:
    return request.headers.get("X-Forwarded-Host") or request.host


def same_origin(request: web.Request) -> bool:
    """Another briq's page is the same site to a browser, so the URL's cookie goes with its
    requests. Only this briq's own pages may control it."""
    origin = request.headers.get("Origin")
    return bool(origin) and urllib.parse.urlsplit(origin).netloc == public_host(request)


@web.middleware
async def gate(request: web.Request, handler):
    peer = request.transport.get_extra_info("peername") if request.transport else None
    if not peer or peer[0] not in ALLOWED:
        raise web.HTTPForbidden(text="t3os: open this through the URL of the briq\n")
    forwarded = request.headers.get("X-Forwarded-Host")
    # The address of the briq's own URL, for `t3os-briq pair`: not the watch-only one.
    if forwarded and not request.app["view"]:
        with open(f"{RUN}/origin", "w") as f:
            f.write(f"https://{forwarded}\n")
    return await handler(request)


def steps() -> dict:
    try:
        with open(f"{RUN}/state.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def t3_serves() -> bool:
    """T3 Code listens a few seconds before it can answer (503 until then)."""
    try:
        with urllib.request.urlopen(f"http://{T3}/api/auth/session", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


def docker_up() -> bool:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(1)
        return s.connect_ex("/run/docker.sock") == 0


def state() -> dict:
    now = steps()
    if "T3 Code" in now and t3_serves():
        now["T3 Code"] = "ready"
    names = ("Screens", "Google Chrome", "Claude Code", "Desktop tools", "T3 Code")
    ready = all(now.get(n) == "ready" for n in names) and docker_up()
    screens = [{"id": "main", "label": "Main screen"}]
    try:
        live = space.live()
    except (OSError, ValueError, KeyError, SystemExit):
        live = {}
    screens += [{"id": n, "label": label} for n, label in sorted(live.items(), key=lambda s: int(s[0]))]
    return {"ready": ready, "steps": now, "screens": screens}


async def api_state(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(state), headers={"Cache-Control": "no-store"})


async def ready(request: web.Request) -> web.Response:
    now = await asyncio.to_thread(state)
    return web.json_response(now["steps"], status=200 if now["ready"] else 503)


async def vnc(request: web.Request) -> web.StreamResponse:
    view = request.app["view"]
    if not same_origin(request):
        raise web.HTTPForbidden(text="t3os: not this briq's page\n")
    screen = request.match_info["screen"]
    if screen == "main":
        port = 5999
    elif screen.isdigit() and screen in {s["id"] for s in (await asyncio.to_thread(state))["screens"]}:
        port = space.port(int(screen))
    else:
        raise web.HTTPNotFound(text="t3os: no such screen\n")
    ws = web.WebSocketResponse(protocols=("binary",), max_msg_size=4 << 20, heartbeat=30)
    await ws.prepare(request)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        # Sign in to the X server here, so that no screen password ever reaches a browser.
        await reader.readexactly(12)
        writer.write(b"RFB 003.008\n")
        await reader.readexactly((await reader.readexactly(1))[0])
        writer.write(b"\x02")  # VncAuth
        writer.write(space.des(password(view), await reader.readexactly(16), encrypt=True))
        if any(await reader.readexactly(4)):
            raise web.HTTPBadGateway()

        pending = bytearray()

        async def take(size: int) -> bytes:
            while len(pending) < size:
                message = await ws.receive()
                if message.type != WSMsgType.BINARY:
                    raise ConnectionError("the viewer left")
                pending.extend(message.data)
            data = bytes(pending[:size])
            del pending[:size]
            return data

        await ws.send_bytes(b"RFB 003.008\n")
        await take(12)
        await ws.send_bytes(b"\x01\x01")  # one way in: none, the URL was checked
        await take(1)
        await ws.send_bytes(b"\x00\x00\x00\x00")
        await take(1)
        writer.write(b"\x01" + bytes(pending))  # shared with other viewers
        pending.clear()

        async def down() -> None:
            while data := await reader.read(65536):
                await ws.send_bytes(data)
            await ws.close()

        down_task = asyncio.create_task(down())
        try:
            async for message in ws:
                if message.type != WSMsgType.BINARY:
                    break
                writer.write(message.data)
                await writer.drain()
        finally:
            down_task.cancel()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        writer.close()
    return ws


async def page(request: web.Request) -> web.Response:
    with open(f"{APP}/web/index.html") as f:
        html = f.read().replace("{{mode}}", "view" if request.app["view"] else "control")
    return web.Response(text=html, content_type="text/html", headers=PAGE_HEADERS)


async def open_t3(request: web.Request) -> web.Response:
    """One button: a fresh one-time pairing code for this browser, and T3 Code opens paired."""
    if not same_origin(request):
        raise web.HTTPForbidden(text="t3os: not this briq's page\n")
    process = await asyncio.create_subprocess_exec(
        "t3", "auth", "pairing", "create", "--base-dir", f"{HOME}/.t3", "--ttl", "5m", "--label", "screens page",
        "--json", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(process.communicate(), 30)
    if process.returncode:
        raise web.HTTPServiceUnavailable(text="t3os: T3 Code is not ready yet\n")
    token = json.loads(out[out.index(b"{"):])["credential"]
    raise web.HTTPSeeOther(f"/pair#token={urllib.parse.quote(token)}", headers={"Cache-Control": "no-store"})


async def proxy(request: web.Request) -> web.StreamResponse:
    """Everything else is T3 Code, which has its own pairing and sessions."""
    # Another briq's page is the same site to a browser: it may read nothing here, and change nothing.
    changes = request.method not in ("GET", "HEAD", "OPTIONS")
    if changes and request.headers.get("Origin") and not same_origin(request):
        raise web.HTTPForbidden(text="t3os: not this briq's page\n")
    skip = not_forwarded(request.headers)
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in skip]
    headers.append(("Host", public_host(request)))
    if request.content_length is not None:
        headers.append(("Content-Length", str(request.content_length)))
    url = f"http://{T3}{request.raw_path}"
    session: aiohttp.ClientSession = request.app["client"]
    try:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await proxy_websocket(request, session, url, headers)
        async with session.request(request.method, url, headers=headers, allow_redirects=False,
                                   data=request.content if request.body_exists else None) as upstream:
            response = web.StreamResponse(status=upstream.status, reason=upstream.reason)
            skip = not_forwarded(upstream.headers) - {"content-length"}
            for k, v in upstream.headers.items():
                if k.lower() not in skip:
                    response.headers.add(k, v)
            response.headers.add("X-Frame-Options", "SAMEORIGIN")
            response.headers.add("Content-Security-Policy", "frame-ancestors 'self'")
            await response.prepare(request)
            async for chunk in upstream.content.iter_any():
                await response.write(chunk)
            await response.write_eof()
            return response
    except aiohttp.WSServerHandshakeError as e:  # T3 Code said no, for example before pairing
        return web.Response(status=e.status)
    except aiohttp.ClientConnectionError:
        raise web.HTTPBadGateway(text="t3os: T3 Code is not running yet\n") from None


async def proxy_websocket(request, session, url, headers) -> web.StreamResponse:
    if request.headers.get("Origin") and not same_origin(request):
        raise web.HTTPForbidden(text="t3os: not this briq's page\n")
    protocols = [p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
    headers = [(k, v) for k, v in headers if not k.lower().startswith("sec-websocket")]
    async with session.ws_connect(url, headers=headers, protocols=protocols, max_msg_size=0,
                                  autoping=False) as upstream:
        ws = web.WebSocketResponse(protocols=[upstream.protocol] if upstream.protocol else [],
                                   max_msg_size=0, autoping=False)
        await ws.prepare(request)

        async def pipe(source, sink) -> None:
            async for message in source:
                if message.type == WSMsgType.TEXT:
                    await sink.send_str(message.data)
                elif message.type == WSMsgType.BINARY:
                    await sink.send_bytes(message.data)
                elif message.type == WSMsgType.PING:
                    await sink.ping(message.data)
                elif message.type == WSMsgType.PONG:
                    await sink.pong(message.data)
            await sink.close()

        tasks = [asyncio.create_task(pipe(ws, upstream)), asyncio.create_task(pipe(upstream, ws))]
        _, waiting = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in waiting:
            task.cancel()
        await ws.close()
        return ws


async def root(request: web.Request) -> web.StreamResponse:
    # T3 Code loads "/" again from its own pages, for example after pairing. A visit from
    # anywhere else, the briq's URL first of all, opens the screens.
    if request.headers.get("Sec-Fetch-Site") == "same-origin":
        return await proxy(request)
    raise web.HTTPFound("/screens")


def application(view: bool) -> web.Application:
    app = web.Application(middlewares=[gate], client_max_size=0)
    app["view"] = view
    app.router.add_get("/screens", page)
    app.router.add_get("/_t3os/api/state", api_state)
    app.router.add_get("/_t3os/vnc/{screen}", vnc)
    app.router.add_static("/_t3os/novnc", f"{APP}/novnc")
    app.router.add_static("/_t3os/web", f"{APP}/web")
    app.router.add_static("/_t3os/fonts", "/usr/local/share/fonts/t3os")
    if view:
        app.router.add_get("/", page)
        return app
    app.router.add_get("/_t3os/ready", ready)
    app.router.add_post("/_t3os/t3", open_t3)
    app.router.add_get("/", root)
    app.router.add_route("*", "/{path:.*}", proxy)

    async def client(app: web.Application):
        # The headers of the browser only: an added Accept-Encoding would get it bytes it cannot read.
        app["client"] = aiohttp.ClientSession(auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar(),
                                              skip_auto_headers=("Accept", "Accept-Encoding", "User-Agent"),
                                              timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
        yield
        await app["client"].close()

    app.cleanup_ctx.append(client)
    return app


async def main() -> None:
    for view, port in ((False, 8080), (True, 8081)):
        # Bodies go to T3 Code as they came, compressed ones too.
        runner = web.AppRunner(application(view), access_log=None, shutdown_timeout=2, auto_decompress=False)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
