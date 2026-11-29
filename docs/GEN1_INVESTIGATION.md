# Gen 1 timing and firmware investigation

Historical evidence from the tested WRF01 5.2 / controller 1.3RC8. Superseded
experiments below are not setup instructions. Use the [current gateway guide](../beha_gen1/DOCS.md)
for deployed behavior and [migration guide](MIGRATION.md) for installation.

## Reporting delay and immediate status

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

Versions 0.1.1–0.1.2 paired power/child-lock commands with the last confirmed
target. **Version 0.1.3 removes that workaround:** controller temperature writes
force Heat and can conflict with Off. Power and lock now write only the requested
setting plus `enable_notify` for fresh readback. They do not resend a temperature
or overwrite another setting from an older snapshot. An unconfirmed power/lock
request is retried once after 1.25 seconds on the same live connection. A newer
command or matching report cancels that retry. Temperature writes are not retried.

Commands prepared for an old connection cannot be sent to a replacement
connection. The subscription read establishes current state without changing
settings; the gateway never recovers by replaying a stale retained HA target.

Empty read requests, alternate scalar encodings and periodic application
heartbeats did not resolve these failures and are not enabled. Commands use the
captured cloud topic format with a unique `$.mid` and per-device `$.to`. The
tested WRF01 subscribes at QoS 0, and controls are sent at QoS 0.

