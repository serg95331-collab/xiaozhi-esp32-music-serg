from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from providers.netease import NetEase
from service import Failure


class TestCLI(IsolatedAsyncioTestCase):
    @patch("asyncio.create_subprocess_exec")
    async def test_cli(self, spawn):
        with patch("providers.netease.Path.resolve", return_value="index.js"):
            provider = NetEase("index.js")
        proc = AsyncMock(returncode=0)
        spawn.return_value = proc
        proc.wait.return_value = 0
        proc.stdout.read.side_effect = [
            b'{"data":{"songs":[{"id":42,"name":"Moon","dt":20101,"ar":[{"name":"A"}]}]}}',
            b"",
            b"bad",
            b"",
        ]
        (t,) = await provider.search("Moon & x", "")
        self.assertEqual(t.duration_ms, 20120)
        self.assertFalse(t.item()["playable"])
        self.assertEqual(spawn.call_args.args[-1], "--keyword=Moon & x")
        with self.assertRaisesRegex(Failure, "BAD_STREAM"):
            await provider.search("test", "")
