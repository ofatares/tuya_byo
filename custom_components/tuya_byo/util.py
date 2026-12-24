"""Utility helpers for Tuya BYO."""
from __future__ import annotations

import ipaddress
import json
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant

from .const import DEVICES_FILE, STORAGE_DIR

_LOGGER = logging.getLogger(__name__)


def private_ip(value: Any) -> str:
    """Return a private/LAN IP string, or empty if missing, public, or invalid.

    Local Tuya control must never target a public WAN address. Cloud device
    lists and UDP discovery occasionally report the home's public IP, which
    cannot be used for local sockets and must not be cached or persisted.
    """
    if value in (None, ""):
        return ""
    try:
        ip = ipaddress.ip_address(str(value).strip())
    except Exception:  # noqa: BLE001
        return ""
    return str(ip) if ip.is_private else ""


def private_ipv4(value: Any) -> str:
    """Return a private/LAN IPv4 string, or empty if missing, public, IPv6, or invalid.

    Manual device IPs entered in the options flow must be IPv4 LAN addresses.
    The same `is_private` check used since 0.32.1 rejects public WAN IPs.
    """
    ip = private_ip(value)
    if not ip:
        return ""
    try:
        parsed = ipaddress.ip_address(ip)
    except Exception:  # noqa: BLE001
        return ""
    return ip if parsed.version == 4 else ""


def preferred_local_ip(*values: Any) -> str:
    """Return the first private/LAN IP among the given candidates."""
    for value in values:
        ip = private_ip(value)
        if ip:
            return ip
    return ""


def device_ip_field_key(name: str, dev_id: str) -> str:
    """Return the options-flow field key labeled with the device name and ID."""
    label_name = (name or "").strip() or dev_id
    return f"{label_name} ({dev_id})"


def device_id_from_ip_field(field: str, devices: dict[str, Any]) -> str | None:
    """Resolve an options-flow field key back to a device ID."""
    if field in devices:
        return field
    if field.endswith(")") and "(" in field:
        maybe_id = field.rsplit("(", 1)[-1][:-1]
        if maybe_id in devices:
            return maybe_id
    return None


def parse_device_ip_options(
    user_input: dict[str, Any] | None,
    devices: dict[str, Any],
    existing_ips: dict[str, Any] | None = None,
    shown_ids: set[str] | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Validate options-flow IP fields.

    Returns ``(device_ips, errors)``. Blank fields clear that device's override.
    Overrides for devices that were not shown (for example disabled devices)
    are preserved from ``existing_ips``.
    """
    existing = {
        str(dev_id): ip
        for dev_id, raw in (existing_ips or {}).items()
        if (ip := private_ipv4(raw))
    }
    shown = set(shown_ids) if shown_ids is not None else set(devices)
    result = {dev_id: ip for dev_id, ip in existing.items() if dev_id not in shown}
    errors: dict[str, str] = {}
    if not user_input:
        return result, errors

    submitted: dict[str, Any] = {}
    for field, value in user_input.items():
        dev_id = device_id_from_ip_field(str(field), devices)
        if dev_id is None or dev_id not in shown:
            continue
        submitted[dev_id] = value

    for dev_id in shown:
        raw = submitted.get(dev_id, "")
        text = "" if raw is None else str(raw).strip()
        if not text:
            continue
        ip = private_ipv4(text)
        if not ip:
            errors[dev_id] = "invalid_ip"
            continue
        result[dev_id] = ip
    return result, errors


def storage_path(hass: HomeAssistant) -> str:
    return hass.config.path(STORAGE_DIR, DEVICES_FILE)


def load_devices_file(hass: HomeAssistant) -> list[dict[str, Any]]:
    path = Path(storage_path(hass))
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as ex:  # noqa: BLE001
        _LOGGER.warning("Could not read %s: %s", path, ex)
        return []


def save_devices_file(hass: HomeAssistant, devices: list[dict[str, Any]]) -> None:
    path = Path(storage_path(hass))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(devices, indent=2, ensure_ascii=False), encoding="utf-8")
