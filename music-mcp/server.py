import asyncio
import json
import logging
import os
import ssl
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import aiohttp
from aiohttp import web
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from media import media_app, tls
from providers.jamendo import Jamendo
from providers.local import Local
from providers.netease import NetEase
from rpc import RPC
from service import Service

logger = logging.getLogger(__name__)


class Direct(connect):
    def process_redirect(self, exc):
        return exc


def setting(key):
    file = os.getenv(key + "_FILE")
    return (
        Path(file).read_text(encoding="utf8").strip()
        if file
        else os.getenv(key, "").strip()
    )


async def bridge(service, url, context):
    target = urlsplit(url)
    if (
        target.scheme != "wss"
        or not target.hostname
        or target.username
        or target.fragment
        or not parse_qs(target.query).get("token")
    ):
        raise ValueError("Expected private WSS MCP endpoint with token")
    async with Direct(
        url, ssl=context, open_timeout=5, close_timeout=3, max_size=65536, proxy=None
    ) as ws:
        rpc = RPC(service)
        async for raw in ws:
            response = await rpc.reply(raw)
            if response is not None:
                await ws.send(json.dumps(response, ensure_ascii=True))


async def main():
    logging.getLogger("websockets").disabled = True
    url = setting("MCP_ENDPOINT")
    if not url or os.getenv("DEDICATED_ROUTE") != "1":
        raise SystemExit("Configure a private MCP_ENDPOINT and DEDICATED_ROUTE=1")
    context = ssl.create_default_context(cafile=os.getenv("ENDPOINT_CA") or None)
    lib = Local(os.getenv("LIBRARY") or "library")
    logger.warning("Local tracks %d, skipped %d", len(lib.records), lib.skipped)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=8, connect=5, sock_read=3),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as http:
        providers = []
        if key := setting("JAMENDO_CLIENT_ID"):
            providers.append(Jamendo(http, key))
        if script := os.getenv("NCM_CLI_JS"):
            providers.append(NetEase(script))
        svc = Service(lib, providers, media=os.getenv("ENABLE_MEDIA") == "1")
        runner = None
        if svc.media:
            ctx = tls(
                os.environ["MEDIA_CERT"],
                os.environ["MEDIA_KEY"],
                os.environ["DEVICE_CA"],
            )
            app = media_app(svc, os.environ["DEVICE_SHA256"])
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            await web.TCPSite(
                runner,
                os.getenv("MEDIA_HOST", "127.0.0.1"),
                int(os.getenv("MEDIA_PORT", "8443")),
                ssl_context=ctx,
            ).start()
        try:
            delay = 1
            while True:
                try:
                    await bridge(svc, url, context)
                    delay = 1
                except (OSError, WebSocketException, TimeoutError):
                    logger.warning("MCP connection unavailable")
                await asyncio.sleep(delay)
                delay = min(60, delay * 2)
        finally:
            if runner:
                await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - avoid logging endpoint and key paths
        raise SystemExit("Startup or transport error: " + type(exc).__name__) from None
