"""Tests that config flow never persists a public WAN IP."""
from __future__ import annotations

from custom_components.tuya_byo.util import preferred_local_ip


def test_cloud_wan_ip_falls_back_to_cached_lan_ip():
    cloud_ip = "81.35.45.227"
    cached_ip = "192.168.1.40"
    assert preferred_local_ip(cloud_ip, cached_ip) == "192.168.1.40"


def test_cached_wan_ip_is_not_kept_when_cloud_ip_is_also_public():
    assert preferred_local_ip("81.35.45.227", "81.35.45.227") == ""
