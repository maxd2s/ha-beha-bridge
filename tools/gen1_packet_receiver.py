#!/usr/bin/env python3
"""Bounded LAN receiver for the iPhone's experimental ESPTouch unicast test.

The phone emits the RF traffic near the heater. This computer only acknowledges
preflight and discards the data. It does not forward or decode credentials, emit
heater acknowledgements, enrol a heater, or access any router/cloud API.
Packet lengths themselves encode secrets: never log or capture them.
"""
import argparse
import ipaddress
import socket
import time
import uuid


def preflight_reply(data):
    prefix = b"BEHA-GEN1-HELLO:"
    if not data.startswith(prefix):
        return None
    try:
        nonce = data[len(prefix):].decode("ascii")
        if str(uuid.UUID(nonce)).upper() != nonce.upper():
            return None
    except (ValueError, UnicodeError):
        return None
    return b"BEHA-GEN1-READY:" + nonce.encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True, help="This computer's private LAN IPv4")
    parser.add_argument("--seconds", type=int, default=1800)
    args = parser.parse_args()
    address = ipaddress.IPv4Address(args.bind)
    if not any(address in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        parser.error("Bind must be an RFC1918 private IPv4 address")
    if not 1 <= args.seconds <= 3600:
        parser.error("Duration must be 1–3600 seconds")
    deadline = time.monotonic() + args.seconds
    peers = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((str(address), 7001))
        sock.settimeout(1)
        print("Local packet receiver ready. Payloads and packet lengths are discarded.", flush=True)
        while time.monotonic() < deadline:
            try:
                data, peer = sock.recvfrom(2048)
            except socket.timeout:
                continue
            response = preflight_reply(data)
            if response:
                sock.sendto(response, peer)
                if peer not in peers:
                    peers.add(peer)
                    print("iPhone preflight acknowledged.", flush=True)
    print("Local packet receiver stopped.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
