"""Sends a pointer move through the screens server and reads where the X pointer went."""
import asyncio, struct, subprocess, aiohttp

async def move(port, screen, x, y):
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(f"http://127.0.0.1:{port}/_t3os/vnc/{screen}", protocols=["binary"],
                                headers={"Origin": f"http://127.0.0.1:{port}"}) as ws:
            buf = bytearray()
            async def take(n):
                while len(buf) < n: buf.extend((await ws.receive()).data)
                d = bytes(buf[:n]); del buf[:n]; return d
            await take(12); await ws.send_bytes(b"RFB 003.008\n"); await take(2)
            await ws.send_bytes(b"\x01"); await take(4); await ws.send_bytes(b"\x01")
            head = await take(24); await take(struct.unpack(">I", head[20:24])[0])
            await ws.send_bytes(struct.pack(">BBHH", 5, 0, x, y))
            await ws.send_bytes(struct.pack(">BBHI", 4, 1, 0, 0xffe1) + struct.pack(">BBHI", 4, 0, 0, 0xffe1))
            await asyncio.sleep(0.7)

def pointer():
    return subprocess.run(["runuser", "-u", "agent", "--", "env", "DISPLAY=:101", "xdotool", "getmouselocation"], capture_output=True, text=True).stdout.split()[:2]

async def main():
    for port, name in ((8080, "control"), (8081, "view-only")):
        subprocess.run(["runuser", "-u", "agent", "--", "env", "DISPLAY=:101", "xdotool", "mousemove", "10", "10"])
        await move(port, 1, 333, 222)
        print(name, port, "pointer after a client moved it to 333,222:", pointer())

asyncio.run(main())
