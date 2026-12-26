import hashlib
import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Protocol

from unidecode import unidecode


def clean(value, size):
    if not isinstance(value, str):
        raise TypeError
    value = "".join(
        " " if unicodedata.category(c).startswith("C") else c for c in value
    )
    return " ".join(value.split()).encode()[:size].decode(errors="ignore").strip()


def normalize(s):
    return " ".join(
        re.findall("[a-z0-9]+", unidecode(s.casefold().replace("ё", "е")).lower())
    )


def compact(s):
    return normalize(s).replace(" ", "")


def spelling(s):
    return "".join(c for c in s.casefold().replace("ё", "е") if c.isalnum())


@dataclass(frozen=True)
class Track:
    source: str
    key: str
    title: str
    artist: str
    album: str
    duration_ms: int
    keywords: str = ""

    def __post_init__(self):
        for field, size in [
            ("title", 128),
            ("artist", 96),
            ("album", 128),
            ("keywords", 512),
        ]:
            object.__setattr__(self, field, clean(getattr(self, field), size))
        if not self.title or not 20 <= self.duration_ms <= 3600000:
            raise ValueError

    @property
    def id(self):
        return self.source + "_" + hashlib.sha256(self.key.encode()).hexdigest()[:32]

    def public(self):
        data = {
            "track_id": self.id,
            "title": self.title,
            "duration_ms": self.duration_ms,
        }
        if self.artist:
            data["artist"] = self.artist
        return data

    def item(self):
        item = dict(
            self.public(),
            album=self.album,
            source=self.source,
            playable=self.source == "local",
        )
        if self.source == "jamendo" and self.key.isascii() and self.key.isdigit():
            item["page"] = "https://www.jamendo.com/track/" + self.key
        return item


class Provider(Protocol):
    name: str

    async def search(self, query: str, artist: str) -> list[Track]: ...


def score(t, q, artist):
    title, singer, album = map(compact, (t.title, t.artist, t.album))
    if artist and compact(artist) not in singer:
        return 0
    key = compact(q)
    if not key:
        return 0
    if spelling(q) == spelling(t.title):
        return 105
    for i, field in enumerate([title, singer, album]):
        if key == field:
            return 100 - i
    for i, field in enumerate([title, singer, album]):
        if key in field:
            return 85 - i
    if all(
        word in title + singer + album + compact(t.keywords)
        for word in normalize(q).split()
    ):
        return 75
    if len(key) >= 5 and any(
        SequenceMatcher(None, key, f).ratio() >= 0.8 for f in (title, singer, album)
    ):
        return 65
    return 0


def rank(tracks, q, artist, limit):
    matches = []
    for t in tracks:
        points = score(t, q, artist)
        if points or (t.source in ("jamendo", "netease") and not artist):
            matches.append((points, t))
    result = []
    for _, t in sorted(matches, key=lambda pair: (-pair[0], pair[1].source != "local")):
        if any(
            x.id == t.id
            or (
                spelling(x.title) == spelling(t.title)
                and spelling(x.artist) == spelling(t.artist)
                and abs(x.duration_ms - t.duration_ms) <= 1000
                and (t.artist or x.album == t.album)
            )
            for x in result
        ):
            continue
        result.append(t)
        if len(result) == limit:
            break
    return result
