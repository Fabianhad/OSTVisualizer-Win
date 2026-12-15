import ssl
import unittest
import urllib.error
import urllib.request

from ost_visualizer.infrastructure.external.https_transport import (
    https_opener,
    https_request,
    require_https,
)

_REFUSED_URLS = (
    "http://example.invalid/api",
    "file:///C:/Windows/win.ini",
    "ftp://example.invalid/file",
    "data:text/plain,hello",
    "example.invalid/api",
    "",
)


class RequireHttpsTests(unittest.TestCase):
    def test_https_urls_are_returned_unchanged_in_any_scheme_case(self):
        for url in ("https://example.invalid/api", "HTTPS://example.invalid/api"):
            with self.subTest(url=url):
                self.assertEqual(require_https(url), url)

    def test_every_other_scheme_is_refused_with_the_url_in_the_message(self):
        for url in _REFUSED_URLS:
            with self.subTest(url=url):
                with self.assertRaises(ValueError) as raised:
                    require_https(url)
                self.assertEqual(
                    str(raised.exception), f"Only https URLs are opened: {url!r}"
                )


class HttpsRequestTests(unittest.TestCase):
    def test_the_request_matches_one_built_directly(self):
        url = "https://example.invalid/api/validate?x=1"
        body = b'{"a": 1}'
        headers = {"Content-Type": "application/json"}
        built = https_request(url, method="POST", data=body, headers=headers)
        direct = urllib.request.Request(url, data=body, headers=headers, method="POST")
        self.assertEqual(
            (built.full_url, built.get_method(), built.data, built.header_items()),
            (direct.full_url, direct.get_method(), direct.data, direct.header_items()),
        )

    def test_a_get_request_has_no_body_and_no_headers(self):
        built = https_request("https://example.invalid/api/version", method="GET")
        self.assertEqual(
            (built.full_url, built.get_method(), built.data, built.header_items()),
            ("https://example.invalid/api/version", "GET", None, []),
        )

    def test_a_request_for_another_scheme_is_refused(self):
        for url in _REFUSED_URLS:
            with self.subTest(url=url), self.assertRaises(ValueError):
                https_request(url, method="GET")


class HttpsOpenerTests(unittest.TestCase):
    def setUp(self):
        self.context = ssl.create_default_context()
        self.opener = https_opener(self.context)

    def test_only_https_is_handled_and_with_the_given_context(self):
        https = [
            h
            for h in self.opener.handlers
            if isinstance(h, urllib.request.HTTPSHandler)
        ]
        self.assertEqual(len(https), 1)
        self.assertIs(https[0]._context, self.context)
        for refused in (
            urllib.request.HTTPHandler,
            urllib.request.FileHandler,
            urllib.request.FTPHandler,
            urllib.request.DataHandler,
        ):
            with self.subTest(handler=refused.__name__):
                self.assertFalse(any(type(h) is refused for h in self.opener.handlers))

    def test_other_schemes_fail_as_unknown_without_opening_anything(self):
        for url in (
            "http://example.invalid/api",
            "file:///C:/Windows/win.ini",
            "ftp://example.invalid/file",
            "data:text/plain,hello",
        ):
            with self.subTest(url=url):
                with self.assertRaises(urllib.error.URLError) as raised:
                    self.opener.open(url, timeout=1)
                self.assertIn("unknown url type", str(raised.exception.reason))

    def test_a_redirect_from_https_to_another_scheme_is_not_followed(self):
        redirect = next(
            h
            for h in self.opener.handlers
            if isinstance(h, urllib.request.HTTPRedirectHandler)
        )
        request = urllib.request.Request("https://example.invalid/api")
        for target in ("http://example.invalid/api", "file:///C:/Windows/win.ini"):
            with self.subTest(target=target):
                follow = redirect.redirect_request(
                    request, None, 302, "Found", {}, target
                )
                with self.assertRaises(urllib.error.URLError) as raised:
                    self.opener.open(follow, timeout=1)
                self.assertIn("unknown url type", str(raised.exception.reason))


if __name__ == "__main__":
    unittest.main()
