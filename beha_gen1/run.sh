#!/command/with-contenv bashio
set -e
export PYTHONUNBUFFERED=1
if ! bashio::services.available mqtt; then
    bashio::log.error "Configure the Mosquitto MQTT broker before starting this gateway."
    exit 1
fi
export MQTT_HOST="$(bashio::services mqtt host)"
export MQTT_PORT="$(bashio::services mqtt port)"
export MQTT_USER="$(bashio::services mqtt username)"
export MQTT_PASSWORD="$(bashio::services mqtt password)"
umask 077
if [ ! -s /data/tls-key.pem ] || [ ! -s /data/tls-cert.pem ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
        -keyout /data/tls-key.pem -out /data/tls-cert.pem \
        -subj '/CN=BEHA Local Gen1 Gateway' >/dev/null 2>&1
fi
exec python3 /gateway.py
