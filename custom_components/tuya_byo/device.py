"""TinyTuya-backed local device wrapper."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

import tinytuya
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .util import private_ip

_LOGGER = logging.getLogger(__name__)
# 0.24.0 briefly reused a persistent connection for status polling to cut
# handshake overhead, but that caused intermittent disconnects/erratic state
# on at least one device -- consistent with the reason _make_device_sync
# below avoids persistence for writes too. Reverted: every poll uses a fresh
# connection again. 12s (vs the original 15s) is a modest, conservative
# speed-up rather than the more aggressive 6s tried in 0.24.0.
SCAN_INTERVAL = timedelta(seconds=12)


class TuyaBYODevice(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator and command wrapper for a Tuya local device."""

    def __init__(self, hass: HomeAssistant, config: dict[str, Any]) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"Tuya BYO {config.get('name')}",
            update_interval=SCAN_INTERVAL,
        )
        self.config = config
        self.device_id = config["id"]
        self.name = config.get("name", self.device_id)
        raw_manual = config.get("manual_ip")
        self.manual_ip = private_ip(raw_manual) or None
        if raw_manual and not self.manual_ip:
            _LOGGER.warning(
                "%s: manual address %s is not a local LAN IP; it will not be used",
                self.name,
                raw_manual,
            )
        raw_host = self.manual_ip or config.get("ip") or config.get("host")
        self.host = private_ip(raw_host) or None
        if raw_host and not self.host:
            _LOGGER.warning(
                "%s: configured address %s is not a local LAN IP; it will not be used",
                self.name,
                raw_host,
            )
        self._manual_ip_fallback_logged = False
        self.key = config.get("key") or config.get("local_key")
        self.version = float(config.get("version") or config.get("protocol_version") or 3.5)
        self.mapping = config.get("mapping") or {}
        self.cloud_model = config.get("cloud_model") or []
        self.cloud_status = config.get("cloud_status") or {}
        self._device = None
        self._lock = asyncio.Lock()
        # Devices without a fixed/reserved IP (or whose DHCP lease changed)
        # rely on Tuya's UDP broadcast discovery to find their current
        # address. That scan is slow (several seconds) and occasionally
        # misses the device's announcement, so the result is cached here and
        # only re-scanned when the cached address stops working, instead of
        # discovering from scratch on every single poll.
        self._cached_host: str | None = self.host
        # Remembers which write path (set_status/set_value/set_multiple_values)
        # actually worked last time for this device, so subsequent writes try
        # it first instead of always attempting them in a fixed order.
        self._preferred_write_path: str | None = None

    @property
    def identifiers(self):
        return {("tuya_byo", self.device_id)}

    @property
    def device_info(self):
        return {
            "identifiers": self.identifiers,
            "name": self.name,
            "manufacturer": "Tuya / Smart Life",
            "model": self.config.get("model") or self.config.get("product_name"),
            "sw_version": str(self.version),
        }

    def _resolve_host_sync(self, force_rescan: bool = False) -> str | None:
        """Return a usable local IP for this device.

        If a manual LAN IP is configured, it is preferred over discovery.
        If we already have one cached (from the manual IP, config, or a
        previous scan) and aren't being asked to force a rescan, use it
        directly -- this is the common, fast path. Otherwise, run Tuya's UDP
        broadcast discovery for this specific device_id (tinytuya.find_device),
        which takes several seconds and isn't always caught on the first try,
        so it's only done when actually necessary: no cached address yet, or
        the cached one just failed to respond (DHCP lease change, device moved
        networks, router reboot, etc).
        """
        if self.manual_ip and not force_rescan and not private_ip(self._cached_host):
            self._cached_host = self.manual_ip
        cached = private_ip(self._cached_host)
        if cached and not force_rescan:
            self._cached_host = cached
            return cached
        if self._cached_host and not cached:
            _LOGGER.warning(
                "%s: ignoring cached non-local address %s",
                self.name,
                self._cached_host,
            )
            self._cached_host = None
        _LOGGER.debug(
            "%s: scanning local network for device %s (%s)",
            self.name,
            self.device_id,
            "forced rescan" if force_rescan else "no cached address",
        )
        try:
            found = tinytuya.find_device(dev_id=self.device_id)
        except Exception as ex:  # noqa: BLE001
            _LOGGER.debug("%s: discovery scan failed: %s", self.name, ex)
            found = None
        raw_ip = found.get("ip") if isinstance(found, dict) else None
        ip = private_ip(raw_ip) or None
        if raw_ip and not ip:
            _LOGGER.warning(
                "%s: discovery returned non-local address %s; ignoring it",
                self.name,
                raw_ip,
            )
        elif ip:
            _LOGGER.debug("%s: discovered at %s", self.name, ip)
        else:
            _LOGGER.debug("%s: not found via broadcast discovery", self.name)
        self._cached_host = ip
        return ip

    def _make_device_sync(self, force_rescan: bool = False):
        """Create a fresh TinyTuya device inside executor only.

        We intentionally do not cache the TinyTuya object. Some Tuya 3.5 HVAC
        modules keep stale state or ignore writes when the same object/socket is
        reused. A fresh object per command/status is slower, but far more reliable
        and avoids Home Assistant event-loop blocking warnings.
        """
        host = private_ip(self._resolve_host_sync(force_rescan=force_rescan))
        if not host:
            raise RuntimeError(
                f"Unable to find {self.name} ({self.device_id}) on the network"
            )
        dev = tinytuya.Device(self.device_id, host, self.key)
        dev.set_version(self.version)
        dev.set_socketPersistent(False)
        return dev

    def _using_manual_ip(self) -> bool:
        return bool(self.manual_ip) and private_ip(self._cached_host) == self.manual_ip

    def _fallback_from_manual_ip(self, ex: Exception) -> None:
        """Log a warning when a configured manual IP cannot be reached."""
        if not self._using_manual_ip() or self._manual_ip_fallback_logged:
            return
        self._manual_ip_fallback_logged = True
        _LOGGER.warning(
            "%s: could not connect using manual IP %s (%s); falling back to local discovery",
            self.name,
            self.manual_ip,
            ex,
        )

    def _status_sync(self):
        try:
            dev = self._make_device_sync()
            return dev.status()
        except Exception as ex:  # noqa: BLE001
            # The cached/configured address may be stale. Force one rescan
            # and retry before giving up -- self-heals from IP changes
            # instead of requiring the user to notice and reconfigure.
            self._fallback_from_manual_ip(ex)
            _LOGGER.debug(
                "%s: status poll failed (%s), forcing a rescan and retrying once",
                self.name,
                ex,
            )
            dev = self._make_device_sync(force_rescan=True)
            return dev.status()

    @staticmethod
    def _looks_success(result: Any) -> bool:
        """Best-effort success detection for TinyTuya command responses."""
        if result is None:
            return False
        if isinstance(result, dict):
            if result.get("Error") or result.get("error"):
                return False
            # Bug fixed here: an explicit success/result=False is the device
            # unambiguously rejecting the command. This must be checked
            # *before* the permissive fallback below, otherwise
            # {"success": false} was being read as a success -- HA would show
            # the new state while the physical unit never actually changed.
            if result.get("success") is False:
                return False
            if result.get("result") is False:
                return False
            if result.get("success") is True:
                return True
            if result.get("result") is True:
                return True
            # TinyTuya often returns a dict with dps/devId on success, or just
            # the raw dps echo with no wrapper key at all (e.g. {"20": True}).
            # Kept permissive here (unlike the explicit False checks above)
            # because this shape is known to occur on working writes.
            if "dps" in result or "devId" in result or "dps" in str(result):
                return True
        return True

    def _write_path_attempts(self, dev, dp_int: int, value: Any) -> dict[str, Any]:
        """Return {path_name: callable} for the three write styles, in the
        order they should be tried this time (preferred path first)."""
        paths = {
            "set_status": lambda: dev.set_status(value, switch=dp_int),
            "set_value": lambda: dev.set_value(dp_int, value),
            "set_multiple_values": (
                (lambda: dev.set_multiple_values({dp_int: value}))
                if hasattr(dev, "set_multiple_values")
                else None
            ),
        }
        preferred = self._preferred_write_path
        if preferred and paths.get(preferred):
            ordered = {preferred: paths[preferred]}
            ordered.update({k: v for k, v in paths.items() if k != preferred})
            return ordered
        return paths

    def _set_dp_sync(self, dp: str | int, value: Any):
        """Write a single DP using all safe TinyTuya command paths.

        Different Tuya firmwares react differently to TinyTuya helpers. For HVAC
        devices in particular, set_status() can be ignored on some modules while
        set_value() works, or vice versa. We try the most direct command path and
        fall back without raising until all paths fail. A short pause between
        fallback attempts avoids hammering the module's local socket handler with
        back-to-back reconnects, which on some firmwares makes things worse
        (slower responses, or the device briefly refusing new connections).

        Once a path is known to work for this device, it's tried first on
        subsequent writes, so the common case is a single attempt instead of
        always working through set_status -> set_value -> set_multiple_values.
        """
        dp_int = int(dp)

        def _try_all_paths(force_rescan: bool = False) -> tuple[Any, list[str]]:
            errors: list[str] = []
            dev = self._make_device_sync(force_rescan=force_rescan)
            attempts = self._write_path_attempts(dev, dp_int, value)
            first = True
            for name, call in attempts.items():
                if call is None:
                    continue
                if not first:
                    time.sleep(0.3)
                    dev = self._make_device_sync()
                    call = self._write_path_attempts(dev, dp_int, value)[name]
                first = False
                try:
                    result = call()
                    if self._looks_success(result):
                        self._preferred_write_path = name
                        return result, errors
                    errors.append(f"{name} returned {result!r}")
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{name} failed: {ex}")
            return None, errors

        result, errors = _try_all_paths()
        if result is not None:
            return result

        # Every write path failed -- the cached/configured address may have
        # gone stale (DHCP change, etc). Force one rescan and retry the full
        # set of write paths once more before giving up.
        if errors:
            self._fallback_from_manual_ip(RuntimeError("; ".join(errors)))
        _LOGGER.debug(
            "%s: all write paths failed (%s), forcing a rescan and retrying once",
            self.name,
            "; ".join(errors),
        )
        result, errors2 = _try_all_paths(force_rescan=True)
        if result is not None:
            return result

        raise RuntimeError("; ".join(errors + errors2))

    def _set_dps_sync(self, values: dict[int, Any]):
        """Write several DPs in a single local command when possible.

        Sending one combined command instead of N sequential ones (each with its
        own reconnect + status refresh) is both faster and gentler on the module.
        Falls back to writing DPs one by one only if the device/tinytuya version
        can't do a multi-value write.
        """
        try:
            dev = self._make_device_sync()
            if hasattr(dev, "set_multiple_values"):
                result = dev.set_multiple_values(values)
                if self._looks_success(result):
                    return result
        except Exception as ex:  # noqa: BLE001
            _LOGGER.debug("set_multiple_values failed, falling back to per-DP writes: %s", ex)

        last_result = None
        for dp_int, value in values.items():
            last_result = self._set_dp_sync(dp_int, value)
        return last_result

    async def _async_update_data(self) -> dict[str, Any]:
        last_ex: Exception | None = None
        for attempt in range(2):
            try:
                async with self._lock:
                    status = await self.hass.async_add_executor_job(self._status_sync)
                dps = status.get("dps", status) if isinstance(status, dict) else {}
                data = {str(k): v for k, v in (dps or {}).items()}
                self._enhance_mapping_from_cloud(data)
                return data
            except Exception as ex:  # noqa: BLE001
                last_ex = ex
                if attempt == 0:
                    # One quick retry before giving up: local Tuya sockets
                    # occasionally refuse back-to-back connections, and a
                    # single retry avoids flapping the entity to unavailable.
                    await asyncio.sleep(1.0)
        raise UpdateFailed(str(last_ex)) from last_ex

    async def async_set_dp(self, dp: str | int, value: Any) -> None:
        await self.async_set_dps({dp: value})

    async def async_set_dps(self, values: dict[str | int, Any]) -> None:
        """Write multiple DPs in one local command and refresh state once."""
        int_values = {int(dp): value for dp, value in values.items()}
        async with self._lock:
            await self.hass.async_add_executor_job(self._set_dps_sync, int_values)
            # Force a fresh status read immediately after writing.
            status = await self.hass.async_add_executor_job(self._status_sync)
        dps = status.get("dps", status) if isinstance(status, dict) else {}
        self.async_set_updated_data({str(k): v for k, v in (dps or {}).items()})

    def find_dp(self, *codes: str) -> str | None:
        wanted = set(codes)
        for dp, meta in self.mapping.items():
            if meta.get("code") in wanted:
                return str(dp)
        return None


    def _enhance_mapping_from_cloud(self, data: dict[str, Any]) -> None:
        """Infer missing DP metadata from Tuya Cloud model/status.

        Best case: Cloud returns dp_id and we can map it exactly.
        Fallback: Cloud returns only code/value; we map only if the current value
        uniquely identifies one local DP. Ambiguous boolean values are left as dp_N.
        """
        # 1) Exact Cloud entries with dp_id.
        for item in self.cloud_model or []:
            if not isinstance(item, dict):
                continue
            dp_id = item.get("dp_id") or item.get("dpId") or item.get("id")
            code = item.get("code") or item.get("identifier") or item.get("name")
            if dp_id is None or not code:
                continue
            dp = str(dp_id)
            self.mapping[dp] = {
                **self.mapping.get(dp, {}),
                "code": str(code),
                "name": item.get("name") or item.get("desc") or str(code),
                "type": item.get("type", self.mapping.get(dp, {}).get("type", "Unknown")),
                "values": item.get("values") or self.mapping.get(dp, {}).get("values", {}),
            }

        # 2) Product-specific safe enrichments discovered from Cloud/local data.
        # Only applied as a last resort when DP5 is still unmapped -- now that
        # step 1 can resolve real dp_id data from the Things Data Model
        # endpoint, this must not clobber a correctly-identified mapping for
        # devices where DP5 turns out to be something else.
        product_id = str(self.config.get("product_id") or "")
        category = str(self.config.get("category") or "")
        dp5_code = str(self.mapping.get("5", {}).get("code", "dp_5"))
        if (category == "kt" or product_id == "hrzr8mr0mtgfwwri") and dp5_code.startswith("dp_"):
            # Johnson/Midea Tuya modules report DP5 as fan mode. User confirmed.
            self.mapping.setdefault("5", {})
            self.mapping["5"].update({
                "code": "fan_speed_enum",
                "name": "Fan speed",
                "type": "Enum",
                "values": {"range": ["auto", "low", "middle", "high", "strong"]},
            })

        # 3) Value-based unique matching for Cloud status entries with no dp_id.
        mapped_codes = {str(meta.get("code")) for meta in self.mapping.values() if isinstance(meta, dict)}
        unknown_dps = [dp for dp in data if str(self.mapping.get(dp, {}).get("code", f"dp_{dp}")).startswith("dp_")]
        for code, value in (self.cloud_status or {}).items():
            code = str(code)
            if code in mapped_codes:
                continue
            candidates = [dp for dp in unknown_dps if data.get(dp) == value]
            # Avoid guessing booleans when many values are False/True.
            if len(candidates) != 1:
                continue
            dp = candidates[0]
            typ = "Boolean" if isinstance(value, bool) else "Integer" if isinstance(value, int) else "String"
            self.mapping[dp] = {
                **self.mapping.get(dp, {}),
                "code": code,
                "name": code.replace("_", " ").title(),
                "type": typ,
                "values": {},
            }

    def get_dp_value(self, dp: str | int, default=None):
        return (self.data or {}).get(str(dp), default)

    def all_dps(self) -> list[str]:
        """Return all known DPS from mapping and from live status."""
        keys = set(str(k) for k in self.mapping.keys())
        keys.update(str(k) for k in (self.data or {}).keys())
        return sorted(keys, key=lambda item: int(item) if item.isdigit() else item)

    def dp_meta(self, dp: str | int) -> dict[str, Any]:
        """Return metadata for a DP, creating diagnostic metadata for live-only DPS."""
        dp = str(dp)
        meta = self.mapping.get(dp)
        if isinstance(meta, dict):
            return meta
        value = self.get_dp_value(dp)
        if isinstance(value, bool):
            typ = "Boolean"
        elif isinstance(value, int):
            typ = "Integer"
        elif isinstance(value, float):
            typ = "Float"
        elif isinstance(value, str):
            typ = "String"
        else:
            typ = "Unknown"
        return {"code": f"dp_{dp}", "type": typ, "values": {}, "diagnostic": True}

    def dp_code(self, dp: str | int) -> str:
        return str(self.dp_meta(dp).get("code") or f"dp_{dp}")
