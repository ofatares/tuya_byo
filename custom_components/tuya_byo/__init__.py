"""Tuya BYO integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from .const import CONF_DEVICE_IPS, CONF_DEVICES, CONF_MANUAL_IP, DATA_COORDINATORS, DOMAIN, PLATFORMS
from .device import TuyaBYODevice
from .util import private_ipv4

_LOGGER = logging.getLogger(__name__)


def device_registry_entry(hass: HomeAssistant, entry: ConfigEntry, dev_id: str):
    """Return the device registry entry for this Tuya device, if it exists."""
    registry = dr.async_get(hass)
    identifier = (DOMAIN, dev_id)
    getter = getattr(registry, "async_get_device_by_identifier", None)
    if callable(getter):
        device = getter(identifier, entry.entry_id)
        if device is not None:
            return device
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if identifier in getattr(device, "identifiers", ()):
            return device
    return None


def device_is_disabled(hass: HomeAssistant, entry: ConfigEntry, dev_id: str) -> bool:
    """Return True when this device is disabled in Home Assistant's registry."""
    device = device_registry_entry(hass, entry, dev_id)
    return bool(device is not None and device.disabled)


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry after options or data change."""
    await hass.config_entries.async_reload(entry.entry_id)


def manual_device_ips(entry: ConfigEntry) -> dict[str, str]:
    """Return validated per-device manual LAN IPs from config entry options."""
    options = getattr(entry, "options", None) or {}
    raw = options.get(CONF_DEVICE_IPS) or {}
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for dev_id, value in raw.items():
        ip = private_ipv4(value)
        if ip:
            result[str(dev_id)] = ip
    return result


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Tuya BYO from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN].setdefault(DATA_COORDINATORS, {})

    add_update_listener = getattr(entry, "add_update_listener", None)
    async_on_unload = getattr(entry, "async_on_unload", None)
    if callable(add_update_listener):
        listener = add_update_listener(async_reload_entry)
        if callable(async_on_unload):
            async_on_unload(listener)

    devices: dict[str, dict[str, Any]] = entry.data.get(CONF_DEVICES, {})
    manual_ips = manual_device_ips(entry)
    for dev_id, dev_cfg in devices.items():
        name = (dev_cfg or {}).get("name") or dev_id
        if device_is_disabled(hass, entry, dev_id):
            _LOGGER.info(
                "Skipping %s (%s): device is disabled in Home Assistant",
                name,
                dev_id,
            )
            continue

        config = {"id": dev_id, **(dev_cfg or {})}
        manual_ip = manual_ips.get(dev_id)
        if manual_ip:
            config[CONF_MANUAL_IP] = manual_ip
            config["ip"] = manual_ip
        coordinator = TuyaBYODevice(hass, config)
        # Keep the coordinator even if the first refresh fails so platforms can
        # still create entities. Those entities stay unavailable until the
        # device answers, instead of failing the whole config entry.
        hass.data[DOMAIN][DATA_COORDINATORS][dev_id] = coordinator
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady as ex:
            _LOGGER.warning(
                "Unable to reach %s (%s) during setup: %s. "
                "Continuing with the remaining devices; this device will stay "
                "unavailable until it responds on the local network.",
                coordinator.name,
                dev_id,
                ex,
            )
        except Exception as ex:  # noqa: BLE001
            _LOGGER.warning(
                "Unable to set up %s (%s): %s. "
                "Continuing with the remaining devices; this device will stay "
                "unavailable until it responds on the local network.",
                coordinator.name,
                dev_id,
                ex,
            )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload Tuya BYO."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        for dev_id in entry.data.get(CONF_DEVICES, {}):
            hass.data.get(DOMAIN, {}).get(DATA_COORDINATORS, {}).pop(dev_id, None)
    return unloaded
