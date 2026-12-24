"""Test helpers that stub Home Assistant when the package is not installed."""
from __future__ import annotations

import sys
import types
from datetime import timedelta
from typing import Any


def _ensure_module(name: str) -> types.ModuleType:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        sys.modules[name] = module
    return module


def install_homeassistant_stubs() -> None:
    """Install minimal Home Assistant modules used by this integration."""
    try:
        import homeassistant  # noqa: F401
        return
    except ImportError:
        pass

    ha = _ensure_module("homeassistant")
    config_entries = _ensure_module("homeassistant.config_entries")
    core = _ensure_module("homeassistant.core")
    exceptions = _ensure_module("homeassistant.exceptions")
    helpers = _ensure_module("homeassistant.helpers")
    device_registry = _ensure_module("homeassistant.helpers.device_registry")
    update_coordinator = _ensure_module("homeassistant.helpers.update_coordinator")
    config_validation = _ensure_module("homeassistant.helpers.config_validation")
    const = _ensure_module("homeassistant.const")

    class ConfigEntry:
        def __init__(
            self,
            entry_id: str = "entry",
            data: dict[str, Any] | None = None,
            options: dict[str, Any] | None = None,
        ) -> None:
            self.entry_id = entry_id
            self.data = data or {}
            self.options = options or {}
            self.update_listeners: list[Any] = []

        def add_update_listener(self, listener):
            self.update_listeners.append(listener)
            return listener

        def async_on_unload(self, func):
            return func

    class HomeAssistant:
        def __init__(self) -> None:
            self.data: dict[str, Any] = {}
            self.config_entries = types.SimpleNamespace(
                async_forward_entry_setups=_async_noop,
                async_unload_platforms=_async_true,
                async_reload=_async_true,
                async_get_entry=lambda _entry_id: None,
            )

        async def async_add_executor_job(self, func, *args):
            return func(*args)

    class ConfigEntryNotReady(Exception):
        """Stub matching Home Assistant's setup retry exception."""

    class UpdateFailed(Exception):
        """Stub matching Home Assistant's coordinator update failure."""

    class DataUpdateCoordinator:
        def __class_getitem__(cls, _item):
            return cls

        def __init__(
            self,
            hass: HomeAssistant,
            logger: Any,
            name: str,
            update_interval: timedelta | None = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None
            self.last_update_success = True
            self.last_exception: Exception | None = None

        async def async_config_entry_first_refresh(self) -> None:
            try:
                self.data = await self._async_update_data()
            except Exception as ex:
                self.last_update_success = False
                self.last_exception = ex
                raise ConfigEntryNotReady(str(ex)) from ex
            self.last_update_success = True
            self.last_exception = None

        def async_set_updated_data(self, data: Any) -> None:
            self.data = data
            self.last_update_success = True

    async def _async_noop(*_args, **_kwargs):
        return None

    async def _async_true(*_args, **_kwargs):
        return True

    class _Registry:
        def __init__(self) -> None:
            self.devices: dict[tuple[str, str], Any] = {}

        def async_get_device_by_identifier(self, identifier, _config_entry_id):
            return self.devices.get(identifier)

    registry = _Registry()

    def async_get(_hass):
        return registry

    def async_entries_for_config_entry(_registry, _entry_id):
        return list(registry.devices.values())

    class ConfigFlow:
        def __init_subclass__(cls, domain: str | None = None, **kwargs):
            super().__init_subclass__(**kwargs)
            cls.DOMAIN = domain

    class OptionsFlow:
        def __init__(self) -> None:
            self.hass = None
            self.config_entry = None

        def async_show_form(self, step_id, data_schema=None, errors=None, description_placeholders=None):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

        def async_create_entry(self, title, data):
            return {"type": "create_entry", "title": title, "data": data}

        def async_abort(self, reason):
            return {"type": "abort", "reason": reason}

    config_validation.string = str

    config_entries.ConfigEntry = ConfigEntry
    config_entries.ConfigFlow = ConfigFlow
    config_entries.OptionsFlow = OptionsFlow
    helpers.config_validation = config_validation
    core.HomeAssistant = HomeAssistant
    exceptions.ConfigEntryNotReady = ConfigEntryNotReady
    helpers.device_registry = device_registry
    helpers.update_coordinator = update_coordinator
    device_registry.async_get = async_get
    device_registry.async_entries_for_config_entry = async_entries_for_config_entry
    device_registry._test_registry = registry
    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.UpdateFailed = UpdateFailed
    const.CONF_CLIENT_ID = "client_id"
    const.CONF_CLIENT_SECRET = "client_secret"
    const.CONF_REGION = "region"
    const.CONF_USERNAME = "username"

    ha.config_entries = config_entries
    ha.core = core
    ha.exceptions = exceptions
    ha.helpers = helpers
    ha.const = const
    helpers.device_registry = device_registry
    helpers.update_coordinator = update_coordinator


install_homeassistant_stubs()
