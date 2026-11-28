# Per-heater routing examples

The [migration guide](MIGRATION.md) gives the required order. The examples below
are templates, not commands to paste unchanged into an unknown router. Reserve
the heater's address, confirm your LAN subnet and WAN interface list, and take a
router backup first. Do not change Plume/mesh configuration or the shared SSID
merely to migrate a heater.

## MikroTik / RouterOS

The deployed method was verified on RouterOS 7.25.1. These example values are
fictional: heater `192.168.1.40`, HA `192.168.1.10`, router `192.168.1.1`, capture
computer `192.168.1.20`, LAN `192.168.1.0/24`, WAN interface list `WAN`. Replace
all of them consistently, use a unique comment per heater, and add rules once.

For the temporary Gen 1 bootstrap capture, while the computer listener runs:

```routeros
/ip firewall nat add chain=srcnat action=src-nat src-address=192.168.1.40 dst-address=192.168.1.20 protocol=tcp dst-port=19443 to-addresses=192.168.1.1 comment="BEHA-example-capture-hairpin"
/ip firewall nat add chain=dstnat action=dst-nat src-address=192.168.1.40 dst-address=!192.168.1.0/24 protocol=tcp dst-port=443 to-addresses=192.168.1.20 to-ports=19443 comment="BEHA-example-capture-https"
```

When capture ends, remove exactly those temporary rules:

```routeros
/ip firewall nat remove [find where comment="BEHA-example-capture-https"]
/ip firewall nat remove [find where comment="BEHA-example-capture-hairpin"]
```

For the permanent Gen 1 gateway on HA:

```routeros
/ip firewall nat add chain=srcnat action=src-nat src-address=192.168.1.40 dst-address=192.168.1.10 protocol=tcp dst-port=18443,18883 to-addresses=192.168.1.1 comment="BEHA-example-gen1-hairpin"
/ip firewall nat add chain=dstnat action=dst-nat src-address=192.168.1.40 dst-address=!192.168.1.0/24 protocol=tcp dst-port=8883 to-addresses=192.168.1.10 to-ports=18883 comment="BEHA-example-gen1-mqtt"
/ip firewall nat add chain=dstnat action=dst-nat src-address=192.168.1.40 dst-address=!192.168.1.0/24 protocol=tcp dst-port=443 to-addresses=192.168.1.10 to-ports=18443 comment="BEHA-example-gen1-bootstrap"
```

If the router is already a synchronized NTP server and its input firewall permits
this heater to use it, redirect Gen 1 time requests locally:

```routeros
/ip firewall nat add chain=dstnat action=redirect src-address=192.168.1.40 protocol=udp dst-port=123 comment="BEHA-example-gen1-local-time"
```

A redirect alone does **not** enable or synchronize an NTP server. Configure local
time service first, or use destination NAT to an existing synchronized LAN NTP
server with an appropriate return route.

After local control works, block this heater's WAN forwarding. The following uses
its reserved IPv4 address. Place it before fasttrack and established accepts;
check rule ordering in your actual firewall:

```routeros
/ip firewall filter add chain=forward action=drop src-address=192.168.1.40 out-interface-list=WAN place-before=0 comment="BEHA-example-heater-WAN-block"
```

On a directly attached network, a source-MAC match is another option. Routed
networks may not preserve the heater's source MAC, so do not assume it always
works. Account for IPv6 separately if a device/network uses it.

Inspect only this heater's connection-tracking records. End its old external
sessions when enabling isolation/redirection; do not flush all household
connections. RouterOS REST 7.25 returns address and port fields separately. A
redirected MQTT connection still displays its original cloud destination in the
original tuple: verify `reply-src-address` is HA, `reply-src-port` is 18883 and
`dstnat` is true before mistaking it for a cloud connection.

Existing hotspot, policy routing, VPN, NAT or fasttrack rules can change how these
examples behave. Confirm packet counters and real HA readback, not just that a
rule was accepted.

## Gen 1 DHCP renewal workaround

A WRF01 5.2 / controller 1.3RC8 device stopped answering on its existing TLS/MQTT
connection at DHCP renewal, even though its Wi-Fi association and IP address
remained unchanged. With a 30-minute lease it failed near the 15-minute renewal;
a controlled two-minute lease reproduced the failure at the one-minute renewal.
MQTT keep-alive traffic did not prevent it. Check the DHCP event time as well as
the gateway's later timeout: the timeout is detection, not necessarily the trigger.

For this observed issue, assign an infinite lease to **that heater's existing
static reservation**, not to the shared DHCP server. Record its prior setting
first. Example using the fictional MAC/address below:

```routeros
/ip dhcp-server lease print detail where mac-address=00:11:22:33:44:55
/ip dhcp-server lease set [find where mac-address=00:11:22:33:44:55 and address=192.168.1.40] lease-time=4294967295s
```

The value is DHCP's infinite lifetime (`0xffffffff`), defined by
[RFC 2131 section 3.3](https://www.rfc-editor.org/rfc/rfc2131.html#section-3.3).
On tested RouterOS 7.25.1 it displays as `7101w3d6h28m15s`. A captured offer
contained DHCP option 51 value `4294967295`; after acceptance the bound lease
had no `expires-after`. Setting `0s` instead inherited the server's finite lease
in this test, so do not infer success solely from the configuration command.

The heater must obtain the new lease. Restart it normally, without resetting or
reenrolling it, then verify that it retains its address and has no lease expiry.
Confirm fresh readings and off/on after an idle interval. The gateway does not
rewrite a target periodically or on reconnect. Explicit power/lock requests use
the latest confirmed target from the current session, as described in the
[control notes](../beha_gen1/DOCS.md#onoff-timing-investigation).

For rollback, restore this reservation's recorded lease setting and obtain a new
lease. A longer finite lease postpones renewal; it does not remove this trigger.
This workaround was tested on one firmware/network combination and should not
be imposed on every heater without evidence of the same problem.

Other DHCP servers may expose an infinite lease under a different setting.
Verify the offered lifetime and the client's accepted lease. A static DHCP
reservation alone does not imply an infinite lease. If an infinite lease is not
supported, a long finite lease is a temporary mitigation; this project has not
validated configuring a static IP directly on WRF01.

## Other routers

Gen 2 broker provisioning is router-independent; apply that router's per-device
WAN filtering after local verification.

Gen 1 needs per-device destination NAT for HTTPS and TLS MQTT, correct return
routing, local DNS/time and a WAN block. OpenWrt or other firewalls with equivalent
features can implement this design, but their commands have not been validated
in this project. Hairpin NAT is unnecessary when normal routing already sends
replies back through the NAT router. A router without per-device redirection
cannot implement this specific Gen 1 migration merely by adding a DNS entry:
HTTPS/MQTT ports and bootstrap behavior also need handling.

For both generations, keeping the same SSID is compatible with WAN isolation.
This procedure does not create a VLAN and does not claim LAN client isolation.

RouterOS reference: [NAT and hairpin routing](https://help.mikrotik.com/docs/spaces/ROS/pages/3211299/NAT)
explains the translation and connection-tracking behavior; [FastTrack documentation](https://help.mikrotik.com/docs/spaces/ROS/pages/130220087/Connection%20tracking)
explains why existing accelerated connections must be ended when applying a new block.
