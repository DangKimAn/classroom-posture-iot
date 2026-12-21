"""Publish authenticated backend-approved commands to the Vision MQTT process."""

from __future__ import annotations

import json
import uuid

from backend.config import MqttSettings, mqtt_settings

VALID_ACTIONS = frozenset({"start", "stop"})
PUBLISH_TIMEOUT_SECONDS = 5


def publish_vision_control(action: str, settings: MqttSettings | None = None) -> str:
    """Publish one idempotent start/stop command and return its command ID."""
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        raise ValueError("action must be 'start' or 'stop'")
    try:
        import paho.mqtt.client as mqtt
    except ImportError as error:
        raise RuntimeError("paho-mqtt is required for Vision control") from error

    resolved = settings or mqtt_settings()
    command_id = str(uuid.uuid4())
    payload = json.dumps({"command_id": command_id, "action": action}, separators=(",", ":"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"vision_control_{uuid.uuid4().hex[:8]}")
    if resolved.username:
        client.username_pw_set(resolved.username, resolved.password)
    try:
        client.connect(resolved.host, resolved.port, keepalive=20)
        client.loop_start()
        info = client.publish(resolved.control_topic, payload, qos=1, retain=False)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError("Vision control command could not be queued")
        info.wait_for_publish(timeout=PUBLISH_TIMEOUT_SECONDS)
        if not info.is_published():
            raise TimeoutError("Vision control command publish timed out")
    except (OSError, RuntimeError, TimeoutError) as error:
        raise RuntimeError("Vision control broker is unavailable") from error
    finally:
        try:
            client.disconnect()
        finally:
            client.loop_stop()
    return command_id
