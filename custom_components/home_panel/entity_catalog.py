"""Bounded, read-only widget catalog from public registry/state APIs."""

import re

from homeassistant.components.light.const import ColorMode, LightEntityCapabilityAttribute as LightAttribute
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, entity_registry as er

from ._core import JsonLightInventory, ProtocolError, model

ACTION_DOMAINS = ("script", "scene", "button", "input_button")
CATALOG_DOMAINS = {"action": ACTION_DOMAINS, "sensor": ("sensor",), "status": ("binary_sensor",), "light": ("light",),
                   "climate": ("climate",), "humidifier": ("humidifier",), "socket": ("switch",)}
MAX_AREAS = 256


def _light_defaults(entity: str, attributes, inventory: JsonLightInventory | None):
    modes = attributes.get(LightAttribute.SUPPORTED_COLOR_MODES)
    if not isinstance(modes, (list, set, tuple, frozenset)):
        return None
    temperature = ColorMode.COLOR_TEMP in modes
    rgb = any(mode in modes for mode in (ColorMode.RGB, ColorMode.HS, ColorMode.XY))
    profile = ("rgb_color_temp" if rgb and temperature else "rgb" if rgb else "color_temp" if temperature else
               "dimmer" if ColorMode.BRIGHTNESS in modes else None)
    if profile is None:
        return None
    fields = {"min_color_temperature": attributes.get(LightAttribute.MIN_COLOR_TEMP_KELVIN),
              "max_color_temperature": attributes.get(LightAttribute.MAX_COLOR_TEMP_KELVIN)} if temperature else {}
    if inventory is None:
        if (profile != "rgb_color_temp" or not all(type(bound) is int for bound in fields.values()) or
                not 1000 <= fields["min_color_temperature"] < fields["max_color_temperature"] <= 40000):
            return None
        return fields
    defaults = {"light_type": profile, **fields}
    try:
        inventory.profile({"entity": entity, **defaults})
    except ProtocolError:
        return None
    return defaults


def _humidifier_defaults(attributes):
    modes = attributes.get("available_modes")
    choices, identities = [], {"off"}
    if isinstance(modes, (list, tuple)):
        for mode in modes[:32]:
            if (not isinstance(mode, str) or not mode.strip() or mode.strip().casefold() == "off" or
                    any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in mode) or
                    len(mode.encode()) > 127):
                continue
            identity = model.safe_id(mode)
            if identity in identities:
                continue
            identities.add(identity)
            choices.append(mode)
            if len(choices) == 7:
                break
    result = {"modes": [{"label": mode, "value": mode} for mode in choices], "card_modes": choices[:3]}
    lower, upper = attributes.get("min_humidity"), attributes.get("max_humidity")
    if (type(lower) in (int, float) and type(upper) in (int, float) and
            0 <= lower < upper <= 100 and int(lower) == lower and int(upper) == upper):
        lower, upper = int(lower), int(upper)
        result.update(humidity_min=lower, humidity_max=upper, humidity_step=min(5, upper - lower))
    return result


@callback
def async_catalog(hass: HomeAssistant, *, scope: str = "action", domain: str = "", area_id: str | None = "",
                  query: str = "", include_inactive: bool = False, offset: int = 0,
                  limit: int = 25, compiled_light: dict | None = None,
                  json_lights: JsonLightInventory | None = None) -> dict:
    """Return only display metadata, never arbitrary state attributes or services.

    Empty area means all areas; None means no effective area. Each explicit
    request is a fresh snapshot, not a subscription or stable pagination cursor.
    """
    registry = er.async_get(hass)
    domains = (domain,) if domain else CATALOG_DOMAINS[scope]
    states = {state.entity_id: state for state in hass.states.async_all(domains)}
    entries = {entry.entity_id: entry for entry in registry.entities.values()
               if entry.domain in domains}
    areas = ar.async_get(hass)
    needle = query.strip().casefold()
    rows = []
    total = 0
    for entity_id in sorted(entries.keys() | states.keys()):
        entry, state = entries.get(entity_id), states.get(entity_id)
        if scope in ("climate", "humidifier", "socket") and (
                len(entity_id) > 127 or not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity_id)):
            continue
        light_defaults = None
        if scope == "light":
            if len(entity_id) > 127 or not re.fullmatch(r"light\.[a-z0-9_]+", entity_id):
                continue
            if compiled_light and entity_id == compiled_light["entity"]:
                light_defaults = {key: value for key, value in compiled_light.items() if key != "entity"}
            else:
                light_defaults = _light_defaults(entity_id, state.attributes if state else {}, json_lights)
            if light_defaults is None:
                continue
        disabled = entry is not None and entry.disabled_by is not None
        hidden = entry is not None and entry.hidden_by is not None
        if (disabled or hidden) and not include_inactive:
            continue
        effective_area = er.async_get_effective_area_id(hass, entry) if entry else None
        if area_id != "" and effective_area != area_id:
            continue
        name = er.async_get_full_entity_name(hass, entry) if entry else ""
        if not name and state:
            name = state.attributes.get("friendly_name", "")
        name = name if isinstance(name, str) and name else entity_id
        if needle and needle not in entity_id.casefold() and needle not in name.casefold():
            continue
        total += 1
        if not offset < total <= offset + limit:
            continue
        area = areas.async_get_area(effective_area) if effective_area else None
        availability = ("missing" if state is None else "unavailable" if state.state == STATE_UNAVAILABLE
                        else "unknown" if state.state == STATE_UNKNOWN else "available")
        rows.append({"entity_id": entity_id, "name": name[:256],
                     "domain": entity_id.partition(".")[0], "area_id": effective_area,
                     "area_name": area.name[:256] if area else None,
                     "availability": availability, "disabled": disabled, "hidden": hidden})
        if scope in ("sensor", "status"):
            defaults = {}
            attributes = state.attributes if state else {}
            unit, device_class = attributes.get("unit_of_measurement"), attributes.get("device_class")
            if (scope == "sensor" and isinstance(unit, str) and len(unit) <= 32 and
                    not any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in unit)):
                defaults["unit"] = unit
            if isinstance(device_class, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", device_class):
                defaults["device_class"] = device_class
            rows[-1]["defaults"] = defaults
        elif light_defaults is not None:
            rows[-1]["defaults"] = light_defaults
        elif scope == "climate":
            unit = hass.config.units.temperature_unit
            rows[-1]["defaults"] = {"unit": str(unit)} if unit in ("\u00b0C", "\u00b0F") else {}
        elif scope == "humidifier":
            rows[-1]["defaults"] = _humidifier_defaults(state.attributes if state else {})
    area_list = sorted(areas.async_list_areas(), key=lambda area: area.id)
    return {"version": 1, "scope": scope + "_entities", "domains": list(CATALOG_DOMAINS[scope]),
            "areas": [{"id": area.id, "name": area.name[:256]} for area in area_list[:MAX_AREAS]],
            "areas_truncated": len(area_list) > MAX_AREAS,
            "items": rows, "total": total, "offset": offset,
            "next_offset": offset + limit if offset + limit < total else None}
