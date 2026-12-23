"""Tests for local host resolution."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from custom_components.tuya_byo.device import TuyaBYODevice


def _device(ip: str | None = None) -> TuyaBYODevice:
    hass = SimpleNamespace()
    config = {
        "id": "bfd097bbfe7562f2229uaz",
        "name": "Salon",
        "key": "local-key",
        "ip": ip,
        "version": "3.5",
    }
    return TuyaBYODevice(hass, config)


def test_configured_public_ip_is_discarded():
    device = _device("81.35.45.227")
    assert device.host is None
    assert device._cached_host is None


def test_configured_lan_ip_is_kept():
    device = _device("192.168.1.40")
    assert device.host == "192.168.1.40"
    assert device._resolve_host_sync() == "192.168.1.40"


def test_discovery_accepts_lan_ip():
    device = _device()
    with patch(
        "custom_components.tuya_byo.device.tinytuya.find_device",
        return_value={"ip": "192.168.1.41", "gwId": device.device_id},
    ):
        assert device._resolve_host_sync() == "192.168.1.41"
    assert device._cached_host == "192.168.1.41"


def test_discovery_rejects_public_wan_ip():
    device = _device()
    with patch(
        "custom_components.tuya_byo.device.tinytuya.find_device",
        return_value={"ip": "81.35.45.227", "gwId": device.device_id},
    ):
        assert device._resolve_host_sync() is None
    assert device._cached_host is None


def test_cached_public_ip_is_not_reused():
    device = _device("192.168.1.40")
    device._cached_host = "81.35.45.227"
    with patch(
        "custom_components.tuya_byo.device.tinytuya.find_device",
        return_value={"ip": "192.168.1.42"},
    ):
        assert device._resolve_host_sync() == "192.168.1.42"


def test_make_device_refuses_public_discovery_result():
    device = _device()
    with patch(
        "custom_components.tuya_byo.device.tinytuya.find_device",
        return_value={"ip": "81.35.45.227"},
    ):
        try:
            device._make_device_sync()
        except RuntimeError as ex:
            assert "Unable to find Salon" in str(ex)
        else:
            raise AssertionError("public WAN discovery result must not be used")
