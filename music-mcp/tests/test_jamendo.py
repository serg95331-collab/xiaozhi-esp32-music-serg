import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import MagicMock

from providers.jamendo import Jamendo
from service import Failure, Service
from tests.test_local import library


class TestJamendo(IsolatedAsyncioTestCase):
    async def test_mock(self):
        async def chunks(size):
            yield json.dumps(
                {
                    "headers": {"status": "success"},
                    "results": [
                        {
                            "id": "12",
                            "name": "Rain",
                            "artist_name": "Cloud",
                            "album_name": "Summer",
                            "duration": 51,
                            "audio": "https://invalid/",
                        }
                    ],
                }
            ).encode()

        http = MagicMock()
        response = http.get.return_value.__aenter__.return_value
        response.status = 200
        response.content.iter_chunked = chunks
        provider = Jamendo(http, "test")
        svc = Service(library(self), [provider], media=True)
        item = (await svc.search("rain"))["items"][0]
        self.assertFalse(item["playable"])
        self.assertEqual(item["duration_ms"], 51000)
        self.assertEqual(item["page"], "https://www.jamendo.com/track/12")
        self.assertNotIn("https://invalid/", str(item))
        with self.assertRaisesRegex(Failure, "DENIED"):
            await svc.authorize("r", item["track_id"])
        self.assertFalse(http.get.call_args.kwargs["allow_redirects"])
        response.status = 429
        response.headers = {"Retry-After": "2"}
        result = await svc.search("Star")
        self.assertTrue(result["items"])
        self.assertTrue(result["errors"]["jamendo"]["retryable"])
        with self.assertRaisesRegex(Failure, "BUSY"):
            await provider.search("rain", "")
