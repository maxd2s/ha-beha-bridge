# 0.1.1

- Send a harmless empty MQTT application message every 30 seconds with QoS 1
  to keep idle WRF01 sessions active and verify delivery acknowledgements.
- Mark unresponsive sessions offline when a heartbeat acknowledgement is missing
  for 15 seconds (checked by the 10-second maintenance loop).
- Keep heartbeat acknowledgements separate from real readings and control confirmation.
- Match captured cloud command topics with unique message IDs and destination metadata.
- Add timestamped command/readback and connection-close diagnostics without logging secrets.
- Clear pending diagnostics and heartbeat state when a heater reconnects.
- Respect the subscription's QoS; do not send QoS 1 probes to QoS 0-only subscribers.

# 0.1.0

- Add a standalone WRF01 legacy TLS MQTT gateway and local bootstrap endpoint.
- Publish heater-confirmed temperature, power and child-lock controls in HA.
- Preserve actual reading timestamps and use MQTT session liveness for Gen 1.
- Reject stale/retained commands and authenticate configured devices locally.
- Support persistent HA startup, generated TLS credentials and per-heater routing.
