import asyncio
import hashlib
import json
import os
import ssl
import unittest

import aiohttp
import trustme
from aiohttp.test_utils import TestServer
from websockets.asyncio.server import serve

from media import media_app
from rpc import RPC
from server import bridge
from service import PROFILE, Failure, Service
from tests.test_local import library


def message(method, params):
    return json.dumps({"id": 1, "jsonrpc": "2.0", "method": method, "params": params})


class Integration(unittest.IsolatedAsyncioTestCase):
    async def test_reconnect_and_tool_errors(self):
        svc = Service(library(self))
        for _ in range(2):
            rpc = RPC(svc)
            listing = message("tools/list", {})
            self.assertEqual((await rpc.reply(listing))["error"]["code"], -32002)
            init = await rpc.reply(
                message("initialize", {"protocolVersion": "2024-11-05"})
            )
            self.assertEqual(init["result"]["protocolVersion"], "2024-11-05")
            await rpc.reply('{"jsonrpc":"2.0","method":"notifications/initialized"}')
            tools = (await rpc.reply(listing))["result"]["tools"]
            self.assertEqual(
                [t["name"] for t in tools], ["music.search", "music.authorize"]
            )
            args = {"request_id": "r", "track_id": "missing"}
            call = message("tools/call", {"name": "music.authorize", "arguments": args})
            result = (await rpc.reply(call))["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(
                json.loads(result["content"][0]["text"]),
                {"ok": False, "code": "NOT_FOUND", "retryable": False},
            )
            bad = message("tools/call", {"name": "music.play", "arguments": {}})
            self.assertEqual((await rpc.reply(bad))["error"]["code"], -32602)

    async def test_wss_to_pcm(self):
        ca = trustme.CA()
        host = ca.issue_cert("127.0.0.1")
        device = ca.issue_cert("device")
        client = ssl.create_default_context()
        ca.configure_trust(client)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        host.configure_cert(server)
        svc = Service(library(self), media=True)
        calls = []

        async def gateway(ws):
            async def rpc(method, **params):
                await ws.send(message(method, params))
                return json.loads(await ws.recv())["result"]

            async def call(name, **args):
                r = await rpc("tools/call", name=name, arguments=args)
                return json.loads(r["content"][0]["text"])

            await rpc("initialize", protocolVersion="2024-11-05")
            await ws.send('{"jsonrpc":"2.0","method":"notifications/initialized"}')
            calls.extend(t["name"] for t in (await rpc("tools/list"))["tools"])
            self.assertTrue(
                (await call("music.search", query="a"))["needs_clarification"]
            )
            self.assertEqual((await call("music.search", query="zzzzz"))["items"], [])
            found = await call("music.search", query="Звезда", artist="Кино")
            self.assertFalse(found["needs_clarification"])
            (track,) = found["items"]
            self.assertEqual(track["artist"], "Кино")
            auth = await call(
                "music.authorize", request_id="r1", track_id=track["track_id"]
            )
            calls.append(
                {
                    "name": "self.music.play",
                    "arguments": dict(
                        **auth["track"],
                        profile=auth["profile"],
                        request_id="play1",
                        playback_id=auth["playback_id"],
                    ),
                }
            )

        async with serve(gateway, "127.0.0.1", 0, ssl=server) as endpoint:
            port = endpoint.sockets[0].getsockname()[1]
            await asyncio.wait_for(
                bridge(svc, f"wss://127.0.0.1:{port}/mcp/?token=test", client), 5
            )
        self.assertEqual(calls[:2], ["music.search", "music.authorize"])
        args = calls[2]["arguments"]
        self.assertEqual(args["profile"], PROFILE)
        pid = args["playback_id"]
        self.assertEqual(
            (await svc.authorize("r1", args["track_id"]))["playback_id"], pid
        )
        with self.assertRaisesRegex(Failure, "CONFLICT"):
            await svc.authorize("r1", "different")
        der = ssl.PEM_cert_to_DER_cert(device.cert_chain_pems[0].bytes().decode())
        pin = hashlib.sha256(der).hexdigest()
        media = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        host.configure_cert(media)
        ca.configure_trust(media)
        media.verify_mode = ssl.CERT_REQUIRED
        app = TestServer(media_app(svc, pin))
        await app.start_server(ssl=media)
        self.addAsyncCleanup(app.close)
        async with aiohttp.ClientSession() as http:
            url = app.make_url("/v1/playbacks/" + pid + "/audio")
            other = ssl.create_default_context()
            ca.configure_trust(other)
            ca.issue_cert("other").configure_cert(other)
            device.configure_cert(client)
            async with http.get(url, ssl=other) as r:
                self.assertEqual(r.status, 403)
            async with http.get(url, ssl=client, params={"start_ms": 0}) as r:
                self.assertEqual(r.status, 200)
                full = await r.read()
                self.assertEqual(len(full), 1280)
            async with http.get(url, ssl=client, params={"start_ms": 20}) as r:
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers["X-Start-Ms"], "20")
                self.assertEqual(r.headers["X-Audio-Profile"], PROFILE)
                self.assertNotIn("Transfer-Encoding", r.headers)
                self.assertEqual(r.content_length, 640)
                tail = await r.read()
                self.assertEqual(tail, b"\x12\x34" + bytes(638))
                self.assertEqual(full[640:], tail)
            if exe := os.getenv("MUSIC_HOST_TEST"):
                proc = await asyncio.create_subprocess_exec(
                    exe, "--fixture", stdin=asyncio.subprocess.PIPE
                )
                await asyncio.wait_for(
                    proc.communicate(json.dumps(args).encode() + b"\n" + full + tail),
                    10,
                )
                self.assertEqual(proc.returncode, 0)
            async with http.get(url, ssl=client, params={"start_ms": 1}) as r:
                self.assertEqual(r.status, 416)
            svc.grants["r1"].expires = 0
            async with http.get(url, ssl=client) as r:
                self.assertEqual(r.status, 410)
            await svc.authorize("r2", args["track_id"])
            async with http.get(url, ssl=client) as r:
                self.assertEqual(r.status, 410)

    async def test_validation(self):
        rpc = RPC(Service(library(self)))
        rpc.ready = True
        for args in (
            {"query": "a", "limit": True},
            {"query": "я" * 97},
            {"query": "https://example.org"},
            {"query": "x", "url": "url"},
            {"query": "x\n"},
            {"query": None},
            {"query": "  "},
        ):
            res = await rpc.reply(
                message("tools/call", {"name": "music.search", "arguments": args})
            )
            self.assertEqual(res["error"]["code"], -32602)
        self.assertEqual((await rpc.reply('{"id":1,"id":2}'))["error"]["code"], -32700)
        self.assertEqual(
            (await rpc.reply(message("unknown", {})))["error"]["code"], -32601
        )
        track = (await rpc.service.search("Кино"))["items"][0]
        self.assertFalse(track["playable"])
        with self.assertRaisesRegex(Failure, "DENIED"):
            await rpc.service.authorize("r", track["track_id"])
