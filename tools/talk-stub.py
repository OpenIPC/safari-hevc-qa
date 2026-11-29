#!/usr/bin/env python3
"""Stand-ins for a camera and the share host, for Safari's half of Talk on a
plain-HTTP camera (OpenIPC/majestic-webui#762).

Three listeners, all on this machine:

  http://<lan-ip>:8080/opener.html   the camera's page: plain HTTP on an
                                     address that is not loopback, so Safari
                                     treats it as insecure, as it does a
                                     camera's. It loads the WebUI's real
                                     preview-talk-relay.js from --webui.
  ws://<lan-ip>:8080/ws/webrtc       the camera's signalling. An aiortc peer
                                     answers the offer two-way, as majestic
                                     does, and counts the audio frames that
                                     arrive.
  https://talk.share.openipc.cloud/  the share host, passed with its Host to
                                     the website's real share role on
                                     --share (127.0.0.1:3004). The name points
                                     at 127.0.0.1 through /etc/hosts and the
                                     certificate is trusted in the keychain,
                                     so Safari sees a secure page.

GET /stub/state (on 8080) is what the driver reads: sockets opened and still
open, sessions, audio frames received, and the camera's candidates.
"""
import argparse
import asyncio
import json
import logging
import os
import ssl
import time

from aiohttp import ClientSession, WSMsgType, web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack, MediaStreamError
from aiortc.sdp import candidate_from_sdp

STATE = {"sockets": 0, "open": 0, "sessions": 0, "connected": 0, "frames": 0,
         "first_frame_at": None, "last_frame_at": None, "candidates": [], "errors": []}
T0 = time.time()


def now():
    return round(time.time() - T0, 1)


async def consume(track):
    try:
        while True:
            await track.recv()
            STATE["frames"] += 1
            STATE["last_frame_at"] = now()
            if STATE["first_frame_at"] is None:
                STATE["first_frame_at"] = now()
    except MediaStreamError:
        return


async def ws_webrtc(request):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    STATE["sockets"] += 1
    STATE["open"] += 1
    pc = None
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                m = json.loads(msg.data)
            except ValueError:
                continue
            req = m.get("req")
            if req == "offer":
                if pc:
                    await pc.close()
                # No STUN: the camera end offers its host candidates only.
                pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
                STATE["sessions"] += 1

                @pc.on("track")
                def on_track(track):
                    if track.kind == "audio":
                        asyncio.ensure_future(consume(track))

                @pc.on("connectionstatechange")
                async def on_state(p=pc):
                    if p.connectionState == "connected":
                        STATE["connected"] += 1

                await pc.setRemoteDescription(RTCSessionDescription(m["data"], "offer"))
                # Two-way, as majestic answers a microphone: our own silence back.
                pc.addTrack(AudioStreamTrack())
                await pc.setLocalDescription(await pc.createAnswer())
                sdp = pc.localDescription.sdp
                STATE["candidates"] = [l.split()[4] for l in sdp.splitlines() if l.startswith("a=candidate:")]
                await ws.send_str(json.dumps({"reply": "answer", "data": sdp}))
            elif req == "candidate" and pc and m.get("data"):
                line = m["data"]
                try:
                    c = candidate_from_sdp(line.split(":", 1)[1] if line.startswith("candidate:") else line)
                    c.sdpMid = "0"
                    await pc.addIceCandidate(c)
                except Exception as e:  # an mDNS name, say
                    STATE["errors"].append("candidate %s: %s" % (line.split()[4:5], e))
    finally:
        STATE["open"] -= 1
        if pc:
            await pc.close()
    return ws


async def state(request):
    return web.json_response(STATE)


def opener_app(webui, here):
    app = web.Application()
    app.router.add_get("/ws/webrtc", ws_webrtc)
    app.router.add_get("/stub/state", state)
    app.router.add_static("/a/", os.path.join(webui, "www", "a"))
    app.router.add_static("/", os.path.join(here, "web", "talk"))
    return app


def share_app(share):
    # A stand-in for the openipc.kz nginx: TLS here, the request on with its Host.
    async def proxy(request):
        async with ClientSession(auto_decompress=False) as s:
            hdrs = {k: v for k, v in request.headers.items() if k.lower() not in ("connection", "keep-alive")}
            async with s.get("http://%s%s" % (share, request.path_qs), headers=hdrs, allow_redirects=False) as r:
                body = await r.read()
                out = web.Response(status=r.status, body=body)
                for k, v in r.headers.items():
                    if k.lower() not in ("connection", "transfer-encoding", "content-length", "content-encoding"):
                        out.headers[k] = v
                return out
    app = web.Application()
    app.router.add_route("GET", "/{tail:.*}", proxy)
    return app


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--webui", required=True)
    ap.add_argument("--share", default="127.0.0.1:3004")
    ap.add_argument("--cert", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--https-port", type=int, default=443)
    a = ap.parse_args()
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r1 = web.AppRunner(opener_app(a.webui, here))
    await r1.setup()
    await web.TCPSite(r1, "0.0.0.0", 8080).start()
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(a.cert, a.key)
    r2 = web.AppRunner(share_app(a.share))
    await r2.setup()
    await web.TCPSite(r2, "127.0.0.1", a.https_port, ssl_context=ctx).start()
    print("stub up", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main())
