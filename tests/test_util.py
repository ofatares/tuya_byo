"""Tests for LAN IP helpers."""
from __future__ import annotations

from custom_components.tuya_byo.util import (
    parse_device_ip_options,
    preferred_local_ip,
    private_ip,
    private_ipv4,
)


def test_private_ip_accepts_rfc1918_addresses():
    assert private_ip("192.168.1.50") == "192.168.1.50"
    assert private_ip("10.0.0.8") == "10.0.0.8"
    assert private_ip("172.16.4.20") == "172.16.4.20"


def test_private_ip_rejects_public_wan_addresses():
    assert private_ip("81.35.45.227") == ""
    assert private_ip("8.8.8.8") == ""
    assert private_ip("1.1.1.1") == ""


def test_private_ip_rejects_invalid_values():
    assert private_ip(None) == ""
    assert private_ip("") == ""
    assert private_ip("not-an-ip") == ""
    assert private_ip("192.168.1.50:6668") == ""


def test_preferred_local_ip_skips_public_candidates():
    assert preferred_local_ip("81.35.45.227", "192.168.1.40") == "192.168.1.40"
    assert preferred_local_ip("192.168.1.40", "81.35.45.227") == "192.168.1.40"
    assert preferred_local_ip("81.35.45.227", "8.8.8.8") == ""
    assert preferred_local_ip(None, "", "10.1.2.3") == "10.1.2.3"


def test_private_ipv4_rejects_ipv6_and_public_addresses():
    assert private_ipv4("192.168.1.50") == "192.168.1.50"
    assert private_ipv4("fd00::1") == ""
    assert private_ipv4("81.35.45.227") == ""
    assert private_ipv4("not-an-ip") == ""


def test_parse_device_ip_options_saves_and_clears():
    devices = {"ac1": {"name": "Salon"}, "ac2": {"name": "Dormitorio"}}
    saved, errors = parse_device_ip_options(
        {"ac1": "192.168.1.40", "ac2": ""},
        devices,
        existing_ips={"ac1": "10.0.0.8", "ac2": "10.0.0.9"},
    )
    assert errors == {}
    assert saved == {"ac1": "192.168.1.40"}


def test_parse_device_ip_options_rejects_public_and_invalid():
    devices = {"ac1": {"name": "Salon"}}
    saved, errors = parse_device_ip_options({"ac1": "8.8.8.8"}, devices)
    assert saved == {}
    assert errors == {"ac1": "invalid_ip"}
    saved, errors = parse_device_ip_options({"ac1": "nope"}, devices)
    assert errors == {"ac1": "invalid_ip"}
