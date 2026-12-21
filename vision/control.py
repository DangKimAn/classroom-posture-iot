"""MQTT command validation and lifecycle control for the Vision pipeline."""

from __future__ import annotations

from collections import deque
import json
import logging
import os
import threading
from typing import Any, Callable
from uuid import UUID, uuid4

LOGGER = logging.getLogger(__name__)
DEFAULT_CONTROL_TOPIC = "classroom/posture/control"
MAX_CONTROL_PAYLOAD_BYTES = 1024
RECENT_COMMAND_LIMIT = 256
VALID_ACTIONS = frozenset({"start", "stop"})


def decode_control_message(raw: bytes) -> tuple[str, str]:
    """Validate one bounded MQTT control payload and return command ID/action."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_CONTROL_PAYLOAD_BYTES:
        raise ValueError("invalid control payload size")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("invalid control JSON") from error
    if not isinstance(payload, dict) or set(payload) != {"command_id", "action"}:
        raise ValueError("control payload fields are invalid")
    command_id, action = payload["command_id"], payload["action"]
    if not isinstance(command_id, str) or not isinstance(action, str) or action not in VALID_ACTIONS:
        raise ValueError("control command values are invalid")
    try:
        if str(UUID(command_id)) != command_id:
            raise ValueError("command_id must be a canonical UUID")
    except ValueError as error:
        raise ValueError("command_id must be a canonical UUID") from error
    return command_id, action


class VisionRunControl:
    """Thread-safe running state; serializes stop against outbound events/heartbeats."""

    def __init__(self) -> None:
        self._running = threading.Event()
        self._running.set()
        self._lock = threading.RLock()
        self._generation = 0

    def apply(self, action: str) -> None:
        if action not in VALID_ACTIONS:
            raise ValueError("action must be 'start' or 'stop'")
        with self._lock:
            if action == "start":
                if self._running.is_set():
                    return
                self._running.set()
            else:
                if not self._running.is_set():
                    return
                self._running.clear()
            self._generation += 1

    def is_running(self) -> bool:
        return self._running.is_set()

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def while_running(
        self, operation: Callable[[], Any], expected_generation: int | None = None,
    ) -> tuple[bool, Any | None]:
        """Run an MQTT operation atomically with respect to a stop command."""
        with self._lock:
            if not self._running.is_set() or (
                expected_generation is not None and expected_generation != self._generation
            ):
                return False, None
            return True, operation()


class VisionControlListener:
    """Subscribe to authenticated-broker commands and update a run-control object."""

    def __init__(
        self,
        control: VisionRunControl,
        *,
        host: str | None = None,
        port: int | None = None,
        topic: str | None = None,
    ) -> None:
        self.control = control
        self.host = host or os.getenv("MQTT_HOST", "localhost")
        self.port = port or int(os.getenv("MQTT_PORT", "1883"))
        self.topic = topic or os.getenv("MQTT_CONTROL_TOPIC", DEFAULT_CONTROL_TOPIC)
        self._client: Any | None = None
        self._recent_ids: deque[str] = deque(maxlen=RECENT_COMMAND_LIMIT)
        self._recent_id_set: set[str] = set()

    def start(self) -> None:
        """Start the reconnecting Paho network loop and subscribe to controls."""
        username = os.getenv("MQTT_USERNAME", "").strip()
        password = os.getenv("MQTT_PASSWORD", "")
        if not username or not password:
            raise RuntimeError("MQTT credentials are required for Vision control")
        try:
            import paho.mqtt.client as mqtt
        except ImportError as error:
            raise RuntimeError("paho-mqtt is required for Vision control") from error
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"vision-control-{uuid4().hex[:8]}")
        client.username_pw_set(username, password)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.connect_async(self.host, self.port, keepalive=60)
        client.loop_start()
        self._client = client
        LOGGER.info("Vision control listener starting on configured MQTT topic")

    def _on_connect(self, client: Any, _userdata: Any, _flags: Any, reason_code: Any, _properties: Any) -> None:
        if reason_code.is_failure:
            LOGGER.warning("Vision control MQTT connection rejected")
            return
        result, _mid = client.subscribe(self.topic, qos=1)
        if result != 0:
            LOGGER.warning("Vision control MQTT subscription failed (rc=%s)", result)

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        if message.topic != self.topic:
            return
        try:
            command_id, action = decode_control_message(message.payload)
        except ValueError as error:
            LOGGER.warning("Rejected invalid Vision control message: %s", error)
            return
        if command_id in self._recent_id_set:
            LOGGER.debug("Ignored duplicate Vision control command")
            return
        if len(self._recent_ids) == self._recent_ids.maxlen:
            expired_id = self._recent_ids.popleft()
            self._recent_id_set.discard(expired_id)
        self._recent_ids.append(command_id)
        self._recent_id_set.add(command_id)
        self.control.apply(action)
        LOGGER.info("Vision pipeline control action received: %s", action)

    def close(self) -> None:
        if self._client is not None:
            client = self._client
            self._client = None
            try:
                client.disconnect()
            finally:
                client.loop_stop()
