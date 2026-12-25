import tempfile
import unittest
import wave
from pathlib import Path

from providers import Track, rank
from providers.local import Local


def library(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    for name in ["Кино - Звезда", "周杰伦 - 晴天", "Star", "Star copy"]:
        with wave.open(str(root / (name + ".wav")), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(b"\x12\x34" * 321)
    for stem in ("Star", "Star copy"):
        (root / (stem + ".json")).write_text(
            '{"title":"Star","album":"Sky","keywords":"ночь","artist":"Group"}',
            encoding="utf8",
        )
    return Local(root)


class TestLocal(unittest.IsolatedAsyncioTestCase):
    async def test_library(self):
        lib = library(self)
        for q in (
            "КИНО",
            "zvezda",
            "Звезда",
            "周杰伦",
            "qing tian",
            "晴天",
            "sky",
            "ночь",
            "Star",
            "звезда кино",
            "звездаа",
        ):
            with self.subTest(q=q):
                found = rank(await lib.search(q, ""), q, "", 5)
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].duration_ms, 40)
        self.assertFalse(await lib.search("star", "Кино"))
        external = Track("jamendo", "1", "Star", "Group", "Sky", 40)
        self.assertTrue(
            rank([external, *await lib.search("star", "")], "star", "", 1)[0].item()[
                "playable"
            ]
        )
