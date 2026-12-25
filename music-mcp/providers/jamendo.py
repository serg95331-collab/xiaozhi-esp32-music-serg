import asyncio
import json

from providers import Track
from service import Failure


class Jamendo:
    name = "jamendo"

    def __init__(self, http, client_id):
        self.http = http
        self.client_id = client_id
        self.next_call = 0

    async def search(self, query, artist):
        now = asyncio.get_running_loop().time()
        if now < self.next_call:
            raise Failure("BUSY")
        params = {
            "client_id": self.client_id,
            "format": "json",
            "limit": 20,
            "search": (query + " " + artist).strip(),
        }
        async with self.http.get(
            "https://api.jamendo.com/v3.0/tracks/",
            params=params,
            allow_redirects=False,
            auto_decompress=False,
            headers={"Accept-Encoding": "identity"},
        ) as res:
            if res.status in (401, 403):
                raise Failure("DENIED")
            if res.status == 429:
                delay = res.headers.get("Retry-After", "")
                self.next_call = now + (
                    int(delay)
                    if delay.isascii() and delay.isdigit() and len(delay) < 8
                    else 60
                )
            if res.status != 200:
                raise Failure(
                    "NETWORK"
                    if res.status == 429 or res.status >= 500
                    else "BAD_STREAM"
                )
            body = bytearray()
            async for chunk in res.content.iter_chunked(16384):
                body.extend(chunk)
                if len(body) > 524288:
                    raise Failure("BAD_STREAM")
        data = json.loads(body)
        if data["headers"]["status"] != "success":
            raise Failure("DENIED")
        return [
            Track(
                self.name,
                str(row["id"]),
                row["name"],
                row["artist_name"],
                row.get("album_name", ""),
                int(row["duration"]) * 1000,
            )
            for row in data["results"][:20]
        ]
