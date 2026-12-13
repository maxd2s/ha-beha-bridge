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

The gateway requests a read-only status every 30 seconds,
including while the heater is Off. Only a valid heater report refreshes the
last-reading timestamp. Keepalive pings, read requests and retained state do not
count as measurements. Controls become unavailable after 90 seconds without a
valid report, even when the network connection is still up. The last-reading
sensor remains visible when unavailable.

Version 0.1.5 closes just the stalled heater socket after three unanswered
status requests and expiry of the current reading. The 10-second maintenance
loop allows at least five seconds for the third reply. With no initial reading
it allows three full 30-second intervals. The heater must reconnect on its own.

Polling pauses while HA's MQTT broker is disconnected. On either a broker or
heater reconnect the gateway immediately requests fresh status. Controls stay
unavailable until a valid report arrives. Commands from an old session are
discarded. Controls also request a report and restart the 30-second read interval.
The gateway health entity expires after 30 seconds without its heartbeat.
For individual heater outages see [connection alerts](../docs/ALERTS.md).

Add the heater to `tools/heaters_dashboard.py` input using its ID and name. The
result uses the same `custom:beha-thermostat-card`, equal dial dimensions and
child-lock position. A Gen 1 heater's entity IDs follow `beha_lan_<device_id>`;
its transport topics are separate (`beha_gen1/...`) to avoid collisions with
an existing Gen 2 bridge.

### Command confirmation and timing

Use gateway **0.1.5 or later**. Power and child-lock commands change only their
requested setting. They must not resend the current target: Gen 1 temperature
writes force Heat and can conflict with an Off request. The temperature companion
write used in 0.1.1–0.1.2 has been removed.

Each control includes the existing firmware method `enable_notify: [1]` to request
an immediate status report. A read-only request also runs once after MQTT
subscription. The same method supplies the periodic read-only requests. None of
these requests invents a state or replays a cached target.
Writes and retries require telemetry less than 90 seconds old. An unconfirmed
power or lock request is retried once after 1.25 seconds on the same connection.
A matching report, newer command or reconnect cancels that retry. Temperature
commands are never retried. The five-second confirmation window starts at the
original send. Late reports still update HA but cannot confirm an expired command.
Confirmation means the heater reported the requested setting, without proving
which action caused the change.

Live gateway-to-report measurements were about 0.4 seconds; HA requests normally
confirmed around 0.5 seconds. The firmware's delayed report may also arrive about
three seconds later. These are measured readback times, not guarantees of physical
relay timing. See [investigation evidence](../docs/GEN1_INVESTIGATION.md) for the
firmware timer, earlier failed approaches and signed firmware analysis. No firmware
modification is required.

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

On the tested WRF01 5.2 / controller 1.3RC8, local target changes, off/on,
child lock and physical wheel feedback passed with WAN blocked. A normal heater
power cycle reached the local bootstrap endpoint, then authenticated to local
MQTT; gateway restart also recovered without a cloud connection.

Gateway 0.1.3 additionally passed repeated On/Off changes and lock/unlock while
Off, preserving the target and remaining Off after the later delayed reports.
These are bounded checks on the listed firmware, not verification of every Gen 1
model. Repeat the [migration checklist](../docs/MIGRATION.md#verification-checklist-and-recovery)
for each heater.

Gateway 0.1.4 was verified while the heater remained Off: five consecutive
reports arrived 30 seconds apart, with target and child lock unchanged. No
setting commands were sent during that observation. Tests also cover stale
readings despite MQTT keepalive, read-only polling and reconnect recovery.

Run `python -m unittest discover -s tests -p 'test_gen1_gateway.py'` for parser
bounds, credential persistence, MQTT identity isolation, socket command/readback,
bootstrap, retained-command rejection, reading age and bounded retry behavior.
Tests do not contact a heater or cloud service.
