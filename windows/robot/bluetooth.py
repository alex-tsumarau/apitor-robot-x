"""BLE connection management for the Apitor Robot X.

Wraps :mod:`apitor_ble` behind a small, framework-agnostic interface so the
rest of the app (safety watchdog, behaviors, UI) never touches Bluetooth or
the wire protocol directly. :class:`SimulatedRobotLink` implements the exact
same interface without any BLE hardware, so the whole app can run end-to-end
for development, demos, and automated tests.

Note on disconnects: the upstream protocol does not document whether the
robot stops its motors automatically when the BLE link drops. We don't assume
either way -- :mod:`safety.watchdog` treats every disconnect as an emergency
and blocks new motion until the user reconnects *and* explicitly resumes.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from core.types import ConnectionState

log = logging.getLogger(__name__)

StateCallback = Callable[[ConnectionState, "str | None"], None]
RawSensorCallback = Callable[[bytes, bool], None]
IOCallback = Callable[[str], None]


class RobotLinkBase:
    """Common callback plumbing shared by the real and simulated links."""

    def __init__(self) -> None:
        self._state: ConnectionState = ConnectionState.DISCONNECTED
        self._state_cbs: list[StateCallback] = []
        self._raw_sensor_cbs: list[RawSensorCallback] = []
        self._io_cbs: list[IOCallback] = []
        self.last_error: str | None = None
        self.device_name: str | None = None
        self.device_address: str | None = None

    @property
    def state(self) -> ConnectionState:
        return self._state

    @property
    def is_connected(self) -> bool:
        return self._state is ConnectionState.CONNECTED

    def on_state_change(self, callback: StateCallback) -> None:
        self._state_cbs.append(callback)

    def on_raw_sensor(self, callback: RawSensorCallback) -> None:
        self._raw_sensor_cbs.append(callback)

    def on_io_event(self, callback: IOCallback) -> None:
        self._io_cbs.append(callback)

    def _set_state(self, state: ConnectionState, detail: str | None = None) -> None:
        self._state = state
        if state is ConnectionState.ERROR and detail:
            self.last_error = detail
        for callback in list(self._state_cbs):
            callback(state, detail)

    def _emit_raw_sensor(self, raw: bytes, low_power: bool) -> None:
        for callback in list(self._raw_sensor_cbs):
            callback(raw, low_power)

    def _emit_io_event(self, message: str) -> None:
        for callback in list(self._io_cbs):
            callback(message)

    # -- overridden by subclasses -------------------------------------- #
    async def connect(self, address: str | None = None, timeout: float = 10.0) -> None:
        raise NotImplementedError

    async def disconnect(self) -> None:
        raise NotImplementedError

    async def run_motor(self, motor: object, direction: object, speed: int) -> None:
        raise NotImplementedError

    async def stop_all_motors(self) -> None:
        raise NotImplementedError

    async def all_leds(self, color: object) -> None:
        raise NotImplementedError


class RobotLink(RobotLinkBase):
    """Real BLE link to an Apitor robot, backed by :mod:`apitor_ble`."""

    def __init__(self, product: str = "x", name_filter: str | None = None) -> None:
        super().__init__()
        self.product = product
        self.name_filter = name_filter or product
        self._robot = None  # apitor_ble.ApitorRobot, once connected

    async def connect(self, address: str | None = None, timeout: float = 10.0) -> None:
        # Imported lazily so this module stays importable even if bleak /
        # apitor_ble aren't installed in a given environment (e.g. CI).
        from apitor_ble import ApitorError, ApitorRobot

        if self.is_connected:
            return
        self._set_state(ConnectionState.SCANNING)
        try:
            if address:
                robot = ApitorRobot(address=address, product=self.product)
            else:
                robot = await ApitorRobot.discover(product=self.name_filter, timeout=timeout)
            self._set_state(ConnectionState.CONNECTING)
            robot.on_sensor(self._handle_sensor_frame)
            await robot.connect()
        except ApitorError as exc:
            log.error("Failed to connect to Apitor robot: %s", exc)
            self._set_state(ConnectionState.ERROR, str(exc))
            raise
        self._robot = robot
        self.device_address = getattr(robot, "address", None)
        device = getattr(robot, "_device", None)
        self.device_name = getattr(device, "name", None) if device is not None else None
        self._emit_io_event(
            "Connected to "
            f"{self.device_name or 'unknown-device'}"
            f"{f' ({self.device_address})' if self.device_address else ''}"
        )
        self._set_state(ConnectionState.CONNECTED)

    async def disconnect(self) -> None:
        if self._robot is not None:
            try:
                await self._robot.stop_all_motors()
            except Exception:  # noqa: BLE001 - best-effort stop before hangup
                log.warning("stop_all_motors failed during disconnect", exc_info=True)
            try:
                await self._robot.disconnect()
            finally:
                self._robot = None
        self._emit_io_event("Disconnected.")
        self._set_state(ConnectionState.DISCONNECTED)

    async def run_motor(self, motor: object, direction: object, speed: int) -> None:
        if self._robot is None:
            raise RuntimeError("Not connected.")
        self._emit_io_event(f"TX motor motor={int(motor)} dir={int(direction)} speed={int(speed)}")
        await self._robot.run_motor(motor, direction, speed)

    async def stop_all_motors(self) -> None:
        if self._robot is None:
            return
        self._emit_io_event("TX stop_all_motors")
        await self._robot.stop_all_motors()

    async def all_leds(self, color: object) -> None:
        if self._robot is None:
            raise RuntimeError("Not connected.")
        self._emit_io_event(f"TX all_leds color={int(color)}")
        await self._robot.all_leds(color)

    def _handle_sensor_frame(self, frame: object) -> None:
        # `frame` is an apitor_ble.SensorFrame; we only rely on the parts the
        # upstream library documents (raw bytes + low_power), see sensors.py.
        self._emit_io_event(
            "RX sensor "
            f"raw={frame.raw.hex()} low_power={getattr(frame, 'low_power', None)}"  # type: ignore[attr-defined]
        )
        self._emit_raw_sensor(frame.raw, frame.low_power)  # type: ignore[attr-defined]


class SimulatedRobotLink(RobotLinkBase):
    """Drives the exact same interface as :class:`RobotLink` without BLE.

    Useful for development, automated tests, and demoing the full app with no
    physical robot connected. Logs every motor/LED write as a
    ``(motor, direction, speed)`` tuple (LED writes use ``motor=-1``) and emits
    synthetic sensor frames on a timer so behaviors and the UI have live data
    to react to.
    """

    def __init__(self, product: str = "x") -> None:
        super().__init__()
        self.product = product
        self.motor_log: list[tuple[int, int, int]] = []
        self._sim_task: asyncio.Task | None = None

    async def connect(self, address: str | None = None, timeout: float = 10.0) -> None:
        if self.is_connected:
            return
        self._set_state(ConnectionState.SCANNING)
        await asyncio.sleep(0.2)
        self._set_state(ConnectionState.CONNECTING)
        await asyncio.sleep(0.2)
        self.device_name = f"Simulated Apitor {self.product.upper()}"
        self.device_address = "SIMULATED"
        self._emit_io_event(f"Connected to {self.device_name} ({self.device_address})")
        self._set_state(ConnectionState.CONNECTED)
        self._sim_task = asyncio.ensure_future(self._simulate_sensors())

    async def disconnect(self) -> None:
        if self._sim_task is not None:
            self._sim_task.cancel()
            self._sim_task = None
        self._emit_io_event("Disconnected.")
        self._set_state(ConnectionState.DISCONNECTED)

    async def run_motor(self, motor: object, direction: object, speed: int) -> None:
        self._emit_io_event(f"TX motor motor={int(motor)} dir={int(direction)} speed={int(speed)}")
        self.motor_log.append((int(motor), int(direction), int(speed)))  # type: ignore[call-overload]

    async def stop_all_motors(self) -> None:
        self._emit_io_event("TX stop_all_motors")
        self.motor_log.append((0, 0, 0))

    async def all_leds(self, color: object) -> None:
        self._emit_io_event(f"TX all_leds color={int(color)}")
        self.motor_log.append((-1, int(color), 0))  # type: ignore[call-overload]

    async def _simulate_sensors(self) -> None:
        import random

        try:
            while True:
                await asyncio.sleep(1.0)
                s1 = random.randint(0, 2)  # mostly "clear" so demos drive forward
                s2 = random.randint(0, 2)
                color = random.randint(0, 3)
                raw = bytes([0x55, 0xAA, 0x05, 0x80, 0, 0, 0, 0, s1, s2, color])
                self._emit_io_event(f"RX sensor raw={raw.hex()} low_power=False")
                self._emit_raw_sensor(raw, low_power=False)
        except asyncio.CancelledError:
            pass
