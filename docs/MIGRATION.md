# Migrate BEHA heaters to local Home Assistant control

Migrate one heater at a time. Keep the other cloud heaters online until their
individual local controls have passed verification. Neither path below replaces
firmware or requires a different Wi-Fi name. Keep the Wi-Fi password and a way to
restore official enrollment ready before any reset.

## Choose the correct path

| | Gen 1 | Gen 2 |
|---|---|---|
| Identified hardware/firmware | WRF01 5.2, controller 1.3RC8 verified | `smartheater-mk2` 2.2 and 2.3 verified |
| Setup transport | 2.4 GHz Wi-Fi enrollment | Bluetooth/Link-Up |
| Local connection | Router redirects legacy TLS MQTT and HTTPS bootstrap to HA | Persistent broker URI override in the existing firmware |
| HA add-on | **BEHA Gen 1 LAN Gateway** | **BEHA LAN Bridge** |
| Credentials | Per-device enrollment token and captured MQTT password initially; gateway then issues local credentials | Local Mosquitto heater login |
| Router requirement | Per-heater destination NAT, hairpin NAT when needed, local time and WAN filtering | LAN access to the broker; per-heater WAN filtering after verification |
| Day-to-day controls | Target, on/off, child lock, wheel feedback | Target, on/off, child lock, wheel feedback; also decoded control modes |

Use the full 12-hex-character Wi-Fi MAC/device ID. A Bluetooth name suffix alone
is insufficient. Inspect the firmware before selecting a path. Other Gen 1 or
Gen 2 firmware versions have not been established as compatible.

## Shared HA preparation

1. Install Mosquitto and configure the HA MQTT integration.
2. Add `https://github.com/maxd2s/ha-beha-bridge` to **Settings → Apps → App store
   → Repositories** (called Add-ons on older HA versions).
3. Install the add-on for the heater's generation. The two can run together.
4. Give the heater a reserved DHCP address and a clear room name. Keep all
   credentials outside this repository and outside screenshots/logs/issues.
5. Enable **Start on boot** and **Watchdog** on each installed bridge/gateway.

## Gen 2: direct MQTT over the existing Wi-Fi

### Configure HA and a private profile

In **BEHA LAN Bridge**, configure only Gen 2 devices:

```yaml
auto_discover: false
stale_after: 90
heaters:
  - device_id: "001122334455"
    name: Study
```

Create a persistent Mosquitto heater login. The helper's broker URI may contain
that login; do not use the temporary Supervisor credentials. Use the broker's
reachable LAN address and percent-encode reserved characters in credentials.
For plain MQTT, for example:
`mqtt://heater-user:YOUR_URI_ENCODED_PASSWORD@192.168.1.10:1883`.
The complete URI must be at most 198 UTF-8 bytes.

Build the [iPhone helper](../ios/README.md#build-and-install) and import a private
copy of [the profile example](../ios/setup-profile.example.json). Select your own
Apple signing team; no paid account is required for this Bluetooth flow.
Alternatively, use [the Python BLE procedure](../tools/PROVISIONING.md).

### Provision one heater

1. Join home Wi-Fi on the iPhone and select the intended heater in the helper.
2. Close the official BEHA app and other BLE clients.
3. Put only that Gen 2 heater into Link-Up: turn down through 5° → 0 → flashing
   `rES`, continue until `rES` scrolls, then wait for `Gn.2`, 22° and Bluetooth.
   This clears Wi-Fi settings; the profile must be ready first.
4. Tap **Find nearby heaters**, select the matching advertisement and allow
   Bluetooth/Local Network access. Accept the pairing prompt if one appears.
5. Review the full identity, supported firmware, Wi-Fi and broker. Tap
   **Migrate verified heater**. Keep the helper visible near the heater.
6. Wait for **Local MQTT verified**, then verify the new climate entity in HA.
   The app's MQTT success alone does not prove HA configuration is correct.
7. Run the verification checklist below. Block only this heater's WAN access,
   then repeat the checks and perform a normal power cycle with the block active.

If a previously reset heater connects but encrypted BLE reads fail, forget only
its stale BEHA pairing in iPhone Bluetooth settings, close the official app and
retry. Do not repeatedly reset all heaters. A missing acknowledgement can follow
a successful write: check broker/HA state before repeating enrollment.

No DNS or cloud-domain redirection is needed for Gen 2. Generic routers work;
MikroTik and Plume are not prerequisites for the broker override.

## Gen 1: redirect the existing encrypted connection

### 1. Keep or complete normal Wi-Fi enrollment

If the heater already joins Wi-Fi, leave its enrollment intact. Otherwise use
the official BEHA app to enroll it on a compatible 2.4 GHz network first. The
phone and heater must be able to communicate during enrollment. If the router
needs a temporary 2.4 GHz SSID, it must provide working DHCP, DNS and internet for
this initial official enrollment.

The iPhone helper's **Gen 1 Wi-Fi test** is experimental and stops before the
final `/init` token exchange. It has demonstrated Wi-Fi delivery, but is not an
end-to-end Gen 1 migration wizard. Do not treat its Wi-Fi acknowledgement as
finished enrollment. See [the Gen 1 helper details](../ios/README.md#gen-1-wi-fi-experiment-022).

### 2. Capture the initial device credentials privately

The gateway needs `enrollment_token` and `cached_mqtt_password`, not your BEHA
account password. If you already have an authorized capture of this heater's
bootstrap exchange, its `DeviceDrive-Header.token` and response
`auth_token_receive` supply these two fields. Never publish the raw exchange.

For a new capture, use the bounded [capture helper](../tools/capture_gen1_bootstrap.py).
It forwards the selected heater's `/api/agent` request to BEHA over verified HTTPS,
returns the cloud response, and saves only the gateway configuration fields:

```sh
mkdir -p "$HOME/.config/beha-capture"
chmod 700 "$HOME/.config/beha-capture"
umask 077
openssl req -x509 -newkey rsa:2048 -nodes -days 2 \
  -keyout "$HOME/.config/beha-capture/key.pem" \
  -out "$HOME/.config/beha-capture/cert.pem" \
  -subj '/CN=BEHA enrollment capture'
python3 tools/capture_gen1_bootstrap.py \
  --device-id 001122334455 --name Study --bind 192.168.1.20 \
  --cert "$HOME/.config/beha-capture/cert.pem" \
  --key "$HOME/.config/beha-capture/key.pem" \
  --output "$HOME/.config/beha-capture/study-options.private.json" \
  --seconds 300
```

Replace the example MAC and computer IP. While the listener runs, temporarily
redirect **only that heater's external TCP 443** to the computer on TCP **19443**,
with hairpin source NAT if both share a subnet. Leave MQTT and WAN access working
for this initial capture. A normal off/on cycle may trigger bootstrap; cached
MQTT sessions can skip it. A capture timeout is not proof of failed Wi-Fi and is
not a reason to flash/reset the heater. If necessary, prepare capture before an
intentional official re-enrollment of this one heater.

The tool never changes the router, enrolls a heater or logs raw traffic.
**Remove the temporary capture redirect when the tool exits**, including on
failure or timeout. Its output file is mode 0600 and existing files are not
overwritten. This new helper is fixture-tested; the underlying bootstrap capture
and redirection method has been verified on the real WRF01 heater.

### 3. Install the gateway and permanent routing

Paste the private output's `heaters` list into **BEHA Gen 1 LAN Gateway**:

```yaml
heaters:
  - device_id: "001122334455"
    name: Study
    enrollment_token: "YOUR_PRIVATE_DEVICE_TOKEN"
    cached_mqtt_password: "YOUR_PRIVATE_CAPTURED_SAS_PASSWORD"
```

Start the gateway. Its HA MQTT credentials come from Supervisor. It generates
persistent TLS and local device credentials in `/data`; back up this add-on's
data. It does not need a BEHA user login.

Configure these router rules for this heater only:

| Traffic | Destination/action |
|---|---|
| External TCP 8883 | HA TCP 18883 |
| External TCP 443 | HA TCP 18443 |
| Redirected flows where heater and HA share a subnet | Hairpin source NAT to the router's LAN IP |
| UDP 123 time requests | A synchronized local NTP server |
| DHCP and DNS | Keep available locally |
| Other forwarding toward WAN | Block after local checks pass; place before fasttrack/established accepts |

Keep the 443 and 8883 redirects after migration: they handle future local
bootstrap and MQTT reconnects. Never redirect every client's cloud traffic.
The local gateway accepts the initial imported MQTT credential and issues its
own persistent credential at bootstrap. On the tested heater, a normal power
cycle reached local bootstrap, and a subsequent gateway restart proved use of
the generated local credential.

The original hostname remains in firmware; DNS still needs to resolve it. This
is network redirection, not a verified provisioning-time `master_url` rewrite.
Plain MQTT 1883 cannot accept this heater's TLS connection directly.
See [MikroTik examples and non-MikroTik requirements](ROUTING.md).

### 4. Verify before leaving WAN blocked

Reconnect the heater normally after routing changes. Existing tracked TCP flows
may keep their old destination until the session ends; remove only this heater's
old external connection-tracking entries if needed. Keep the gateway available.

Use the checklist below, then leave the per-heater block enabled. Repeat after a
full normal heater power cycle. On WRF01 5.2, a disconnected MQTT session may take
some time to reconnect; the gateway shows unavailable while disconnected rather
than pretending a cached reading is fresh.

## Same Heaters dashboard for both generations

Install the card resource following [LAN dashboard setup](../beha_lan/DOCS.md#dashboard).
The entity convention is `climate.beha_lan_<device_id>` and
`switch.beha_lan_<device_id>_child_lock` for either generation. Put both generations
in a separate dashboard-input JSON file for `tools/heaters_dashboard.py`:

```json
{"heaters":[
  {"device_id":"001122334455","name":"Study"},
  {"device_id":"aabbccddeeff","name":"Bedroom"},
  {"device_id":"112233445566","name":"Kitchen"}
]}
```

```sh
python3 tools/heaters_dashboard.py --options /private/path/dashboard-heaters.json \
  --output /private/path/heaters-dashboard.json
```

Use the generated configuration in an HA storage dashboard. Both generations get
equal dial sizes, native temperature/off/heat controls and the top-left child-lock
switch. **Do not add Gen 1 IDs to the Gen 2 bridge's configuration** just to obtain
a dashboard card; each add-on must own its own devices and discovery records.

## Verification checklist and recovery

For every migrated heater, record these separately:

- Fresh measured temperature and target in HA; a retained value is not a new report.
- Target change followed by a fresh confirming report, then restoration.
- Off/on and child-lock on/off, each with a fresh confirming report.
- Physical dial change while unlocked, arriving in HA without an HA target command.
- Bridge/gateway stop makes the device unavailable; restart reconnects and controls work.
- All the above with that heater's WAN block enabled, plus a normal heater power cycle.

Gen 2 normally reports every ~30 seconds and expires availability after 90 seconds.
Gen 1 gateway 0.1.5 requests a read-only report every 30 seconds and also expires
availability after 90 seconds without valid telemetry. Three unanswered polls
on a stale connection cause the gateway to close that heater's session. Each
reconnect requires a fresh reading before commands are accepted. Optional
[connection alerts](ALERTS.md) cover both generations. If an enrolled
WRF01 stops responding around DHCP renewal while Wi-Fi remains associated, check the documented
[per-heater DHCP workaround](ROUTING.md#gen-1-dhcp-renewal-workaround).
Do not copy Gen 2 mode codes or timing assumptions
to Gen 1. Gen 1 has no published mode selector or alarm sensor in this gateway.

Back up the router configuration and bridge/gateway data before migration. If a
pre-migration routing test fails, restore only the rules you added. After Gen 1
adopts local credentials, merely removing NAT may not restore cloud operation;
use official enrollment to restore cloud settings if rollback is needed. Retain
the gateway data until recovery is confirmed. For Gen 2, the community helper has
no automatic cloud-restore operation; use official enrollment if required.

The tested versions and evidence are in [Gen 1 documentation](../beha_gen1/DOCS.md),
[Gen 2 protocol notes](../beha_lan/PROTOCOL.md), and [iPhone notes](../ios/README.md).
Neither migration requires modified firmware.

## Finish a local-only installation

Once every heater passes the checks above, [remove the cloud app and its old
MQTT entities](CLOUD_REMOVAL.md). Keep Mosquitto, the required local apps, their
persistent credentials, the dashboard and per-heater routing/isolation rules.
The cloud option remains available in this repository for separate installations;
it is not needed for local operation.
