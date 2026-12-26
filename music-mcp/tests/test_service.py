from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from providers import Track, rank
from server import bridge
from service import Failure, Service
from tests.test_local import library


class TestPolicy(IsolatedAsyncioTestCase):
    async def test_local_first(self):
        remote = AsyncMock()
        remote.name = "jamendo"
        remote.search.return_value = []
        svc = Service(library(self), [remote], media=True, local_first=True)
        result = await svc.search("Звезда")
        remote.search.assert_not_awaited()
        (item,) = result["items"]
        self.assertTrue(item["playable"])
        await svc.search("Other title")
        remote.search.assert_awaited_once()

    async def test_version_and_scope(self):
        svc = Service(library(self), media=True)
        rec = next(iter(svc.local.records.values()))
        with self.assertRaisesRegex(Failure, "NOT_FOUND"):
            await svc.authorize("r", rec.track.id)
        await svc.search(rec.track.title)
        rec.path.write_bytes(b"changed")
        with self.assertRaisesRegex(Failure, "NOT_FOUND"):
            await svc.authorize("r", rec.track.id)
        with self.assertRaises(ValueError):
            await bridge(svc, "ws://localhost/?token=test", None)

    async def test_ambiguity(self):
        svc = Service(library(self))
        items = (await svc.search("a"))["items"]
        self.assertGreater(len(items), 1)
        limited = await svc.search("a", limit=1)
        self.assertEqual(len(limited["items"]), 1)
        self.assertTrue(limited["needs_clarification"])
        self.assertFalse((await svc.search("zzzzz"))["items"])
        for _ in range(12):
            await svc.search("a")
        with self.assertRaisesRegex(Failure, "BUSY"):
            await svc.search("a")

    def test_exact(self):
        tracks = [
            Track("local", str(i), s, "a", "", 2000)
            for i, s in enumerate(["Stars", "Star"])
        ]
        self.assertEqual(rank(tracks, "star", "", 2), tracks[::-1])
