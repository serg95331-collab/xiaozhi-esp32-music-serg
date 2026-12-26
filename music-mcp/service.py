import asyncio
import math
import secrets
import ssl
import time
from collections import deque
from dataclasses import dataclass

from providers import normalize, rank

PROFILE = "pcm16le_16000_mono_v1"


class Failure(Exception):
    def __init__(self, code):
        self.code = code

    def result(self):
        return {
            "ok": False,
            "code": self.code,
            "retryable": self.code in ("NETWORK", "BUSY"),
        }


class Rate:
    def __init__(self, limit):
        self.limit = limit
        self.calls = deque()

    def check(self):
        now = time.monotonic()
        while self.calls and self.calls[0] <= now - 60:
            self.calls.popleft()
        if len(self.calls) >= self.limit:
            raise Failure("BUSY")
        self.calls.append(now)


@dataclass
class Grant:
    track_id: str
    playback_id: str
    expires: float


class Service:
    """One process per authenticated gateway, owner and pinned device."""

    def __init__(
        self, local, others=(), *, media=False, streams=None, local_first=False
    ):
        self.local = local
        self.local_first = local_first
        self.providers = [local, *others]
        self.streams = streams.records if streams else {}
        self.stream_catalog = streams
        if streams:
            self.providers.append(streams)
        self.media = media
        self.issued = {}
        self.grants = {}
        self.expired_playbacks = deque(maxlen=64)
        self.rate = Rate(60)
        self.search_rate = Rate(15)
        self.audio_rate = Rate(40)

    async def search(self, query, artist="", limit=3):
        self.search_rate.check()
        if not normalize(query) or (artist and not normalize(artist)):
            raise ValueError

        async def fetch(p):
            try:
                async with asyncio.timeout(9):
                    return await p.search(query, artist)
            except Failure as e:
                return e
            except ssl.SSLError:
                return Failure("DENIED")
            except (ValueError, KeyError, TypeError, AttributeError):
                return Failure("BAD_STREAM")
            except Exception:  # noqa: BLE001 - isolate provider failures
                return Failure("NETWORK")

        # Keep exact local title searches private and independent of provider latency.
        providers = self.providers
        key = normalize(query)
        if (
            self.local_first
            and not artist
            and any(
                normalize(r.track.title) == key for r in self.local.records.values()
            )
        ):
            providers = [p for p in providers if p is self.local or p.name == "streams"]
        stations = (
            self.stream_catalog.stations(query)
            if self.stream_catalog and not artist
            else None
        )
        if stations is not None:
            providers = [self.stream_catalog]
            results = [stations]
        else:
            results = await asyncio.gather(*(fetch(p) for p in providers))
        errors = {
            p.name: r.result()
            for p, r in zip(providers, results)
            if isinstance(r, Failure)
        }
        if len(errors) == len(results):
            raise results[0]
        tracks = [t for r in results if isinstance(r, list) for t in r]
        chosen = (
            stations
            if stations is not None
            else await asyncio.to_thread(rank, tracks, query, artist, max(2, limit))
        )
        now = time.monotonic()
        self.issued = {k: v for k, v in self.issued.items() if v > now}
        items = []
        for t in chosen[:limit]:
            self.issued[t.id] = now + 300
            item = t.item()
            item["playable"] = self.media and (
                t.id in self.local.records or t.id in self.streams
            )
            items.append(item)
        return {
            "ok": True,
            "items": items,
            "needs_clarification": len(chosen) > 1,
            "errors": errors,
        }

    async def authorize(self, request_id, track_id):
        now = time.monotonic()
        for key, old in list(self.grants.items()):
            if old.expires <= now:
                self.expired_playbacks.append(old.playback_id)
                del self.grants[key]
        grant = self.grants.get(request_id)
        if grant and grant.track_id != track_id:
            raise Failure("CONFLICT")
        if not grant and self.issued.get(track_id, 0) <= now:
            raise Failure("NOT_FOUND")
        rec = self.local.records.get(track_id) or self.streams.get(track_id)
        if not rec or not self.media:
            raise Failure("DENIED")
        if track_id not in self.streams:
            try:
                with rec.open():
                    pass
            except (OSError, ValueError):
                raise Failure("NOT_FOUND")
        if not grant:
            if len(self.grants) >= 64:
                raise Failure("BUSY")
            grant = Grant(
                track_id,
                "p_" + secrets.token_urlsafe(24),
                now + 180 + math.ceil(rec.track.duration_ms / 1000),
            )
            self.grants[request_id] = grant
        return {
            "ok": True,
            "playback_id": grant.playback_id,
            "track": rec.track.public(),
            "profile": PROFILE,
            "valid_for_s": math.ceil(grant.expires - now),
        }
