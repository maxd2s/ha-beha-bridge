# BEHA Local Setup for iPhone

A native SwiftUI/CoreBluetooth helper for moving one BEHA Gen 2 heater at a time
from the cloud to a local MQTT broker. Version 0.2.2 also contains an experimental
Gen 1 Wi-Fi delivery/read-only inspection flow; it is not a Gen 1 migration wizard. No BEHA account, cloud API, router access,
or third-party Swift dependencies are needed. The existing Wi-Fi SSID and password
can stay unchanged. This is an unofficial community tool.

## What is verified

- The BLE sequence is ported from the Python provisioner proven on firmware
  `smartheater-mk2-2.3`.
- Swift protocol tests cover identity mismatch, unsupported firmware, invalid
  responses, broker acknowledgement failure, interrupted apply, and retained or
  wrong-device MQTT telemetry.
- Both simulator and signed iPhone builds compile with Xcode 26.2.
- The native MQTT client has received live telemetry from a real migrated heater.
- Three additional heaters have completed iPhone migration with version 0.1.4,
  and all three are sending fresh readings to Home Assistant. Pairing required
  retries/restarts; the earlier SMP timeout remains a known failure mode.
- Firmware 2.2 is enabled in 0.1.5 based on analysis of its broker override handler,
  persistent storage and local MQTT path. A Gen 2 heater reporting 2.2 completed
  iPhone migration on 2026-11-27, followed by verified HA temperature, power,
  child-lock and all five control-mode writes with fresh heater readback.
  Other firmware remains inspect-only. Simulator Bluetooth is unavailable.

## Build and install

Open `BehaSetup.xcodeproj` in Xcode, select the BehaSetup target, choose your Apple
development team under Signing & Capabilities, connect and unlock your iPhone,
select it as the run destination, and Run. Enable Developer Mode on the phone if
iOS asks. No signing team or provisioning profile is stored in the repository.
Personal Team installations expire after seven days and need reinstalling.

Requirements: iOS 17+, Xcode 26.2 for the checked-in project, and a local MQTT
broker reachable over home Wi-Fi. To regenerate the project after changing its
specification, install XcodeGen and run:

```sh
xcodegen generate --spec ios/project.yml
swift test --package-path ios
xcodebuild -project ios/BehaSetup.xcodeproj -scheme BehaSetup \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build
```

## Prepare a private setup file

Copy `setup-profile.example.json` **outside the repository**, replace its example
values, and save it with the `.beha-setup` extension. It contains:

```json
{
  "ssid": "Existing Wi-Fi name",
  "password": "your-wifi-password",
  "broker_uri": "mqtt://heater-user:broker-password@192.0.2.10:1883",
  "heaters": [
    {"name": "Example room", "device_id": "aabbccddeeff"}
  ]
}
```

Use the full Wi-Fi MAC/device ID, not the short Bluetooth suffix. MAC separators
are accepted. Broker URIs must fit the firmware's 198-byte limit. Percent-encode
reserved characters in the username/password (`@` becomes `%40`, for example).
`mqtts://` uses normal certificate validation on the phone; the heater has its own
firmware CA bundle, so a successful phone TLS connection does not guarantee the
heater trusts that certificate. Fresh heater telemetry is the final check.

AirDrop the file to your own iPhone and open it with BEHA Local Setup, or save it
to Files and use **Import setup file**. JSON imports also work. Finder file sharing
is enabled for USB transfer. The app keeps the imported settings in memory; it
does not upload them, log them, store them in preferences, or embed them in the
app. The source file remains in Files until you delete it. Keep it private. The
Clear credentials button removes the in-memory settings. Reimport after relaunch.

## Migrate one heater

1. Join the existing home Wi-Fi on the iPhone. Import the file and choose the room.
2. Close the official BEHA app. Put **only that heater** into Gen 2 Link-Up mode.
   Resetting clears its Wi-Fi settings: turn down through 5° → 0 → flashing rES,
   continue until rES scrolls, then wait for Gn.2 followed by 22° and Bluetooth.
3. Tap **Find nearby heaters**, then the matching `BEHA_xxxxxx` device. Allow
   Bluetooth and Local Network access. Accept an iOS pairing request if shown.
4. The helper first checks MQTT login/subscription, establishes the ESP-IDF
   provisioning session, and reads the **full** device ID and firmware. It will
   not configure a mismatched ID or unsupported firmware.
5. Review the heater, Wi-Fi and broker. Tap **Migrate verified heater** and confirm.
   Keep the app foregrounded and stay near the heater.
6. The helper stages Wi-Fi, writes `iothub_override`, checks its exact
   acknowledgement, then applies Wi-Fi. It waits for fresh, non-retained MQTT
   telemetry on this device's raw event topic before reporting success.
7. Verify readings and a target change in Home Assistant. Only then add that
   heater's WAN block on the router and recheck HA. Test a normal reboot as well.

**MQTT verified does not mean HA verified.** The helper does not use an HA token
or assert that the HA bridge is configured correctly. It never publishes MQTT
control commands, changes firewall rules, resets a heater, or flashes firmware.
It does not touch Plume or create a new Wi-Fi network.

## Failure and recovery

Version 0.1.1 saves a bounded diagnostic report automatically in the app's Files
folder as `BEHA-Diagnostics.json`. It records timestamps, app/iOS versions, the
selected heater ID, RSSI, Bluetooth authorization/state, endpoint properties,
operation names, response sizes, exact Apple error domain/code, and setup write
progress. It excludes Wi-Fi names/passwords, broker URIs/credentials, raw GATT
responses, raw MQTT topics/payloads and NSError descriptions/userInfo. iOS does
not expose saved pairing state through public CoreBluetooth APIs, so the report
records authentication/encryption errors rather than guessing whether bonded.

Use **Share diagnostic report** to export it, or retrieve it through Xcode's
device file tools while connected to your own Mac. Nothing is uploaded
automatically. It persists across relaunch, is excluded from device backups,
and is limited to 200 events. No write retries or provisioning behavior were
changed by this diagnostic update.

- If pairing fails after a heater reset, forget **only that heater's** old BEHA
  pairing in iPhone Bluetooth settings, close the BEHA app, and retry Link-Up.
- Every BLE operation and MQTT preflight has a timeout. Stop cancels active work;
  backgrounding the app also stops setup. There is no automatic retry of writes.
- A missing acknowledgement or disconnect can happen after a successful write.
  The helper explicitly reports uncertainty. It never blindly clears the broker
  override, assumes rollback, or blocks internet access after a failure.
- If Wi-Fi settings were applied, allow the heater time to connect and inspect HA
  or broker traffic before resetting it again. The same setup can be repeated
  after checking the current state. Keep cloud-only heaters online until migrated.
- Restoring the original cloud configuration is not an implemented app feature.

## Implementation

`Core/` contains dependency-free wire formats, validation and the provisioning
sequence. `App/` contains the SwiftUI UI, bounded CoreBluetooth transport and a
small read-only MQTT 3.1.1 client using Network.framework. It uses only public iOS
APIs; the private macOS pairing API from the Python experiment is not used.
Endpoint names are resolved from GATT User Description descriptors (0x2901),
matching the working Python provisioner. Missing or ambiguous names stop setup;
there is no guessed UUID fallback. Firmware 2.2 or 2.3 is checked before settings writes.
MQTT credentials are used for a clean, uniquely named observer connection; the
observer never takes the heater's MQTT client ID.

Version 0.1.2 corrects the original port's fixed endpoint UUID lookup. A real
iPhone report showed successful GATT I/O followed by an invalid session response
before any settings writes. The descriptor mapping and its resolved UUIDs are now
included in diagnostics, and swapped/missing/duplicate mappings have regression tests.

Version 0.1.3 also accepts BEHA's actual firmware label `smartheater-mk2- 2.3`
(a space precedes the version), as captured from Office. The version gate still
rejects other firmware versions and prerelease suffixes.

Version 0.1.4 adds a separate, bounded read of `proto-ver` before any protocol
write, so CoreBluetooth can establish secure access first. The read's value is
discarded: ESP-IDF may return an empty or previous response, which is not identity
verification. Failure stops setup without retrying writes, and diagnostics name
the `pairing_read` operation. This follows Apple's documented encrypted-read
pairing mechanism and the read probe used by the Mac provisioner; recovery from
the observed iPhone ATT error 15 **did not succeed in the first hardware test**.
The iPhone's system log showed an unpaired BLE connection, automatic pairing
triggered by the encrypted read, then an SMP handshake timeout after 30 seconds.
No pairing dialog appeared and no protocol/configuration write was sent. A
"Connected" label therefore does not prove that pairing or encryption succeeded.
The log establishes where pairing stopped, not why the handshake timed out.
The app cannot inspect or delete iOS pairing records.

Version 0.1.5 permits the exact Gen 2 version 2.2 (including BEHA's space before
the version number). An actual 2.2 heater passed encrypted access, provisioning
session and full identity checks; the previous 2.3-only gate stopped it before
settings writes. Static analysis of the 2.2 image confirms the same
`iothub_override` acknowledgement and persistent local MQTT path. The existing
identity checks, broker acknowledgement, Wi-Fi apply and fresh-telemetry checks
remain mandatory. The review screen distinguishes this initial 2.2 validation
from previously proven 2.3 migrations; that initial 2.2 live check has now passed.
Diagnostics now include a strictly numeric firmware
label; arbitrary endpoint text and credentials are not recorded.

## Gen 1 Wi-Fi experiment (0.2.2)

For a working Gen 1 migration, follow the [complete migration guide](../docs/MIGRATION.md).
An already-enrolled heater can use the [Gen 1 LAN Gateway](../beha_gen1/DOCS.md)
without resetting Wi-Fi or changing firmware. The gateway is independent of this
phone experiment.

Gen 1 uses ESPTouch v1 Wi-Fi enrollment and a separate HTTPS `/init` token exchange,
not Bluetooth. The phone helper deliberately stops **before `/init`**. The
recovered SDK supplies `token`, `tz` and `dz`; a `master_url` query parameter has
not produced a verified persistent URL override. Local HA control instead uses
per-heater HTTPS/MQTT redirection, verified through a full power cycle and local
credential adoption on WRF01 5.2 / controller 1.3RC8.

### What the phone flow has actually proved

- ESPTouch unicast from a physical iPhone delivered Wi-Fi to a real WRF01 5.2
  heater in six seconds. Full MAC/IP acknowledgement and router association matched.
- Final enrollment required a separate `/init` exchange during setup. That write
  is not implemented by the published phone flow; Wi-Fi delivery alone can expire.
- The phone's subsequent firmware check encountered connection-refused/legacy TLS
  issues. Do not equate its error with rejected Wi-Fi credentials.
- The same pinned SecureTransport reader succeeded against the real heater on
  macOS. The phone's complete HTTPS review flow remains unverified on hardware.
- Fixtures verify ESPTouch encoding, HTTP bounds, pin rejection, acknowledgement
  recovery and bounded connection-refused retries. Simulator BLE is unavailable.

### Experimental setup

Apple's Multicast Networking entitlement was unavailable to the Personal Team
used for testing. This flow uses ordinary unicast UDP from the phone to a
consenting computer on the same subnet; it does not claim that entitlement or
use private iOS APIs. See [Apple's local-network guidance](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy).

Copy [the Gen 1 profile example](setup-profile-gen1.example.json) outside the
repository. Supply the real 2.4 GHz AP BSSID, the receiver's private IPv4 address
and the verified SHA-256 of the heater's HTTPS leaf certificate. The top-level
broker field is retained for profile compatibility; this experiment does not
write it to a Gen 1 heater. Existing profiles without `gen1` keep the Gen 2 flow.

On the receiver computer:

```sh
python3 tools/gen1_packet_receiver.py --bind 192.168.1.10
```

This bounded UDP 7001 receiver acknowledges a random preflight nonce and discards
all other packets. It neither decodes credentials nor invents heater replies.
**Do not capture packet lengths: ESPTouch encodes Wi-Fi credentials in them.**

On the phone, import the private profile, manually join the chosen 2.4 GHz Wi-Fi,
select the heater and close the official BEHA app. Only attempt setup if final
enrollment/recovery is already prepared. Near a heater in its Wi-Fi setup window,
open **Gen 1 Wi-Fi test**, confirm Wi-Fi and tap **Test Gen 1 Wi-Fi enrolment**.
Keep the helper foregrounded. It verifies receiver reachability, sends for up to
90 seconds and accepts only a matching full-MAC acknowledgement from the same
subnet. Success stops at **Wi-Fi verified · review**; it is not local MQTT success.

Stop/backgrounding cancels the flow. The helper cannot read the actual SSID/BSSID,
so it asks the user to confirm Wi-Fi. It never writes a token, broker override or
firmware, and never changes the firewall. Use official enrollment for the supported
migration path instead of treating this experimental flow as a complete replacement.

### Legacy HTTPS and diagnostics

The WRF01 reader uses TLS 1.2 and the device's legacy RSA cipher suites through
SecureTransport, with an exact certificate pin checked before sending HTTP. It
is limited to read-only requests to a private on-subnet address. A unique TLS
session identity prevents cached sessions bypassing a fresh pin check. The total
connect/handshake/read deadline is 15 seconds. This compatibility path does not
change broker/cloud or Gen 2 TLS validation.

`NSPOSIXErrorDomain` 61 means TCP connection refused, before any TLS exchange.
Version 0.2.2 retries only that read failure, after 2/4/6 seconds. It does not retry
writes, certificate failures, generic timeouts or permission failures. **Retry
firmware check** may reuse a recent full-MAC acknowledgement for up to 24 hours;
that is not new discovery, and a new enrollment attempt invalidates it.

WRF01 `/client?command=status` can return invalid JSON due to an unescaped nested
error string. That parse error is not proof of failed Wi-Fi or failed TLS. The
Python diagnostic tool reports failure rather than claiming an enrollment result.

Diagnostics omit credentials, packet lengths, raw replies and request URLs.
The development launch argument `--setup-profile Filename.beha-setup` loads a
private file already in the app's Documents directory; it does not embed secrets
in the binary. The source file remains until its owner deletes it.
