import hashlib
import socket
import unittest

from tools.gen1_setup import crc8, decode_ack, esptouch_lengths


class Gen1EnrolmentTests(unittest.TestCase):
    def test_matches_espressif_java_vectors(self):
        # Generated independently with Espressif's unmodified DatumCode,
        # DataCode, ByteUtil and CRC8 Java implementations, 2026-11-27.
        cases = [
            ("TestWiFi", "testpass123", "010203040506", "192.168.1.25",
             "5517e2761546ce9ea16fa907aad08e1b0203863856924eb8e74342c1abb6fe50"),
            ("Café", "pässword42", "aabbccddeeff", "10.0.0.17",
             "e8348834234ae58b7f05f967420f357a546ea46d1e6a9e77862c9c804b8ca058"),
            ("a" * 32, "b" * 63, "112233445566", "172.16.0.250",
             "33531c33a319ada527787509fdaf2174c395b92df25aa51442ce2d293cab5b59"),
        ]
        for ssid, password, bssid, address, digest in cases:
            with self.subTest(ssid=ssid):
                lengths, total = esptouch_lengths(ssid, password, bssid, address)
                encoded = ",".join(map(str, lengths)).encode()
                self.assertEqual(hashlib.sha256(encoded).hexdigest(), digest)
                self.assertEqual(total, 9 + len(ssid.encode()) + len(password.encode()))

    def test_crc_known_vector(self):
        self.assertEqual(crc8(b"123456789"), 0xA1)

    def test_ack_requires_selected_heater_and_valid_address(self):
        mac = "010203040506"
        ack = bytes([27]) + bytes.fromhex(mac) + socket.inet_aton("192.168.1.40")
        self.assertEqual(decode_ack(ack, 27, mac)["ip"], "192.168.1.40")
        self.assertIsNone(decode_ack(ack, 28, mac))
        self.assertIsNone(decode_ack(ack, 27, "aabbccddeeff"))
        self.assertIsNone(decode_ack(ack[:-1], 27, mac))
        self.assertIsNone(decode_ack(ack[:7] + b"\x00" * 4, 27, mac))
        for invalid in ("255.255.255.255", "224.0.0.1", "169.254.1.2", "8.8.8.8"):
            self.assertIsNone(decode_ack(ack[:7] + socket.inet_aton(invalid), 27, mac))

    def test_invalid_credentials_and_bssid_are_rejected(self):
        for ssid, password, bssid in [("", "testpass123", "010203040506"),
                                      ("ok", "short", "010203040506"),
                                      ("ok", "testpass123", "010203")]:
            with self.assertRaises(ValueError):
                esptouch_lengths(ssid, password, bssid, "192.168.1.25")


if __name__ == "__main__":
    unittest.main()
