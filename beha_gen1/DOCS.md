# BEHA Gen 1 LAN Gateway

A separate Home Assistant add-on for enrolled DeviceDrive WRF01 heaters. It
terminates their legacy TLS MQTT connection locally and publishes climate,
power, child-lock, connection and last-reading entities through HA MQTT discovery.
The Gen 2 bridge can continue running unchanged.

For the full credential-capture, routing and verification sequence, start with
[the Gen 1/Gen 2 migration guide](../docs/MIGRATION.md).

## Installation

Install Mosquitto and this add-on. Configure each heater with its 12-character
MAC-derived `device_id`, display `name`, enrollment token and existing MQTT
password. These are device credentials, not the BEHA account password. Obtain
them from your own authorized enrollment/diagnostic capture. Do not paste them
into an issue or commit them to Git. The gateway accepts only configured devices. Run only one Gen 1 gateway per
MQTT broker; a local installation and a repository installation must not run
simultaneously. Preserve `/data` (especially local credentials and TLS files)
when moving an existing installation to another add-on slug.

Enable **Start on boot** and **Watchdog**, then start the add-on. HA's local
Mosquitto credentials are supplied by Supervisor. The gateway generates a
persistent private TLS key/certificate and local bootstrap credentials in `/data`.
Include its data in HA backups; losing the local credentials can strand devices
that have adopted them.

## Routing and internet isolation

Keep the heater's DHCP address reserved. On a router capable of per-device NAT:

1. Redirect only that heater's external TCP **8883** to HA TCP **18883**.
2. Redirect only that heater's external TCP **443** to HA TCP **18443**.
3. When HA and the heater share a subnet, add hairpin source NAT for those
   redirected connections so replies return through the router.
4. Provide local NTP; WRF01 uses external NTP addresses unless UDP 123 is redirected
   to a synchronized local time server. Keep DHCP and DNS available.
5. Block the heater's WAN forwarding before established/fasttrack accept rules.
   Remove its old external connection-tracking entries when enabling isolation.

These changes must be scoped to the heater, not every client or the whole SSID.
The gateway itself has no cloud client. The original logical broker hostname is
preserved in local bootstrap responses, with per-heater NAT delivering traffic
here. DNS still needs to resolve that hostname; this setup does not claim to
remove router DNS dependencies or to replace firmware configuration directly.
The HTTPS endpoint supplies local credentials when a known heater requests them.
A real heater requested local bootstrap after a normal power cycle with WAN
blocked, then connected and reported state locally. A subsequent gateway restart authenticated the heater with its generated local
credential (not the imported cloud credential), and HA command/readback passed.

The shipped ports avoid Mosquitto's usual 1883/8883 bindings. Redirecting encrypted
8883 directly to unencrypted 1883 will not work. WRF01 needs legacy TLS 1.2 RSA
cipher suites, confined to these heater endpoints. Do not expose them on WAN.

## Controls and availability

The climate entity provides a 5–30°C target in 0.5°C steps and off/heat controls.
A child-lock switch is available for the same custom thermostat card as Gen 2.
No optimistic state is published: only a heater report changes the displayed
value. Retained, delayed and disconnected HA commands are discarded, not replayed
when a heater reconnects.

Gen 1 power-off writes `heater_mode="0"`; power-on writes `"2"`. Child lock
uses `child_lock="0"` or `"1"`. These were verified on WRF01 5.2 / controller
1.3RC8 by HA commands and fresh readback with WAN blocked. Mode 2 differs from
Gen 2's remote mode 3, so this add-on does not offer a Gen 2 mode selector.
Alarm flags are not exposed as a meaningful fault sensor.

Gen 1 availability follows the authenticated MQTT session and its negotiated
keepalive, rather than Gen 2's 90-second reading interval. The last-reading
sensor changes only on actual state reports. Pings, reconnections and cached
retained state never refresh its timestamp. On backend reconnect HA can display
its retained last-known state; that is not a new heater measurement. The gateway
health entity expires after 30 seconds without its heartbeat.

Add the heater to `tools/heaters_dashboard.py` input using its ID and name. The
result uses the same `custom:beha-thermostat-card`, equal dial dimensions and
child-lock position. A Gen 1 heater's entity IDs follow `beha_lan_<device_id>`;
its transport topics are separate (`beha_gen1/...`) to avoid collisions with
an existing Gen 2 bridge.

### On/off timing investigation

**Version 0.1.2 requests immediate status using the existing firmware method
`{"com.beha.heater":{"enable_notify":[1]}}`.** It is added to control messages
after their settings, and sent alone once after a successful MQTT subscription.
The argument is a JSON array containing an integer number of seconds, not a
boolean or a string. The controller processes the method after target/mode/lock
and queues a status event immediately. No periodic poll or firmware patch is used.

Live measurements with WAN blocked fell from about 3.4 seconds to 0.405–0.411
seconds from gateway send to matching report (0.48–0.50 seconds through HA).
The subscription read returned Off / 18°C / unlocked without setting any controls.
The native delayed report can still arrive later. Both are real heater reports;
neither MQTT delivery nor a cached value is treated as confirmation. These timings
measure application readback, not physical relay switching.

Static analysis of controller 1.3RC8 found mode and target changes calling the
status timer function at `0x2d1fc`, which starts a 3000 ms timer. Its JSON parser
at `0x32790` accepts `enable_notify` as an array, queues event `0x18`, and the event
handler at `0x2cac0` queues event `5` (SEND_STATUS). This provides a supported
application path around the reporting delay. Analysis uses application base
`0x1f000`; addresses are specific to this controller image.

The vendor controller download contains a Nordic DFU signed command with a
64-byte ECDSA P-256/SHA-256 signature and a SHA-256 hash matching the extracted
132996-byte application. Modifying the application would invalidate that signed
hash. Bootloader signature enforcement and physical recovery have not been tested.
The working solution above leaves both heater firmware components unchanged.

Earlier investigation (gateway 0.1.1):

On the tested WRF01 5.2 / controller 1.3RC8, successful on/off commands took
about 3.4 seconds to produce a confirming heater report. The gateway socket
write took about 1 ms. A diagnostic MQTT QoS 1 test received delivery
acknowledgements in about 40 ms, but that did not guarantee an application
status reply.

A further bounded comparison tested compact JSON, LF/CRLF endings, a trailing
serial EOT byte, and a shorter MQTT topic against the normal format. All produced
matching reports in about 3.4 seconds on the tested heater. None is enabled in
production. Debug logging was reported as enabled, but the attempted HTTP setup
command was rejected; no supported network switch for it was established.
These observations do not distinguish physical relay timing from reporting delay.
The shared dashboard shows pending power/lock feedback immediately, while
keeping actual state dependent on heater reports. That UI change alone did not
reduce the confirmation interval; the 0.1.2 method above does.

Two distinct failures were observed: DHCP renewal broke the network session
(see below), and mode-only commands could go unanswered after application idle
even on a live connection. Setting the existing target still returned a full
report immediately.

Version 0.1.1 sends power/child-lock commands together with the target from the
latest valid report on the **same uninterrupted MQTT session**. Child-lock
commands also include the confirmed power mode so locking an Off heater does
not turn it on. This is a companion write during an explicit user control
request, not a periodic target write or an automatic recovery loop. New physical
dial reports replace the snapshot. HA state still changes only after a matching
heater report.

Snapshots are discarded on disconnect/reconnect; commands prepared for an old
connection cannot be sent to a replacement connection. If a valid snapshot is
not yet available, the mode-only command is used with `enable_notify`. Version
0.1.1 could require a deliberate target write or physical reading after restart.
Version 0.1.2's subscription read establishes current state without that write;
the gateway never recovers by replaying a stale retained HA target.

Empty read requests, alternate scalar encodings and periodic application
heartbeats did not resolve these failures and are not enabled. Commands use the
captured cloud topic format with a unique `$.mid` and per-device `$.to`. The
tested WRF01 subscribes at QoS 0, and controls are sent at QoS 0.

### DHCP renewal can look like sleep

On the tested WRF01 5.2, the TLS/MQTT connection stopped answering when the
heater renewed its DHCP lease, while Wi-Fi association remained up. A 30-minute
lease triggered the failure around its 15-minute renewal. A controlled two-minute
lease moved the failure to its one-minute renewal. Periodic MQTT traffic did not
prevent it. This establishes the renewal trigger on the tested device/network;
it does not establish a particular internal firmware defect or affect every Gen 1.

The deployed workaround is an infinite DHCP lease for **only the heater's existing
reserved address**. RouterOS 7.25.1 accepted `lease-time=4294967295s`; a captured
DHCP offer contained option 51 value `4294967295`, and the accepted bound lease
had no expiry. Setting `0s` inherited the server's 30-minute lease in this test,
so checking the actual offer/bound lease matters. The shared DHCP server, other
clients, Wi-Fi, NAT and WAN block remained unchanged.

See [the routing guide](../docs/ROUTING.md#gen-1-dhcp-renewal-workaround) for the
scoped command, rollback and other-router considerations. A long finite lease
only postpones this failure; it is not equivalent to an infinite lease. The
add-on cannot change the router's DHCP settings automatically.

Timestamped logs now distinguish `Command sent` (socket write), `Command confirmed`
(a fresh matching heater report), and connection closure with its exception type,
last MQTT packet type and idle duration. Incomplete reports log only recognized
field names. Raw MQTT topics and credential values are never logged.

## Verification

Version 0.1.1's combined-command test preserved an 18°C target through off/on
and lock/unlock while Off. After three minutes with no setting writes, Off was
confirmed in 3.46 seconds and On in 3.65 seconds, without a separate temperature
command before either action. The device retained its infinite DHCP lease and
WAN block. The finite-lease failure was separately reproduced by shortening the
lease to two minutes, causing failure at the one-minute renewal. These are bounded
tests on the firmware above, not a claim of long-term verification on every Gen 1.

On 2026-11-28, a real WRF01 5.2 heater passed HA target 19.5→20→19.5°C,
climate off/on, and lock/unlock with WAN blocked throughout. Firmware and Wi-Fi
enrollment were unchanged. A physical wheel change to 20.5°C reached HA without a command from the gateway.
Stopping the add-on made the climate unavailable; restarting it allowed the
heater to reconnect automatically and a new 20.5°C command/readback succeeded.
A subsequent full heater power cycle with WAN blocked reached the local
bootstrap endpoint, established a new TLS MQTT session to HA and reported the
preserved 20.5°C target. No Mac listener or cloud connection was involved. After another gateway restart,
the heater authenticated with the generated local credential and confirmed an
HA command again; the imported cloud credential was no longer required for that
session.

Run `python -m unittest tests.test_gen1_gateway` for parser bounds, credential
persistence, MQTT identity isolation, real socket command/readback, bootstrap,
retained-command rejection, and reading-age behavior. Tests do not contact a
heater or cloud service.
