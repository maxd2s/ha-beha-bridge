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
keepalive, rather than Gen 2's 90-second reading interval. Version 0.1.1 also
sends an empty `{}` application message with MQTT QoS 1 every 30 seconds.
This requires the heater to subscribe at QoS 1; QoS 0-only subscriptions retain
normal MQTT keepalive and log that acknowledged probes are unavailable.
It changes no temperature, power or child-lock setting. The module's PUBACK
confirms network delivery only. A missing acknowledgement for 15 seconds causes
the gateway to mark that session offline and close it at the next maintenance
check (checks run every 10 seconds). Probes defer for five seconds after a
control command and continue through an HA MQTT outage. The last-reading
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

On the tested WRF01 5.2 / controller 1.3RC8, successful on/off commands took
about 3.4 seconds to produce a confirming heater report. The gateway socket
write took about 1 ms. A diagnostic MQTT QoS 1 test received delivery
acknowledgements in about 40 ms, but that did not guarantee an application
status reply.

An intermittent stall after reconnecting was observed: power
commands were delivered without fresh state reports; sending the existing target
temperature restored reporting in the observed tests. That is diagnostic evidence,
not a proven general recovery procedure. The gateway does not automatically
rewrite a cached target, publish optimistic power state, or retry old commands.
Empty QoS 0 read requests and alternate command encodings did not resolve the
stall. Version 0.1.1 uses acknowledged QoS 1 heartbeats to address the separate
idle-session failure; these are not thermostat read requests or automatic
recovery writes. Commands use the captured cloud topic format with a unique
`$.mid` and a per-device `$.to`, rather than a constant `command` suffix.

Timestamped logs now distinguish `Command sent` (socket write), `Command confirmed`
(a fresh matching heater report), and connection closure with its exception type,
last MQTT packet type and idle duration. Incomplete reports log only recognized
field names. Raw MQTT topics and credential values are never logged.

## Verification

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
