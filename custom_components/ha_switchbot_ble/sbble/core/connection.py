"""BLE transport: one GATT connection per device, opened on demand.

Commands go to the TX characteristic, the reply comes as a notification on the
RX characteristic. The connection stays open ``DISCONNECT_DELAY`` seconds after
the last exchange so that a burst of commands reuses it, then closes so the
device (and the Bluetooth proxy slot) is free again.

Only one exchange runs at a time: callers hold ``lock`` around ``exchange``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
import contextlib
import logging
from uuid import UUID

from bleak.backends.device import BLEDevice
from bleak.exc import BleakDBusError
from bleak_retry_connector import (
    BLEAK_RETRY_EXCEPTIONS,
    BleakClientWithServiceCache,
    establish_connection,
)

from .errors import CharacteristicMissingError, OperationError

_LOGGER = logging.getLogger(__name__)

SERVICE_UUID = UUID("cba20d00-224d-11e6-9fb8-0002a5d5c51b")
TX_UUID = UUID("cba20002-224d-11e6-9fb8-0002a5d5c51b")  # we write
RX_UUID = UUID("cba20003-224d-11e6-9fb8-0002a5d5c51b")  # device notifies

DISCONNECT_DELAY = 8.5
REPLY_TIMEOUT = 5.0
DBUS_BACKOFF = 0.25

# errors after which the connection is dropped and the command retried
RETRY_ERRORS = (*BLEAK_RETRY_EXCEPTIONS, CharacteristicMissingError)

type NotificationHook = Callable[[bytes], bool]


class ReadCleanupError(OperationError):
    """The read session could not confirm that its connection was released."""


class Connection:
    """GATT connection to one device."""

    def __init__(self, ble_device: BLEDevice, hook: NotificationHook | None = None) -> None:
        self.ble_device = ble_device
        self.lock = asyncio.Lock()
        # bumped on every new connection: encrypted sessions belong to one
        self.generation = 0
        self._hook = hook
        self._client: BleakClientWithServiceCache | None = None
        self._tx = None
        self._reply: asyncio.Future[bytes] | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._closing = False
        self._read_session = False
        self._read_connect_started = False
        self._read_cleanup_pending = False

    @property
    def name(self) -> str:
        return f"{self.ble_device.name} ({self.ble_device.address})"

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def ensure_connected(self) -> None:
        """Connect if needed (caller holds ``lock``)."""
        if self._read_cleanup_pending:
            if self.connected:
                raise ReadCleanupError("Previous settings connection still requires cleanup")
            self._read_cleanup_pending = False
        if self.connected:
            return
        if self._read_session and self._read_connect_started:
            raise OperationError("Connection lost during settings read")
        self._read_connect_started = self._read_session
        _LOGGER.debug("%s: connecting", self.name)
        self._closing = False
        client = await establish_connection(
            BleakClientWithServiceCache,
            self.ble_device,
            self.name,
            self._on_disconnected,
            use_services_cache=True,
            ble_device_callback=lambda: self.ble_device,
            **({"max_attempts": 1} if self._read_session else {}),
        )
        if self._read_session:
            # Retain the handle even if characteristic discovery or notification
            # setup fails, so the exclusive read's finally block can close it.
            self._client = client
        tx = client.services.get_characteristic(TX_UUID)
        rx = client.services.get_characteristic(RX_UUID)
        if tx is None or rx is None:
            if self._read_session:
                # The exclusive read owns cleanup; do not clear the cache or
                # attempt another connection during this bounded workflow.
                raise CharacteristicMissingError(f"{self.name}: no SwitchBot characteristics")
            _LOGGER.debug("%s: characteristics missing, clearing the cache", self.name)
            await client.clear_cache()
            with contextlib.suppress(*BLEAK_RETRY_EXCEPTIONS):
                await client.disconnect()
            raise CharacteristicMissingError(f"{self.name}: no SwitchBot characteristics")
        self._client, self._tx = client, tx
        self.generation += 1
        await client.start_notify(rx, self._on_notification)
        _LOGGER.debug("%s: connected", self.name)

    async def exchange(self, frame: bytes, timeout: float = REPLY_TIMEOUT) -> bytes:
        """Write ``frame`` and wait for the reply (caller holds ``lock``)."""
        await self.ensure_connected()
        assert self._client is not None
        self._cancel_timer()
        self._reply = asyncio.get_running_loop().create_future()
        _LOGGER.debug("%s: -> %s", self.name, frame.hex())
        try:
            await self._client.write_gatt_char(self._tx, frame, False)
            async with asyncio.timeout(timeout):
                reply = await self._reply
        except BleakDBusError:
            if not self._read_session:
                await asyncio.sleep(DBUS_BACKOFF)
                await self._close()
            raise
        except BLEAK_RETRY_EXCEPTIONS:
            if not self._read_session:
                await self._close()
            raise
        finally:
            self._reply = None
            if self.connected:
                self._schedule_disconnect()
        _LOGGER.debug("%s: <- %s", self.name, reply.hex())
        return reply

    def keep_alive(self) -> None:
        """Push the idle disconnect back (unsolicited notifications)."""
        if self.connected:
            self._schedule_disconnect()

    async def disconnect(self) -> None:
        async with self.lock:
            await self._close()

    @contextlib.asynccontextmanager
    async def exclusive_read(self) -> AsyncIterator[bool]:
        """Own one idle connection for a manual read; never interrupt other work.

        The caller uses the existing encrypted exchange directly while holding
        the lock, not request(), which would acquire it again. Connection
        establishment retains the backend's transient-error handling; the caller
        bounds the overall read duration.
        """
        if self.lock.locked() or self.connected:
            yield False
            return
        # A waiter may already be queued even when Lock.locked() is false.
        # Do not wait behind it or extend the read's time budget.
        try:
            async with asyncio.timeout(0):
                await self.lock.acquire()
        except TimeoutError:
            yield False
            return
        try:
            self._read_session = True
            self._read_connect_started = False
            cancelled = False
            try:
                yield True
            except asyncio.CancelledError:
                cancelled = True
                raise
            finally:
                try:
                    async with asyncio.timeout(5):
                        await self._close()
                except (ReadCleanupError, TimeoutError) as err:
                    if not cancelled:
                        raise ReadCleanupError("Settings read disconnect failed") from err
                    _LOGGER.warning("%s: settings read disconnect failed during cancellation", self.name)
                finally:
                    self._read_session = False
                    self._read_connect_started = False
        finally:
            self.lock.release()

    # --- internals -----------------------------------------------------------------

    def _on_notification(self, _char: object, data: bytearray) -> None:
        payload = bytes(data)
        if self._reply is not None and not self._reply.done():
            if self._hook is None or not self._hook(payload):
                self._reply.set_result(payload)
            return
        if self._hook is None or not self._hook(payload):
            _LOGGER.debug("%s: unsolicited notification %s", self.name, payload.hex())

    def _on_disconnected(self, _client: BleakClientWithServiceCache) -> None:
        # A delayed callback from an old connection must not clear a newer one.
        if self._client is not _client:
            return
        if not self._closing:
            _LOGGER.debug("%s: disconnected by the device", self.name)
        self._client = None
        self._cancel_timer()
        if self._reply is not None and not self._reply.done():
            self._reply.set_exception(TimeoutError("disconnected while waiting for a reply"))

    def _schedule_disconnect(self) -> None:
        self._cancel_timer()
        self._timer = asyncio.get_running_loop().call_later(DISCONNECT_DELAY, self._on_idle)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _on_idle(self) -> None:
        self._timer = None
        if self.lock.locked():  # an exchange is running, it reschedules
            return
        asyncio.get_running_loop().create_task(self._disconnect_if_idle(self.generation))

    async def _disconnect_if_idle(self, generation: int) -> None:
        # A timer callback may have queued this task immediately before a new
        # exchange acquired the lock. Never close that newer session.
        if self.lock.locked():
            return
        async with self.lock:
            if self._timer is None and generation == self.generation:
                await self._close()

    async def _close(self) -> None:
        self._cancel_timer()
        if self._read_session or self._read_cleanup_pending:
            await self._close_read()
            return
        client, self._client, self._tx = self._client, None, None
        if client is None:
            return
        self._closing = True
        _LOGGER.debug("%s: disconnecting", self.name)
        try:
            await client.disconnect()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("%s: error while disconnecting: %s", self.name, err)

    async def _close_read(self) -> None:
        """Retain a possibly live client until cleanup can be confirmed.

        In particular a later ordinary request must not open a second
        connection or reuse an uncertain session after a failed disconnect.
        """
        client = self._client
        if client is None:
            self._read_cleanup_pending = False
            return
        self._read_cleanup_pending = True
        self._closing = True
        try:
            await client.disconnect()
        except (*BLEAK_RETRY_EXCEPTIONS, OSError) as err:
            raise ReadCleanupError("Settings read disconnect failed") from err
        if client.is_connected:
            raise ReadCleanupError("Settings connection still reports connected")
        self._client, self._tx = None, None
        self._read_cleanup_pending = False
