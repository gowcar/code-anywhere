import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

from aiohttp.test_utils import TestClient, TestServer

from src.opencode.model_catalog import classify, model_catalog
from src.opencode.model_preview import create_app


class CatalogTests(unittest.TestCase):
    def test_group_by_model_then_provider_and_prefer_stable_route(self):
        models = [{"providerID": "openai", "id": "gpt-6.2-sol-fast", "settings": {"apiKey": "never-forward"}},
                  {"providerID": "openai", "id": "gpt-6.2-sol"},
                  {"providerID": "COMPASS_DQP", "id": "gpt-6.2-sol"},
                  {"providerID": "yard", "id": "gpt-6.1-sol"}]
        data = model_catalog(models)
        self.assertEqual(len(data["models"]), 1)
        versions = data["models"][0]["versions"]
        self.assertEqual(versions[0]["id"], "gpt-6.2-sol")
        self.assertEqual([p["id"] for p in versions[0]["providers"]], ["openai", "COMPASS_DQP"])
        self.assertEqual(versions[0]["providers"][0]["modelID"], "gpt-6.2-sol")
        self.assertEqual(versions[1]["providers"][0]["id"], "yard")
        self.assertNotIn("never-forward", json.dumps(data))

    def test_user_tiers_and_official_deepseek_alias(self):
        self.assertEqual(classify("gpt-5.6-sol")[:2], ("gpt-56", "daily"))
        self.assertEqual(classify("claude-fable-5-2")[:2], ("fable", "sota"))
        self.assertEqual(classify("claude-opus-5-5-official")[:2], ("opus", "work"))
        data = model_catalog([{"providerID": "deepseek", "id": "deepseek-flash", "name": "DeepSeek V4.1 Flash 1214"},
                              {"providerID": "COMPASS_SQP", "id": "deepseek-v4.1-flash-1017"}])
        self.assertEqual(len(data["models"]), 1)
        model = data["models"][0]
        self.assertEqual(model["tier"], "daily")
        self.assertEqual(len(model["versions"]), 1)
        self.assertEqual(len(model["versions"][0]["providers"]), 2)
        self.assertFalse(next(p for p in model["versions"][0]["providers"] if p["id"] == "deepseek")["ready"])


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.html = self.root / "index.html"
        self.html.write_text("<html>Model picker</html>")
        self.fetch = AsyncMock(return_value=model_catalog([{"providerID": "openai", "id": "gpt-6.2-sol"}]))
        self.client = TestClient(TestServer(create_app(token="preview-secret", profile_path=self.root / "profile.json",
                                                       html_path=self.html, fetch_catalog=self.fetch)))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.tmp.cleanup()

    async def test_access_and_origin_are_checked(self):
        self.assertEqual((await self.client.get("/preview/models/wrong/api/data")).status, 404)
        response = await self.client.get("/preview/models/preview-secret/api/data")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual((await self.client.post("/preview/models/preview-secret/api/profile", json={},
                                                headers={"Origin": "https://other.invalid"})).status, 403)

    async def test_profile_is_shared_and_survives_a_new_app_instance(self):
        profile = {"common": ["gpt-sol"], "providers": {"gpt-sol": {"version": "gpt-6.2-sol", "provider": "openai"}}, "view": "common"}
        response = await self.client.post("/preview/models/preview-secret/api/profile", json=profile)
        self.assertEqual(response.status, 200)
        second = TestClient(TestServer(create_app(token="another-preview", profile_path=self.root / "profile.json",
                                                  html_path=self.html, fetch_catalog=self.fetch)))
        await second.start_server()
        try:
            result = await (await second.get("/preview/models/another-preview/api/data")).json()
            self.assertEqual(result["profile"], profile)
            self.assertEqual((self.root / "profile.json").stat().st_mode & 0o777, 0o600)
        finally:
            await second.close()

    async def test_unknown_model_and_provider_cannot_be_saved(self):
        for profile in [{"common": ["missing"], "providers": {}, "view": "tiers"},
                        {"common": ["gpt-sol"], "providers": {"gpt-sol": {"version": "gpt-6.2-sol", "provider": "missing"}}, "view": "tiers"}]:
            response = await self.client.post("/preview/models/preview-secret/api/profile", json=profile)
            self.assertEqual(response.status, 400)

