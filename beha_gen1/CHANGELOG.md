# 0.1.0

- Add a standalone WRF01 legacy TLS MQTT gateway and local bootstrap endpoint.
- Publish heater-confirmed temperature, power and child-lock controls in HA.
- Preserve actual reading timestamps and use MQTT session liveness for Gen 1.
- Reject stale/retained commands and authenticate configured devices locally.
- Support persistent HA startup, generated TLS credentials and per-heater routing.
