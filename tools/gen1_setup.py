#!/usr/bin/env python3
"""Experimental Gen 1 diagnostics and ESPTouch enrolment; no cloud access.

Packet encoding follows EspressifApp/EsptouchForAndroid (DatumCode/DataCode).
Enrolment joins Wi-Fi only: it deliberately does not send the final /init token
or claim that a broker override is supported. Profiles contain secrets and must
be kept outside Git. Never print packet lengths, request URLs or credentials.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import select
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request


def mac_bytes(value):
    result = bytes.fromhex(value.replace(":", "").replace("-", ""))
    if len(result) != 6:
        raise ValueError("A six-byte MAC address is required")
    return result


def crc8(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0x8C if value & 1 else 0)
    return value


def esptouch_lengths(ssid, password, bssid, local_ip):
    ssid, password = ssid.encode("utf-8"), password.encode("utf-8")
    bssid = mac_bytes(bssid)
    ip = ipaddress.IPv4Address(local_ip).packed
    if not 1 <= len(ssid) <= 32 or not 8 <= len(password) <= 63:
        raise ValueError("SSID or WPA2 password length is invalid")
    total = 9 + len(password) + len(ssid)
    data = bytearray([total, len(password), crc8(ssid), crc8(bssid), 0])
    data.extend(ip + password + ssid)
    checksum = 0
    for byte in data:
        checksum ^= byte
    data[4] = checksum
    indexed = list(enumerate(data))
    insertion = 5
    for offset, byte in enumerate(bssid):
        indexed.insert(min(insertion, len(indexed)), (total + offset, byte))
        insertion += 4
    lengths = []
    for index, byte in indexed:
        check = crc8(bytes([byte, index]))
        lengths.extend((40 + (check & 0xF0) + (byte >> 4),
                        40 + 0x100 + index,
                        40 + ((check & 0x0F) << 4) + (byte & 0x0F)))
    return lengths, total


def decode_ack(packet, expected_length, expected_mac):
    if len(packet) != 11 or packet[0] != expected_length:
        return None
    if packet[1:7] != mac_bytes(expected_mac):
        return None
    address = ipaddress.IPv4Address(packet[7:11])
    if (not address.is_private or address.is_loopback or address.is_unspecified
            or address.is_reserved or address.is_multicast or address.is_link_local):
        return None
    return {"mac": packet[1:7].hex(), "ip": str(address), "network_joined": True}


def enrol(profile, local_ip, seconds=90, multicast=False, interface=None):
    lengths, total = esptouch_lengths(profile["ssid"], profile["password"],
                                     profile["bssid"], local_ip)
    mac_bytes(profile["device_id"])
    if not 10 <= seconds <= 300:
        raise ValueError("Enrolment window must be 10–300 seconds")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        if interface:
            if sys.platform == "darwin":
                sender.setsockopt(socket.IPPROTO_IP, 25, socket.if_nametoindex(interface))
            elif hasattr(socket, "SO_BINDTODEVICE"):
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                                  interface.encode() + b"\0")
            else:
                raise ValueError("Binding a network interface is unsupported on this OS")
        sender.bind((local_ip, 0))
        sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                          socket.inet_aton(local_ip))
        receiver.bind(("0.0.0.0", 18266))
        receiver.setblocking(False)
        start = time.monotonic()
        sequence = 0
        guide = 0
        while time.monotonic() - start < seconds:
            elapsed = time.monotonic() - start
            if elapsed < seconds - 5:
                if elapsed % 6 < 2:
                    size = (515, 514, 513, 512)[guide % 4]
                    group = 1 + (guide // 4) % 100
                    guide += 1
                else:
                    size = lengths[sequence % len(lengths)]
                    group = 1 + (sequence // 3) % 100
                    sequence += 1
                # Keep all three lengths for each data byte on the same group.
                host = f"234.{group}.{group}.{group}" if multicast else "255.255.255.255"
                sender.sendto(b"\x01" * size, (host, 7001))
            ready, _, _ = select.select([receiver], [], [], 0.008)
            if ready:
                packet, _ = receiver.recvfrom(512)
                result = decode_ack(packet, total, profile["device_id"])
                if result:
                    return result
        raise TimeoutError("No matching heater enrolment acknowledgement")


def read_device(host):
    address = ipaddress.IPv4Address(host)
    if (not address.is_private or address.is_loopback or address.is_unspecified
            or address.is_reserved or address.is_multicast or address.is_link_local):
        raise ValueError("Use the heater's private IPv4 address")
    # WRF01 5.2 serves a legacy, self-signed TLS endpoint. This exception is
    # restricted to direct private-IP diagnostics; never use it for cloud APIs.
    context = ssl._create_unverified_context()
    context.set_ciphers("AES256-SHA256:AES128-SHA256:AES256-SHA:AES128-SHA:@SECLEVEL=0")
    result = {}
    for command in ("info", "status"):
        with urllib.request.urlopen(f"https://{address}/client?command={command}",
                                    context=context, timeout=8) as response:
            result[command] = json.loads(response.read(16385))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    read = sub.add_parser("read")
    read.add_argument("host")
    setup = sub.add_parser("enrol")
    setup.add_argument("--profile", type=Path, required=True)
    setup.add_argument("--local-ip", required=True)
    setup.add_argument("--seconds", type=int, default=90)
    setup.add_argument("--multicast", action="store_true")
    setup.add_argument("--interface", help="Wi-Fi interface, especially on a multihomed host")
    args = parser.parse_args()
    try:
        if args.command == "read":
            result = read_device(args.host)
        else:
            profile = json.loads(args.profile.read_text())
            result = enrol(profile, args.local_ip, args.seconds, args.multicast, args.interface)
        print(json.dumps(result, indent=2))
    except (ValueError, KeyError, OSError, urllib.error.URLError) as error:
        # urllib exceptions can include secret-bearing URLs. Print type only.
        parser.exit(1, f"Gen 1 operation failed ({type(error).__name__}).\n")


if __name__ == "__main__":
    main()
