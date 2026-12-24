"""Tests for per-device manual IP options flow."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from homeassistant.helpers import device_registry as dr

from custom_components.tuya_byo.config_flow import ConfigFlow, TuyaBYOOptionsFlow
from custom_components.tuya_byo.const import CONF_DEVICE_IPS, CONF_DEVICES, DOMAIN
from custom_components.tuya_byo.util import device_ip_field_key

FAN_ID = "bf7d46075d88e682f9skn0"
AC_SALON_ID = "bfd097bbfe7562f2229uaz"
AC_DORM_ID = "bfe614ee5dc5f0bd41jyba"


def _devices() -> dict:
    return {
        FAN_ID: {"name": "Ventilador", "key": "fan-key"},
        AC_SALON_ID: {"name": "Salon", "key": "ac1-key"},
        AC_DORM_ID: {"name": "Dormitorio", "key": "ac2-key"},
    }


def _run(coro):
    return asyncio.run(coro)


def _schema_keys(schema) -> list[str]:
    keys = []
    for marker in schema.schema:
        keys.append(str(getattr(marker, "schema", marker)))
    return keys


def _schema_defaults(schema) -> dict[str, str]:
    defaults = {}
    for marker in schema.schema:
        key = str(getattr(marker, "schema", marker))
        default = marker.default() if callable(getattr(marker, "default", None)) else ""
        defaults[key] = default
    return defaults


class _Entry:
    def __init__(self, options: dict | None = None) -> None:
        self.entry_id = "entry-1"
        self.data = {CONF_DEVICES: _devices()}
        self.options = options or {}


def _flow(entry: _Entry | None = None, hass=None) -> TuyaBYOOptionsFlow:
    flow = TuyaBYOOptionsFlow()
    flow.config_entry = entry or _Entry()
    flow.hass = hass if hass is not None else SimpleNamespace()
    return flow


def test_async_get_options_flow_returns_handler():
    entry = _Entry()
    handler = ConfigFlow.async_get_options_flow(entry)
    assert isinstance(handler, TuyaBYOOptionsFlow)


def test_options_form_lists_enabled_devices_with_name_and_id():
    result = _run(_flow().async_step_init())
    assert result["type"] == "form"
    keys = _schema_keys(result["data_schema"])
    assert device_ip_field_key("Ventilador", FAN_ID) in keys
    assert device_ip_field_key("Salon", AC_SALON_ID) in keys
    assert device_ip_field_key("Dormitorio", AC_DORM_ID) in keys


def test_options_form_prefills_configured_manual_ip():
    entry = _Entry({CONF_DEVICE_IPS: {AC_SALON_ID: "192.168.1.40"}})
    result = _run(_flow(entry).async_step_init())
    defaults = _schema_defaults(result["data_schema"])
    assert defaults[device_ip_field_key("Salon", AC_SALON_ID)] == "192.168.1.40"
    assert defaults[device_ip_field_key("Dormitorio", AC_DORM_ID)] == ""


def test_options_form_skips_disabled_devices():
    hass = SimpleNamespace()
    registry = dr.async_get(hass)
    registry.devices.clear()
    registry.devices[(DOMAIN, FAN_ID)] = SimpleNamespace(
        disabled=True,
        disabled_by="user",
        identifiers={(DOMAIN, FAN_ID)},
    )
    result = _run(_flow(hass=hass).async_step_init())
    keys = _schema_keys(result["data_schema"])
    assert device_ip_field_key("Ventilador", FAN_ID) not in keys
    assert device_ip_field_key("Salon", AC_SALON_ID) in keys


def test_options_flow_saves_valid_private_ips():
    result = _run(
        _flow().async_step_init(
            {
                device_ip_field_key("Salon", AC_SALON_ID): "192.168.1.40",
                device_ip_field_key("Dormitorio", AC_DORM_ID): "10.0.0.8",
                device_ip_field_key("Ventilador", FAN_ID): "",
            }
        )
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_DEVICE_IPS] == {
        AC_SALON_ID: "192.168.1.40",
        AC_DORM_ID: "10.0.0.8",
    }


def test_options_flow_clears_blank_ips():
    entry = _Entry(
        {
            CONF_DEVICE_IPS: {
                AC_SALON_ID: "192.168.1.40",
                AC_DORM_ID: "192.168.1.41",
            }
        }
    )
    result = _run(
        _flow(entry).async_step_init(
            {
                device_ip_field_key("Salon", AC_SALON_ID): "",
                device_ip_field_key("Dormitorio", AC_DORM_ID): "192.168.1.41",
                device_ip_field_key("Ventilador", FAN_ID): "  ",
            }
        )
    )
    assert result["type"] == "create_entry"
    assert result["data"][CONF_DEVICE_IPS] == {AC_DORM_ID: "192.168.1.41"}


def test_options_flow_rejects_public_ip():
    result = _run(
        _flow().async_step_init(
            {
                device_ip_field_key("Salon", AC_SALON_ID): "81.35.45.227",
                device_ip_field_key("Dormitorio", AC_DORM_ID): "192.168.1.41",
            }
        )
    )
    assert result["type"] == "form"
    assert result["errors"][device_ip_field_key("Salon", AC_SALON_ID)] == "invalid_ip"


def test_options_flow_rejects_invalid_ip():
    result = _run(
        _flow().async_step_init(
            {
                device_ip_field_key("Salon", AC_SALON_ID): "not-an-ip",
                device_ip_field_key("Dormitorio", AC_DORM_ID): "192.168.1.41:6668",
            }
        )
    )
    assert result["type"] == "form"
    assert result["errors"][device_ip_field_key("Salon", AC_SALON_ID)] == "invalid_ip"
    assert result["errors"][device_ip_field_key("Dormitorio", AC_DORM_ID)] == "invalid_ip"


def test_options_flow_preserves_disabled_device_override():
    hass = SimpleNamespace()
    registry = dr.async_get(hass)
    registry.devices.clear()
    registry.devices[(DOMAIN, FAN_ID)] = SimpleNamespace(
        disabled=True,
        disabled_by="user",
        identifiers={(DOMAIN, FAN_ID)},
    )
    entry = _Entry({CONF_DEVICE_IPS: {FAN_ID: "192.168.1.50"}})
    result = _run(
        _flow(entry, hass=hass).async_step_init(
            {
                device_ip_field_key("Salon", AC_SALON_ID): "192.168.1.40",
                device_ip_field_key("Dormitorio", AC_DORM_ID): "",
            }
        )
    )
    assert result["data"][CONF_DEVICE_IPS] == {
        FAN_ID: "192.168.1.50",
        AC_SALON_ID: "192.168.1.40",
    }
