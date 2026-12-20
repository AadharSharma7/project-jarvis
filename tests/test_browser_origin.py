import unittest

from jarvis.app import allowed_socket_origin, public_origin


class BrowserOrigins(unittest.TestCase):
    def test_local_defaults(self):
        for host in ("localhost:8765", "127.0.0.1:8000", "[::1]:8765"):
            self.assertTrue(allowed_socket_origin(f"http://{host}", host, None))
        self.assertFalse(allowed_socket_origin("http://localhost:80", "localhost:8765", None))
        self.assertFalse(allowed_socket_origin("https://jarvis.example", "jarvis.example", None))

    def test_configured_origin(self):
        origin = public_origin("https://Jarvis.Example:443/")
        self.assertEqual(origin, "https://jarvis.example")
        self.assertTrue(allowed_socket_origin(origin, "jarvis.example:443", origin))
        custom = public_origin("https://jarvis.example:8443")
        self.assertTrue(allowed_socket_origin(custom, "jarvis.example:8443", custom))
        for supplied, host in (
            (origin, "localhost"),
            (origin, "jarvis.example:8443"),
            ("http://jarvis.example", "jarvis.example"),
            ("https://other.example", "jarvis.example"),
            ("null", "jarvis.example"),
        ):
            with self.subTest(origin=supplied, host=host):
                self.assertFalse(allowed_socket_origin(supplied, host, origin))

    def test_invalid_configuration(self):
        for value in ("https://*", "http://jarvis.example", "https://user@jarvis.example",
                      "https://jarvis.example/path", "https://jarvis.example:99999"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                public_origin(value)
