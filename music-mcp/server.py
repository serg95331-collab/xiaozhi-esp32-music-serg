import asyncio
import json
import logging
import os
import ssl
import sys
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
from providers.streams import Streams
from rpc import RPC
from service import Service

logger = logging.getLogger(__name__)


def local_settings(path=".env"):
    allowed = {
        "MCP_ENDPOINT_FILE",
        "LIBRARY",
        "STREAMS_FILE",
        "ENABLE_MEDIA",
        "MEDIA_HOST",
        "MEDIA_PORT",
        "MEDIA_CERT",
        "MEDIA_KEY",
        "DEVICE_CA",
        "DEVICE_SHA256",
        "ENDPOINT_CA",
        "JAMENDO_CLIENT_ID_FILE",
        "NCM_CLI_JS",
    }
    for name in allowed | {"JAMENDO_CLIENT_ID", "MCP_ENDPOINT"}:
        os.environ.pop(name, None)
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in allowed:
            os.environ[key.strip()] = value.strip()
    if not os.getenv("JAMENDO_CLIENT_ID_FILE") and Path("secrets/jamendo").is_file():
        os.environ["JAMENDO_CLIENT_ID_FILE"] = "secrets/jamendo"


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
        logger.warning("MCP WebSocket connected")
        rpc = RPC(service)
        async for raw in ws:
            response = await rpc.reply(raw)
            if response is not None:
                await ws.send(json.dumps(response, ensure_ascii=True))


async def main():
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(name)s %(message)s"
    )
    for module in ("rpc", "media"):
        logging.getLogger(module).setLevel(logging.INFO)
    logging.getLogger("websockets").disabled = True
    url = setting("MCP_ENDPOINT")
    if not url or os.getenv("DEDICATED_ROUTE") != "1":
        raise SystemExit("Configure a private MCP_ENDPOINT and DEDICATED_ROUTE=1")
    context = ssl.create_default_context(cafile=os.getenv("ENDPOINT_CA") or None)
    lib = Local(os.getenv("LIBRARY") or "library")
    logger.warning(
        "Audio delivery %s",
        "enabled" if os.getenv("ENABLE_MEDIA") == "1" else "disabled",
    )
    logger.warning("Local tracks %d, skipped %d", len(lib.records), lib.skipped)
    async with aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=8, connect=5, sock_read=3),
        cookie_jar=aiohttp.DummyCookieJar(),
    ) as http:
        providers = []
        if key := setting("JAMENDO_CLIENT_ID"):
            providers.append(Jamendo(http, key))
            logger.warning("Jamendo search configured")
        if script := os.getenv("NCM_CLI_JS"):
            providers.append(NetEase(script))
        path = os.getenv("STREAMS_FILE")
        streams = Streams(path) if path else None
        if streams:
            logger.warning(
                "Catalog entries %d, enabled streams %d",
                len(streams.catalog),
                len(streams.records),
            )
            if streams.records and os.getenv("ENABLE_MEDIA") == "1":
                import imageio_ffmpeg

                imageio_ffmpeg.get_ffmpeg_exe()
        svc = Service(
            lib,
            providers,
            media=os.getenv("ENABLE_MEDIA") == "1",
            streams=streams,
            local_first=True,
        )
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
            logger.warning("mTLS media listener ready")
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
        if sys.argv[1:] == ["--local-settings"]:
            local_settings()
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - avoid logging endpoint and key paths
        raise SystemExit("Startup or transport error: " + type(exc).__name__) from None
