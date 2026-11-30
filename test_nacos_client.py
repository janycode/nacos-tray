import json
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from main import TrayNotifyApp
from nacos_client import NacosClient
from notifier import NotifierCenter, STYLE_DEFAULT


class FakeNacosHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        if self.path == "/v3/auth/user/login":
            self._send_json(404, {"message": "root v3 is not mounted"})
            return
        if self.path == "/nacos/v3/auth/user/login":
            self._send_json(200, {"accessToken": "test-token", "tokenTtl": 3600})
            return
        self._send_json(404, {"message": "not found"})

    def do_GET(self):
        self.server.bad_paths.append(self.path)
        if self.path.startswith("/nacos/v3/admin/ns/service/list?"):
            self._send_json(200, {
                "code": 0,
                "data": {
                    "pageItems": [{"name": "svc", "groupName": "DEFAULT_GROUP"}],
                    "totalCount": 1,
                },
            })
            return
        if self.path.startswith("/nacos/v3/admin/ns/instance/list?"):
            if self.server.state["fail_instances"]:
                self._send_json(500, {"message": "instance query failed"})
                return
            instance = {
                "instanceId": "svc-127.0.0.1-8080",
                "serviceName": "svc",
                "ip": "127.0.0.1",
                "port": 8080,
                "enabled": True,
                "healthy": self.server.state["online"],
                "weight": 1,
                "clusterName": "ShenZhen",
                "ephemeral": True,
                "metadata": {},
            }
            data = [instance]
            if self.server.state["instance_shape"] == "page":
                data = {"pageItems": data, "totalCount": 1}
            self._send_json(200, {"code": 0, "data": data})
            return
        self._send_json(404, {"message": "not found"})


class FakeTray:
    def __init__(self):
        self.balloons = []

    def show_balloon(self, title, message, icon_type):
        self.balloons.append((title, message, icon_type))


class NacosClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeNacosHandler)
        cls.server.state = {"online": True, "instance_shape": "list", "fail_instances": False}
        cls.server.bad_paths = []
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.server.state.update(online=True, instance_shape="list", fail_instances=False)
        self.server.bad_paths.clear()
        self.log_patch = patch("nacos_client._LOG_ENABLED", False)
        self.interval_patch = patch("nacos_client._REQUEST_INTERVAL", 0)
        self.log_patch.start()
        self.interval_patch.start()

    def tearDown(self):
        self.interval_patch.stop()
        self.log_patch.stop()

    def make_client(self):
        return NacosClient("127.0.0.1", self.server.server_port, "user", "secret", "dev2v", "ShenZhen")

    def make_app(self):
        app = object.__new__(TrayNotifyApp)
        app.previous_services = {}
        app._last_online_time = {}
        return app

    def test_two_clients_receive_the_same_state_transition(self):
        first = self.make_client()
        second = self.make_client()
        self.assertTrue(first.login())
        self.assertTrue(second.login())

        first_baseline = first.get_all_services_with_status()
        second_baseline = second.get_all_services_with_status()
        self.assertEqual(1, len(first_baseline))
        self.assertEqual(1, len(second_baseline))
        self.assertTrue(first_baseline[0]["online"])
        self.assertTrue(second_baseline[0]["online"])

        first_app = self.make_app()
        second_app = self.make_app()
        first_app._detect_changes(first_baseline)
        second_app._detect_changes(second_baseline)

        self.server.state["online"] = False
        first_current = first.get_all_services_with_status()
        second_current = second.get_all_services_with_status()
        self.assertEqual(1, len(first_current))
        self.assertEqual(1, len(second_current))
        self.assertFalse(first_current[0]["online"])
        self.assertFalse(second_current[0]["online"])
        self.assertEqual("offline", first_app._detect_changes(first_current)[0][0])
        self.assertEqual("offline", second_app._detect_changes(second_current)[0][0])
        self.assertFalse(any("/console/" in path for path in self.server.bad_paths))

    def test_instance_page_items_shape_remains_supported(self):
        self.server.state["instance_shape"] = "page"
        client = self.make_client()
        self.assertTrue(client.login())
        rows = client.get_all_services_with_status()
        self.assertEqual(1, len(rows))
        self.assertEqual("127.0.0.1", rows[0]["ip"])

    def test_all_instance_failures_are_not_silently_empty(self):
        self.server.state["fail_instances"] = True
        client = self.make_client()
        self.assertTrue(client.login())
        with self.assertRaises(RuntimeError):
            client.get_all_services_with_status()

    def test_remote_failure_does_not_suppress_local_notification(self):
        tray = FakeTray()

        def fail_remote(event):
            raise OSError("remote unavailable")

        center = NotifierCenter(
            root=None,
            tray_getter=lambda: tray,
            palette_getter=lambda: {},
            style_getter=lambda: STYLE_DEFAULT,
            on_click=lambda event: None,
            remote_emit=fail_remote,
            enabled_sources=lambda: {"nacos": True},
        )
        center.notify_batch([{
            "title": "svc offline",
            "body": "service changed",
            "level": "warning",
            "url": "",
            "source": "nacos",
            "time": 0,
        }])
        self.assertEqual(1, len(tray.balloons))
        self.assertEqual("svc offline", tray.balloons[0][0])


class FakeLoginResponse:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class LoginFallbackTests(unittest.TestCase):
    """Nacos v3 登录地址回退：只有 404 才尝试下一个候选地址。"""

    def client(self, context_path=""):
        return NacosClient("127.0.0.1", 8848, "user", "secret", "dev2v",
                           "ShenZhen", context_path)

    def login_with(self, client, responder):
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(request.full_url)
            return responder(request.full_url)

        with patch("nacos_client.urllib.request.urlopen", fake_urlopen):
            ok = client.login()
        return ok, calls

    def test_404_on_first_candidate_tries_the_next(self):
        def responder(url):
            if "/nacos/v3/" in url:
                return FakeLoginResponse(
                    {"accessToken": "token", "tokenTtl": 1200})
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertTrue(ok)
        self.assertEqual(2, len(calls))
        self.assertTrue(calls[0].endswith("/v3/auth/user/login"))
        self.assertIn("/nacos/v3/auth/user/login", calls[1])

    def test_network_error_stops_without_trying_the_second_candidate(self):
        def responder(url):
            raise urllib.error.URLError("offline")

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertFalse(ok)
        self.assertEqual(1, len(calls))
        self.assertEqual(client._base_urls[0], client.base_url)

    def test_other_http_errors_stop_immediately(self):
        def responder(url):
            raise urllib.error.HTTPError(url, 500, "Server Error", None, None)

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertFalse(ok)
        self.assertEqual(1, len(calls))

    def test_missing_token_continues_while_a_candidate_remains(self):
        def responder(url):
            if "/nacos/v3/" in url:
                return FakeLoginResponse(
                    {"accessToken": "token", "tokenTtl": 1200})
            return FakeLoginResponse({"code": 0})

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertTrue(ok)
        self.assertEqual(2, len(calls))

    def test_missing_token_on_the_final_candidate_stops(self):
        def responder(url):
            return FakeLoginResponse({"code": 0})

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertFalse(ok)
        self.assertEqual(2, len(calls))

    def test_missing_token_with_a_single_candidate_stops(self):
        def responder(url):
            return FakeLoginResponse({"code": 0})

        client = self.client(context_path="custom")
        ok, calls = self.login_with(client, responder)

        self.assertFalse(ok)
        self.assertEqual(1, len(calls))

    def test_failure_restores_the_first_candidate_base_url(self):
        def responder(url):
            raise urllib.error.HTTPError(url, 404, "Not Found", None, None)

        client = self.client()
        ok, calls = self.login_with(client, responder)

        self.assertFalse(ok)
        self.assertEqual(2, len(calls))
        self.assertEqual(client._base_urls[0], client.base_url)


if __name__ == "__main__":
    unittest.main()
