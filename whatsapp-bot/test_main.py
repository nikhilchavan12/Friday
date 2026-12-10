import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import main
from fastapi.testclient import TestClient


class FakeResponse:
    is_error = True
    status_code = 400
    text = '{"error":{"message":"Invalid access token"}}'


class FakeClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, *args, **kwargs):
        return FakeResponse()


class WhatsAppErrorHandlingTests(unittest.TestCase):
    def test_graph_api_error_is_logged_and_reported_as_failed(self):
        with patch.object(main, "require_whatsapp_config", return_value=("token", "url")):
            with patch.object(main.httpx, "AsyncClient", return_value=FakeClient()):
                with self.assertLogs("main", level="ERROR") as captured:
                    sent = asyncio.run(main.send_whatsapp_payload({"test": True}))

        self.assertFalse(sent)
        self.assertIn("HTTP 400", captured.output[0])
        self.assertIn("Invalid access token", captured.output[0])

    def test_failed_reply_acknowledges_webhook_without_server_error(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "from": "15555550123",
                                        "type": "text",
                                        "text": {"body": "Hi"},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }

        with patch("main.send_text", new=AsyncMock(return_value=False)):
            response = TestClient(main.app).post("/webhook", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "reply_failed"})

    def test_failed_delivery_status_is_logged(self):
        payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "statuses": [
                                    {
                                        "status": "failed",
                                        "errors": [
                                            {
                                                "code": 131031,
                                                "title": "Business Account locked",
                                                "error_data": {"details": "Account messaging is blocked."},
                                            }
                                        ],
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }

        with self.assertLogs("main", level="ERROR") as captured:
            response = TestClient(main.app).post("/webhook", json=payload)

        self.assertEqual(response.status_code, 200)
        self.assertIn("131031", captured.output[0])
        self.assertIn("Business Account locked", captured.output[0])


if __name__ == "__main__":
    unittest.main()
