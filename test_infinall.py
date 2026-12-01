import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from infinall_client import InfinallClient, Settings, parse_sse_event
from server import app


class FakeResponse:
    status_code = 200
    is_success = True
    text = ""

    def json(self):
        return {"run_id": "run-test"}


class FakeHttpClient:
    last_fields = None

    def __init__(self, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, url, **kwargs):
        type(self).last_fields = kwargs["data"]
        return FakeResponse()


class HttpTests(unittest.TestCase):
    def test_health(self):
        response = TestClient(app).get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_local_api_key_enforced(self):
        with patch.dict(os.environ, {"API_KEY": "local-secret"}):
            response = TestClient(app).get("/v1/models")
        self.assertEqual(response.status_code, 401)


class RequestTests(unittest.IsolatedAsyncioTestCase):
    @patch("infinall_client.httpx.AsyncClient", FakeHttpClient)
    async def test_start_chat_contract(self):
        client = InfinallClient(Settings(access_token="test-token"))
        conversation_id, run_id = await client.start_chat(
            [{"role": "user", "content": "hello"}], "auto"
        )
        self.assertTrue(conversation_id.startswith("conversation-"))
        self.assertEqual(run_id, "run-test")
        fields = FakeHttpClient.last_fields
        self.assertEqual(fields["message"], "hello")
        self.assertEqual(fields["model"], "auto")
        self.assertEqual(fields["history"], "[]")
        self.assertEqual(fields["doc_ids"], "[]")


class SseTests(unittest.TestCase):
    def test_text_delta_and_cursor(self):
        self.assertEqual(parse_sse_event("id: 42\ndata: hello"), (42, "hello"))

    def test_json_encoded_text_delta_is_decoded(self):
        self.assertEqual(parse_sse_event('id: 4\ndata: "tool_call>{\\"name"'), (4, 'tool_call>{"name'))
        self.assertEqual(parse_sse_event('id: 6\ndata: "{\\"filePath\\":\\"pro"'), (6, '{"filePath":"pro'))
        self.assertEqual(parse_sse_event('id: 7\ndata: "of-tool.txt\\",\\""'), (7, 'of-tool.txt","'))

    def test_json_event(self):
        event_id, data = parse_sse_event('id: 9\ndata: {"type":"run_end"}')
        self.assertEqual(event_id, 9)
        self.assertIn("run_end", data)

    def test_done(self):
        self.assertEqual(parse_sse_event("data: [DONE]"), (None, "[DONE]"))

    def test_comments_ignored(self):
        self.assertEqual(parse_sse_event(": keepalive"), (None, None))


if __name__ == "__main__":
    unittest.main()
