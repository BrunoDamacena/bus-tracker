#!/bin/sh
# Build the hashed password file from the environment at start-up, so no secret lives in the
# repository or the image. /tmp is writable; the config mount is read-only.
set -eu
: "${MQTT_API_PASSWORD:?set MQTT_API_PASSWORD}"
: "${MQTT_SIMULATOR_PASSWORD:?set MQTT_SIMULATOR_PASSWORD}"
mkdir -p /tmp/mosquitto
mosquitto_passwd -b -c /tmp/mosquitto/passwd api "$MQTT_API_PASSWORD"
mosquitto_passwd -b /tmp/mosquitto/passwd simulator "$MQTT_SIMULATOR_PASSWORD"
# Mosquitto wants its password and ACL files owned by its own user and not world-readable.
cp /mosquitto/config/acl /tmp/mosquitto/acl
chown -R mosquitto:mosquitto /tmp/mosquitto
chmod 700 /tmp/mosquitto
chmod 600 /tmp/mosquitto/passwd /tmp/mosquitto/acl
exec mosquitto -c /mosquitto/config/mosquitto.conf
