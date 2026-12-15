import unittest

from starlette.requests import Request

from app.web.security import Security, WebConfig, WebError


class ExternalNavigationTests(unittest.TestCase):
    def check_request(self, *, path="/", method="GET", local=False, **changes):
        config = WebConfig(
            "127.0.0.1", 8765, b"x" * 32,
            access_mode="local" if local else "reverse_proxy",
            public_origin="" if local else "https://example.org:8443",
        )
        headers = {
            "host": config.authority, "x-forwarded-proto": "https",
            "sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate",
            "sec-fetch-dest": "document",
        }
        headers.update(changes)
        request = Request({
            "type": "http", "scheme": "http", "method": method,
            "client": ("127.0.0.1", 40000), "path": path, "query_string": b"",
            "headers": [(k.encode(), v.encode()) for k, v in headers.items() if v],
        })
        Security(config).validate_transport(request)

    def test_link_and_direct_navigation(self):
        self.check_request()
        self.check_request(**{"sec-fetch-site": "none"})
        self.check_request(**{"sec-fetch-site": "same-origin"})

    def test_other_cross_site_requests_stay_blocked(self):
        for case in (
            {"path": "/api/v1/auth/session"}, {"path": "/api/v1/auth/challenge"},
            {"method": "POST"}, {"local": True}, {"sec-fetch-dest": "iframe"},
            {"sec-fetch-mode": "cors"}, {"sec-fetch-mode": ""},
            {"sec-fetch-site": "cross-site, same-origin"},
            {"origin": "https://other.example"}, {"x-forwarded-proto": "http"},
        ):
            with self.subTest(case=case), self.assertRaises(WebError) as caught:
                self.check_request(**case)
            self.assertEqual(caught.exception.status, 403)
