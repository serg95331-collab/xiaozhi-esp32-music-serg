import asyncio
import json
import os
from pathlib import Path

from providers import Track
from service import Failure


class NetEase:
    name = "netease"

    def __init__(self, script):
        self.script = str(Path(script).resolve(strict=True))
        if not self.script.endswith(".js"):
            raise ValueError("Expected ncm-cli dist/index.js")

    async def search(self, query, artist):
        keyword = (query + " " + artist).strip()
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "PATH",
                "USERPROFILE",
                "HOME",
                "APPDATA",
                "LOCALAPPDATA",
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "LANG",
            }
        }
        proc = await asyncio.create_subprocess_exec(
            "node",
            self.script,
            "search",
            "song",
            "--keyword=" + keyword,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(8):
                output = bytearray()
                while chunk := await proc.stdout.read(16384):
                    output.extend(chunk)
                    if len(output) > 524288:
                        raise Failure("BAD_STREAM")
                if await proc.wait():
                    raise Failure("DENIED")
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.stdout.read()
                await proc.wait()
        try:
            return parse(json.loads(output))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Failure("BAD_STREAM") from None


def parse(data):
    # Only accept structured metadata with an explicit duration in ms.
    if isinstance(data, dict):
        if data.get("code", 200) not in (0, 200):
            raise Failure("DENIED")
        data = data.get("data", data.get("result", data))
    if isinstance(data, dict):
        data = data.get("songs", data.get("songList"))
    if not isinstance(data, list):
        raise TypeError
    tracks = []
    for s in data[:20]:
        duration = s.get("durationMs", s.get("dt", s.get("duration")))
        artists = s.get("artists", s.get("ar", []))
        artist = s.get("artistName") or ", ".join(a["name"] for a in artists)
        album = s.get("albumName") or s.get("album", s.get("al", {})).get("name", "")
        uid = s.get("songId", s.get("id"))
        if not uid or type(duration) != int:
            raise ValueError
        tracks.append(
            Track(
                "netease",
                str(uid),
                s.get("songName") or s["name"],
                artist,
                album,
                ((duration + 19) // 20) * 20,
            )
        )
    return tracks
