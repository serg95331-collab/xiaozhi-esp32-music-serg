import asyncio
import hashlib
import logging
import re
import ssl
import time
import wave

from aiohttp import web

from providers.streams import relay
from service import PROFILE, Failure


def tls(cert, key, ca):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(cert, key)
    ctx.load_verify_locations(cafile=ca)
    return ctx


def media_app(service, fingerprint):
    pin = bytes.fromhex(fingerprint)
    if len(pin) != 32:
        raise ValueError("Expected SHA256 client certificate fingerprint")
    active = asyncio.Semaphore(2)

    async def audio(request):
        sock = request.transport.get_extra_info("ssl_object")
        if (
            not sock
            or hashlib.sha256(sock.getpeercert(binary_form=True)).digest() != pin
        ):
            raise web.HTTPForbidden()
        try:
            service.audio_rate.check()
        except Failure:
            raise web.HTTPTooManyRequests(headers={"Retry-After": "5"})
        pid = request.match_info["pid"]
        grant = next((g for g in service.grants.values() if g.playback_id == pid), None)
        if not grant:
            if pid in service.expired_playbacks:
                raise web.HTTPGone()
            raise web.HTTPNotFound()
        if grant.expires <= time.monotonic():
            raise web.HTTPGone()
        stream = service.streams.get(grant.track_id)
        rec = stream or service.local.records.get(grant.track_id)
        if not service.media or not rec:
            raise web.HTTPForbidden()
        pos = request.query.get("start_ms", "0")
        if (
            "Range" in request.headers
            or len(request.query) > 1
            or set(request.query) - {"start_ms"}
            or not re.fullmatch("[0-9]{1,7}", pos)
            or int(pos) % 20
            or int(pos) >= rec.track.duration_ms
        ):
            raise web.HTTPRequestRangeNotSatisfiable()
        if active.locked():
            raise web.HTTPTooManyRequests()
        start = int(pos)
        logging.getLogger(__name__).info(
            "Authenticated media request: %s, offset %d ms", rec.track.source, start
        )
        remaining = (rec.track.duration_ms - start) * 32
        response = web.StreamResponse(
            headers={
                "X-Audio-Profile": PROFILE,
                "X-Start-Ms": str(start),
                "Content-Length": str(remaining),
                "Content-Type": "application/octet-stream",
                "Cache-Control": "no-store",
            }
        )
        if stream:
            async with active:
                return await relay(
                    request, response, stream, start, remaining, grant.expires
                )
        try:
            file = rec.open()
        except (OSError, ValueError):
            raise web.HTTPNotFound()
        async with active:
            with file, wave.open(file, "rb") as wav:
                wav.setpos(start * 16)
                await response.prepare(request)
                try:
                    async with asyncio.timeout(grant.expires - time.monotonic()):
                        while remaining:
                            size = min(remaining, 16384)
                            frames = min(size // 2, rec.frames - wav.tell())
                            data = await asyncio.to_thread(wav.readframes, frames)
                            if (
                                len(data) != frames * 2
                                or time.monotonic() >= grant.expires
                            ):
                                request.transport.close()
                                return response
                            await asyncio.wait_for(
                                response.write(data.ljust(size, b"\0")), 3
                            )
                            remaining -= size
                except (TimeoutError, ConnectionError, OSError):
                    if request.transport:
                        request.transport.close()
                return response

    app = web.Application()
    app.router.add_get("/v1/playbacks/{pid}/audio", audio, allow_head=False)
    return app
