"""Operator-configured HTTPS audio. No network URLs from tool arguments."""

import asyncio
import json
import logging
import re
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from providers import Track, compact, normalize, score

logger = logging.getLogger("media")


@dataclass(frozen=True)
class Stream:
    track: Track
    url: str
    fmt: str
    station: str = "-"


class Streams:
    name = "streams"

    def __init__(self, path):
        entries = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(entries, list) or len(entries) > 500:
            raise ValueError("Invalid stream list")
        self.records = {}
        self.catalog = {}
        self.station_names = {}
        self.station_aliases = {}
        for row in entries:
            kind, url, fmt = row["source"], row["url"], row["format"]
            parts = urlsplit(url)
            if (
                type(row.get("authorized")) is not bool
                or kind not in ("radio", "online")
                or fmt not in ("mp3", "aac", "wav", "unknown")
                or parts.scheme not in ("http", "https")
                or (
                    row["authorized"]
                    and (
                        parts.scheme != "https"
                        or fmt == "unknown"
                        or (
                            parts.port not in (None, 443, 14536)
                            and (parts.hostname, parts.port)
                            not in {
                                ("ep256.hostingradio.ru", 8052),
                                ("chanson.hostingradio.ru", 8041),
                                ("radio7.hostingradio.ru", 8040),
                            }
                        )
                    )
                )
                or not parts.hostname
                or parts.username is not None
                or parts.fragment
                or any(c.isspace() or ord(c) < 32 for c in url)
            ):
                raise ValueError("Invalid stream configuration")
            duration = row.get("duration_ms", 3600000 if kind == "radio" else None)
            if type(duration) is not int or duration % 20:
                raise ValueError("Invalid duration")
            track = Track(
                kind,
                url,
                row["title"],
                row.get("artist", ""),
                "",
                duration,
                ("радио radio " if kind == "radio" else "онлайн online ")
                + row.get("genre", "")
                + " "
                + " ".join(row.get("aliases", [])),
            )
            if track.id in self.catalog:
                raise ValueError("Duplicate source")
            self.catalog[track.id] = track
            if kind == "radio":
                self.station_names.setdefault(compact(track.title), []).append(track)
                for alias in {compact(a) for a in row.get("aliases", [])} - {""}:
                    self.station_aliases.setdefault(alias, []).append(track)
            if row["authorized"]:
                key = row.get("key")
                station = (
                    key
                    if isinstance(key, str) and re.fullmatch(r"ST[0-9]{3}", key)
                    else "-"
                )
                self.records[track.id] = Stream(track, url, fmt, station)

    def stations(self, query):
        """Return None for ordinary music searches, [] for unknown station names."""
        key = normalize(query)
        radio = ("radio", normalize("радио"))
        explicit = key.split(" ", 1)[0] in radio
        short = key.partition(" ")[2] if explicit else key
        for term in (key, short):
            match = self.station_names.get(compact(term)) or self.station_aliases.get(
                compact(term)
            )
            if match:
                return match
        if not explicit:
            return None
        stations = [
            t
            for t in self.catalog.values()
            if t.source == "radio" and (not short or score(t, short, ""))
        ]
        return sorted(stations, key=lambda t: t.id not in self.records)

    async def search(self, query, artist):
        return [t for t in self.catalog.values() if score(t, query, artist)]


@asynccontextmanager
async def decode(stream, start):
    import imageio_ffmpeg

    began = time.monotonic()
    timeout = aiohttp.ClientTimeout(total=None, connect=4, sock_read=4)
    async with (
        aiohttp.ClientSession(
            timeout=timeout, auto_decompress=False, cookie_jar=aiohttp.DummyCookieJar()
        ) as session,
        session.get(
            stream.url, allow_redirects=False, headers={"Accept-Encoding": "identity"}
        ) as upstream,
    ):
        logger.info(
            "Stream %s upstream HTTP %d after %.2fs",
            stream.station,
            upstream.status,
            time.monotonic() - began,
        )
        if upstream.status in (401, 403):
            raise web.HTTPForbidden()
        if upstream.status == 404:
            raise web.HTTPNotFound()
        if upstream.status != 200 or upstream.headers.get("icy-metaint"):
            raise web.HTTPBadGateway()
        seek = [] if stream.track.source == "radio" else ["-ss", f"{start / 1000:.3f}"]
        proc = await asyncio.create_subprocess_exec(
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            stream.fmt,
            "-probesize",
            "16384",
            "-analyzeduration",
            "100000",
            "-i",
            "pipe:0",
            *seek,
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        async def feed():
            try:
                async for chunk in upstream.content.iter_chunked(16384):
                    proc.stdin.write(chunk)
                    await proc.stdin.drain()
            except (aiohttp.ClientError, OSError) as exc:
                logger.info(
                    "Stream %s input stopped: %s", stream.station, type(exc).__name__
                )
                raise
            finally:
                proc.stdin.close()

        task = asyncio.create_task(feed())
        try:
            yield proc.stdout
        finally:
            task.cancel()
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
            await asyncio.gather(task, return_exceptions=True)
            await proc.stdout.read()
            await proc.wait()


async def relay(request, response, stream, start, remaining, expires):
    began = time.monotonic()
    stage = "upstream"
    sent = 0
    try:
        async with asyncio.timeout(expires - time.monotonic()):
            async with decode(stream, start) as pcm:
                while remaining:
                    stage = "pcm"
                    chunk = await asyncio.wait_for(
                        pcm.readexactly(min(3200, remaining)), 3
                    )
                    stage = "device"
                    if not response.prepared:
                        await response.prepare(request)
                    await asyncio.wait_for(response.write(chunk), 3)
                    if not sent:
                        logger.info(
                            "Stream %s first PCM write after %.2fs",
                            stream.station,
                            time.monotonic() - began,
                        )
                    sent += len(chunk)
                    remaining -= len(chunk)
    except (
        asyncio.IncompleteReadError,
        OSError,
        aiohttp.ClientError,
        TimeoutError,
    ) as exc:
        logger.info(
            "Stream %s stage=%s error=%s elapsed=%.2fs bytes=%d",
            stream.station,
            stage,
            type(exc).__name__,
            time.monotonic() - began,
            sent,
        )
        if not response.prepared:
            raise web.HTTPBadGateway() from None
        if request.transport:
            request.transport.close()
    return response
