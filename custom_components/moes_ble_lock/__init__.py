"""MOES Tuya BLE Lock — fully local Bluetooth control."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    CONF_ACCESS_ID,
    CONF_ACCESS_SECRET,
    CONF_CHECK_CODE,
    CONF_DEVICE_ID,
    CONF_IDLE_TIMEOUT,
    CONF_LOCAL_KEY,
    CONF_MEMBER_ID,
    CONF_POLL_INTERVAL,
    CONF_UUID,
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_POLL_INTERVAL,
)
from .device import MoesLockDevice
from .lib.cloud import find_locks
from .lib.protocol import Credentials

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.LOCK, Platform.SENSOR, Platform.SWITCH]

type MoesConfigEntry = ConfigEntry[MoesLockDevice]


async def async_setup_entry(hass: HomeAssistant, entry: MoesConfigEntry) -> bool:
    creds = Credentials(
        local_key=entry.data[CONF_LOCAL_KEY],
        uuid=entry.data[CONF_UUID],
        device_id=entry.data[CONF_DEVICE_ID],
        check_code=entry.data[CONF_CHECK_CODE],
        member_id=entry.data.get(CONF_MEMBER_ID, 1),
    )
    device = MoesLockDevice(
        hass,
        entry,
        entry.data[CONF_ADDRESS],
        creds,
        idle_timeout=entry.options.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT),
    )
    entry.runtime_data = device
    entry.async_on_unload(device.async_start_advert_tracking())

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    poll = timedelta(minutes=entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))
    entry.async_on_unload(async_track_time_interval(hass, device.async_poll, poll))
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    # First state read in the background so a missing lock never blocks HA startup.
    entry.async_create_background_task(hass, device.async_poll(), "moes_ble_lock initial poll")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: MoesConfigEntry) -> bool:
    """1.1 -> 1.2: add the unlock member id (entries before 0.2.2 always sent member 1)."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        member_id = 1
        if entry.data.get(CONF_ACCESS_ID):
            try:
                _endpoint, locks = await find_locks(
                    async_get_clientsession(hass), entry.data[CONF_ACCESS_ID],
                    entry.data[CONF_ACCESS_SECRET])
                lock = next((lk for lk in locks if lk.device_id == entry.data[CONF_DEVICE_ID]), None)
                if lock and lock.member_id:
                    member_id = lock.member_id
            except Exception as err:  # noqa: BLE001 - never block setup on the cloud
                _LOGGER.warning("%s: could not fetch the unlock member id (%s); using 1. "
                                "If unlock does not open the lock, re-add it.", entry.title, err)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_MEMBER_ID: member_id}, minor_version=2)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MoesConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: MoesConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
