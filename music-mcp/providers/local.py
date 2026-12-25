import asyncio
import json
import wave
from dataclasses import dataclass
from pathlib import Path

from providers import Track, score


@dataclass(frozen=True)
class Recording:
    root: Path
    path: Path
    version: tuple
    frames: int
    track: Track

    def open(self):
        if not self.path.resolve(strict=True).is_relative_to(self.root):
            raise ValueError
        f = self.path.open("rb")
        try:
            import os

            if version(os.fstat(f.fileno())) != self.version:
                raise ValueError
            return f
        except Exception:
            f.close()
            raise


def version(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


class Local:
    name = "local"

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Invalid library")
        self.records = {}
        self.skipped = 0
        for path in sorted(self.root.rglob("*")):
            if path.suffix.lower() != ".wav":
                continue
            try:
                rec = self.read(path)
                self.records[rec.track.id] = rec
            except (
                OSError,
                ValueError,
                TypeError,
                EOFError,
                wave.Error,
                AttributeError,
            ):
                self.skipped += 1

    def read(self, path):
        relative = path.relative_to(self.root)
        if not path.resolve().is_relative_to(self.root) or not path.is_file():
            raise ValueError
        meta = path.with_suffix(".json")
        tags = {}
        if meta.exists():
            if (
                not meta.resolve().is_relative_to(self.root)
                or meta.stat().st_size > 16384
            ):
                raise ValueError
            tags = json.loads(meta.read_text(encoding="utf-8-sig"))
        stamp = version(path.stat())
        with wave.open(str(path), "rb") as wav:
            n = wav.getnframes()
            if wav.getparams()[:3] != (1, 2, 16000) or n < 1:
                raise ValueError
            wav.setpos(n - 1)
            if len(wav.readframes(1)) != 2:
                raise ValueError
        artist, sep, title = path.stem.partition(" - ")
        t = Track(
            self.name,
            repr((str(relative), stamp)),
            tags.get("title", title or path.stem),
            tags.get("artist", artist if sep else ""),
            tags.get("album", relative.parent.name),
            ((n + 319) // 320) * 20,
            tags.get("keywords", ""),
        )
        return Recording(self.root, path, stamp, n, t)

    async def search(self, query, artist):
        return await asyncio.to_thread(
            lambda: [
                r.track for r in self.records.values() if score(r.track, query, artist)
            ]
        )
