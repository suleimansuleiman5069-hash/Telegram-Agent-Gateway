from __future__ import annotations

import unittest

from origin_security import is_same_origin


class SameOriginValidationTests(unittest.TestCase):
    def test_accepts_exact_https_origin(self) -> None:
        self.assertTrue(
            is_same_origin(
                "https://telegram-mcp-edge-production.up.railway.app",
                "https://telegram-mcp-edge-production.up.railway.app",
            )
        )

    def test_normalizes_default_https_port(self) -> None:
        self.assertTrue(
            is_same_origin(
                "https://gateway.example:443",
                "https://gateway.example",
            )
        )

    def test_rejects_cross_scheme_same_host(self) -> None:
        self.assertFalse(
            is_same_origin("http://gateway.example", "https://gateway.example")
        )

    def test_rejects_host_suffix_and_subdomain_confusion(self) -> None:
        self.assertFalse(
            is_same_origin("https://gateway.example.attacker.test", "https://gateway.example")
        )
        self.assertFalse(
            is_same_origin("https://sub.gateway.example", "https://gateway.example")
        )

    def test_rejects_missing_opaque_and_malformed_origins(self) -> None:
        for origin in (None, "", "null", "not a URL", "ftp://gateway.example"):
            with self.subTest(origin=origin):
                self.assertFalse(is_same_origin(origin, "https://gateway.example"))

    def test_rejects_url_components_that_are_not_part_of_an_origin(self) -> None:
        for origin in (
            "https://gateway.example/path",
            "https://gateway.example/?x=1",
            "https://user@gateway.example",
            "https://gateway.example#fragment",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(is_same_origin(origin, "https://gateway.example"))


if __name__ == "__main__":
    unittest.main()
