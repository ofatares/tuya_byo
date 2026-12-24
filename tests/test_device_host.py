"""Tests for local host resolution."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from custom_components.tuya_byo.device import TuyaBYODevice


def _device(ip: str | None = None, manual_ip: str | None = None) -> TuyaBYODevice:
    hass = SimpleNamespace()
    config = {
        "id": "bfd097bbfe7562f2229uaz",
        "name": "Salon",
        "key": "local-key",
        "ip": ip,
        "version": "3.5",
    }
    if manual_ip is not None:
        config["manual_ip"] = manual_ip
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


def test_manual_ip_is_preferred_over_discovery():
    device = _device(ip="192.168.1.10", manual_ip="192.168.1.40")
    assert device.manual_ip == "192.168.1.40"
    assert device.host == "192.168.1.40"
    with patch(
        "custom_components.tuya_byo.device.tinytuya.find_device",
        return_value={"ip": "192.168.1.99"},
    ) as finder:
        assert device._resolve_host_sync() == "192.168.1.40"
        finder.assert_not_called()


def test_manual_public_ip_is_discarded():
    device = _device(manual_ip="81.35.45.227")
    assert device.manual_ip is None
    assert device.host is None


class _FakeTuyaDevice:
    def __init__(self, dev_id, host, key, fail_hosts=None, ok_hosts=None):
        self.dev_id = dev_id
        self.host = host
        self.key = key
        self.fail_hosts = set(fail_hosts or [])
        self.ok_hosts = set(ok_hosts or [])

    def set_version(self, _version):
        return None

    def set_socketPersistent(self, _persistent):
        return None

    def status(self):
        if self.host in self.fail_hosts:
            raise OSError(f"timed out connecting to {self.host}")
        if self.ok_hosts and self.host not in self.ok_hosts:
            raise OSError(f"unexpected host {self.host}")
        return {"dps": {"1": True}}


def test_manual_ip_failure_falls_back_to_discovery():
    device = _device(manual_ip="192.168.1.40")

    def _factory(dev_id, host, key):
        return _FakeTuyaDevice(
            dev_id,
            host,
            key,
            fail_hosts={"192.168.1.40"},
            ok_hosts={"192.168.1.77"},
        )

    with (
        patch("custom_components.tuya_byo.device.tinytuya.Device", side_effect=_factory),
        patch(
            "custom_components.tuya_byo.device.tinytuya.find_device",
            return_value={"ip": "192.168.1.77"},
        ) as finder,
    ):
        status = device._status_sync()

    assert status == {"dps": {"1": True}}
    finder.assert_called()
    assert device._cached_host == "192.168.1.77"


def test_manual_ip_fallback_still_rejects_public_discovery():
    device = _device(manual_ip="192.168.1.40")

    def _factory(dev_id, host, key):
        return _FakeTuyaDevice(dev_id, host, key, fail_hosts={"192.168.1.40"})

    with (
        patch("custom_components.tuya_byo.device.tinytuya.Device", side_effect=_factory),
        patch(
            "custom_components.tuya_byo.device.tinytuya.find_device",
            return_value={"ip": "81.35.45.227"},
        ),
    ):
        try:
            device._status_sync()
        except RuntimeError as ex:
            assert "Unable to find Salon" in str(ex)
        else:
            raise AssertionError("public WAN discovery result must not be used after fallback")
    assert device._cached_host is None
