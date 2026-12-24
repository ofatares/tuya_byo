"""Tests for resilient config entry setup."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr

from custom_components.tuya_byo import async_reload_entry, async_setup_entry, device_is_disabled
from custom_components.tuya_byo.const import CONF_DEVICE_IPS, CONF_DEVICES, DATA_COORDINATORS, DOMAIN

FAN_ID = "bf7d46075d88e682f9skn0"
AC_SALON_ID = "bfd097bbfe7562f2229uaz"
AC_DORM_ID = "bfe614ee5dc5f0bd41jyba"


class _Hass:
    def __init__(self) -> None:
        self.data = {}
        self.config_entries = SimpleNamespace(
            async_forward_entry_setups=AsyncMock(return_value=None),
            async_unload_platforms=AsyncMock(return_value=True),
        )


class _Entry:
    def __init__(self, devices: dict, options: dict | None = None) -> None:
        self.entry_id = "entry-1"
        self.data = {CONF_DEVICES: devices}
        self.options = options or {}
        self.listeners = []

    def add_update_listener(self, listener):
        self.listeners.append(listener)
        return listener

    def async_on_unload(self, func):
        return func


def _devices() -> dict:
    return {
        FAN_ID: {"name": "Ventilador", "key": "fan-key"},
        AC_SALON_ID: {"name": "Salon", "key": "ac1-key", "ip": "192.168.1.40"},
        AC_DORM_ID: {"name": "Dormitorio", "key": "ac2-key", "ip": "192.168.1.41"},
    }


def _run(coro):
    return asyncio.run(coro)


def test_disabled_fan_is_detected_from_registry():
    hass = _Hass()
    entry = _Entry(_devices())
    registry = dr.async_get(hass)
    registry.devices[(DOMAIN, FAN_ID)] = SimpleNamespace(
        disabled=True,
        disabled_by="user",
        identifiers={(DOMAIN, FAN_ID)},
    )
    assert device_is_disabled(hass, entry, FAN_ID) is True
    assert device_is_disabled(hass, entry, AC_SALON_ID) is False


def test_setup_skips_disabled_device_and_loads_remaining():
    hass = _Hass()
    entry = _Entry(_devices())
    registry = dr.async_get(hass)
    registry.devices.clear()
    registry.devices[(DOMAIN, FAN_ID)] = SimpleNamespace(
        disabled=True,
        disabled_by="user",
        identifiers={(DOMAIN, FAN_ID)},
    )

    created: list[str] = []

    class FakeCoordinator:
        def __init__(self, _hass, config):
            self.device_id = config["id"]
            self.name = config.get("name", self.device_id)
            created.append(self.device_id)

        async def async_config_entry_first_refresh(self):
            return None

    with patch("custom_components.tuya_byo.TuyaBYODevice", FakeCoordinator):
        assert _run(async_setup_entry(hass, entry)) is True

    assert FAN_ID not in created
    assert created == [AC_SALON_ID, AC_DORM_ID]
    assert set(hass.data[DOMAIN][DATA_COORDINATORS]) == {AC_SALON_ID, AC_DORM_ID}
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()


def test_setup_continues_when_one_device_is_unreachable():
    hass = _Hass()
    entry = _Entry(_devices())
    registry = dr.async_get(hass)
    registry.devices.clear()

    class FakeCoordinator:
        def __init__(self, _hass, config):
            self.device_id = config["id"]
            self.name = config.get("name", self.device_id)

        async def async_config_entry_first_refresh(self):
            if self.device_id == FAN_ID:
                raise ConfigEntryNotReady(
                    f"Unable to find {self.name} ({self.device_id}) on the network"
                )

    with patch("custom_components.tuya_byo.TuyaBYODevice", FakeCoordinator):
        assert _run(async_setup_entry(hass, entry)) is True

    coordinators = hass.data[DOMAIN][DATA_COORDINATORS]
    assert set(coordinators) == {FAN_ID, AC_SALON_ID, AC_DORM_ID}
    hass.config_entries.async_forward_entry_setups.assert_awaited_once()


def test_setup_prefers_manual_option_ip_over_stored_device_ip():
    hass = _Hass()
    hass.config_entries.async_reload = AsyncMock(return_value=True)
    entry = _Entry(
        _devices(),
        options={CONF_DEVICE_IPS: {AC_SALON_ID: "192.168.1.80"}},
    )
    registry = dr.async_get(hass)
    registry.devices.clear()

    seen: dict[str, dict] = {}

    class FakeCoordinator:
        def __init__(self, _hass, config):
            self.device_id = config["id"]
            self.name = config.get("name", self.device_id)
            seen[self.device_id] = config

        async def async_config_entry_first_refresh(self):
            return None

    with patch("custom_components.tuya_byo.TuyaBYODevice", FakeCoordinator):
        assert _run(async_setup_entry(hass, entry)) is True

    assert seen[AC_SALON_ID]["ip"] == "192.168.1.80"
    assert seen[AC_SALON_ID]["manual_ip"] == "192.168.1.80"
    assert seen[AC_DORM_ID]["ip"] == "192.168.1.41"
    assert "manual_ip" not in seen[AC_DORM_ID]
    assert entry.listeners


def test_setup_ignores_public_manual_option_ip():
    hass = _Hass()
    entry = _Entry(
        _devices(),
        options={CONF_DEVICE_IPS: {AC_SALON_ID: "81.35.45.227"}},
    )
    registry = dr.async_get(hass)
    registry.devices.clear()

    seen: dict[str, dict] = {}

    class FakeCoordinator:
        def __init__(self, _hass, config):
            self.device_id = config["id"]
            self.name = config.get("name", self.device_id)
            seen[self.device_id] = config

        async def async_config_entry_first_refresh(self):
            return None

    with patch("custom_components.tuya_byo.TuyaBYODevice", FakeCoordinator):
        assert _run(async_setup_entry(hass, entry)) is True

    assert seen[AC_SALON_ID]["ip"] == "192.168.1.40"
    assert "manual_ip" not in seen[AC_SALON_ID]


def test_update_listener_reloads_config_entry():
    hass = _Hass()
    hass.config_entries.async_reload = AsyncMock(return_value=True)
    entry = _Entry(_devices())
    _run(async_reload_entry(hass, entry))
    hass.config_entries.async_reload.assert_awaited_once_with("entry-1")
