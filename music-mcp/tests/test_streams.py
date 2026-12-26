import asyncio
import io
import json
import os
import subprocess
import time
import unittest
import wave
from unittest.mock import AsyncMock, MagicMock, patch

import imageio_ffmpeg
from aiohttp import web

from providers.streams import Streams, relay
from server import local_settings
from service import Service
from tests.test_local import library


class TestStreams(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.local = library(self)
        self.path = self.local.root / "streams.json"
        self.row = {
            "source": "radio",
            "title": "Signal",
            "format": "wav",
            "url": "https://example.invalid/live",
            "authorized": True,
        }

    def catalog(self, **updates):
        self.path.write_text(json.dumps([{**self.row, **updates}]), encoding="utf8")
        return Streams(self.path)

    def test_rejections(self):
        for fields in (
            {"url": "http://example.org"},
            {"url": "file:///a"},
            {"authorized": "false"},
            {"duration_ms": 25},
            {"source": "online"},
            {"format": "hls"},
            {"url": "https://user:pw@example.org"},
        ):
            with self.assertRaises(ValueError):
                self.catalog(**fields)

    async def test_catalog_only(self):
        streams = self.catalog(
            authorized=False, url="http://example.invalid/live", aliases=["эфир"]
        )
        svc = Service(self.local, media=True, streams=streams)
        (item,) = (await svc.search("эфир"))["items"]
        self.assertFalse(item["playable"])
        self.assertFalse(streams.records)
        self.assertNotIn("http", str(item))

    def test_launcher(self):
        with patch.dict(os.environ, {"DEDICATED_ROUTE": "1", "ENABLE_MEDIA": "1"}):
            self.path.write_text(
                "STREAMS_FILE=list.json\nDEDICATED_ROUTE=0\nENABLE_MEDIA=0\n"
            )
            local_settings(self.path)
            self.assertEqual(os.environ["STREAMS_FILE"], "list.json")
            self.assertEqual(os.environ["DEDICATED_ROUTE"], "1")
            self.assertEqual(os.environ["ENABLE_MEDIA"], "0")

    async def test_station_selection(self):
        entries = [
            {
                **self.row,
                "title": "DFM Trance",
                "aliases": ["транс"],
                "url": "https://example.invalid/trance",
            },
            {**self.row, "title": "DFM", "aliases": ["ди эф эм"]},
            {
                **self.row,
                "title": "Европа Плюс",
                "aliases": ["europa plus"],
                "url": "https://ep256.hostingradio.ru:8052/europaplus256.mp3",
                "format": "mp3",
            },
        ]
        self.path.write_text(json.dumps(entries))
        remote = AsyncMock()
        remote.name = "jamendo"
        svc = Service(self.local, [remote], media=True, streams=Streams(self.path))
        for query, expected in (
            ("DFM", "DFM"),
            ("радио Ди Эф Эм", "DFM"),
            ("Радио Europa Plus", "Европа Плюс"),
        ):
            res = await svc.search(query)
            self.assertFalse(res["needs_clarification"])
            (item,) = res["items"]
            self.assertEqual(item["title"], expected)
            self.assertTrue(item["playable"])
        self.assertTrue((await svc.search("радио"))["needs_clarification"])
        self.assertEqual((await svc.search("радио zzzzzzz"))["items"], [])
        remote.search.assert_not_awaited()
        with self.assertRaises(ValueError):
            self.catalog(url="https://example.invalid:8052/test")

    async def test_streams(self):
        with io.BytesIO() as b:
            with wave.open(b, "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", ""))
                wav.writeframes(b"AB" * 320 + b"CD" * 320)
            payload = b.getvalue()

        async def chunks(size):
            yield payload

        for source, expected in (("radio", b"AB"), ("online", b"CD")):
            streams = self.catalog(source=source, duration_ms=40)
            svc = Service(self.local, streams=streams, media=True)
            result = await svc.search("Signal")
            self.assertNotIn("https", str(result))
            (item,) = result["items"]
            self.assertTrue(item["playable"])
            auth = await svc.authorize("r", item["track_id"])
            self.assertNotIn("url", str(auth))
            rec = streams.records[item["track_id"]]
            response = MagicMock(prepared=False, prepare=AsyncMock(), write=AsyncMock())
            with patch("aiohttp.ClientSession.get") as get:
                upstream = get.return_value.__aenter__.return_value
                upstream.status = 200
                upstream.headers = {}
                upstream.content.iter_chunked = chunks
                await relay(None, response, rec, 20, 640, time.monotonic() + 10)
                response.write.assert_awaited_once_with(expected * 320)
                self.assertFalse(get.call_args.kwargs["allow_redirects"])
                upstream.status = 403
                with self.assertRaises(web.HTTPForbidden):
                    await relay(None, response, rec, 20, 640, time.monotonic() + 10)
            svc.media = False
            self.assertFalse((await svc.search("Signal"))["items"][0]["playable"])

    async def test_stream_timeout_logs_no_url(self):
        for key, label in (("ST002", "ST002"), ("secret", "-")):
            rec = next(iter(self.catalog(key=key).records.values()))
            with (
                patch("aiohttp.ClientSession.get") as get,
                self.assertLogs("media", "INFO") as logs,
            ):
                get.return_value.__aenter__.side_effect = TimeoutError(
                    "secret " + rec.url
                )
                with self.assertRaises(web.HTTPBadGateway):
                    await relay(
                        None,
                        MagicMock(prepared=False),
                        rec,
                        0,
                        3200,
                        time.monotonic() + 10,
                    )
            self.assertIn(
                f"Stream {label} stage=upstream error=TimeoutError", logs.output[0]
            )
            self.assertNotIn("secret", str(logs.output))
            self.assertNotIn(rec.url, str(logs.output))

    async def test_compressed_radio(self):
        for fmt, mux in (("mp3", "mp3"), ("aac", "adts")):
            audio = await asyncio.to_thread(
                subprocess.check_output,
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-v",
                    "error",
                    "-f",
                    "s16le",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-i",
                    "pipe:0",
                    "-f",
                    mux,
                    "pipe:1",
                ],
                input=bytes(32000),
                timeout=5,
            )

            async def chunks(size, data=audio):
                yield data

            rec = next(iter(self.catalog(format=fmt).records.values()))
            response = MagicMock(prepared=False, prepare=AsyncMock(), write=AsyncMock())
            with patch("aiohttp.ClientSession.get") as get:
                upstream = get.return_value.__aenter__.return_value
                upstream.status = 200
                upstream.headers = {}
                upstream.content.iter_chunked = chunks
                await relay(None, response, rec, 0, 3200, time.monotonic() + 10)
            response.write.assert_awaited_once_with(bytes(3200))
