"""Chromium component acceptance against real HA auth/WS, fake device only."""

import asyncio
import os
from pathlib import Path
import shutil

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.http import StaticPathConfig
from homeassistant.helpers import area_registry as ar, entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.home_panel.const import CONF_ACCESS_KEY, CONF_URL, DOMAIN
from support import DEVICE_ID, TOKEN, capability_document, metadata, response

ROOT = Path(__file__).resolve().parents[2]
MANAGED_BROWSER = os.environ.get("HA_BROWSER_MANAGED_PLAYWRIGHT") == "1"


@pytest.mark.skipif(not shutil.which("node") or (not MANAGED_BROWSER and not Path("/usr/bin/chromium").exists()),
                    reason="Node, distro Playwright and Chromium required for browser acceptance")
@pytest.mark.parametrize("profile", ["legacy", "json-lights", "appliances"])
async def test_admin_frontend_in_chromium(hass, hass_client, hass_access_token, panel, profile):
    assert await async_setup_component(hass, "frontend", {})
    json_lights = profile != "legacy"

    def light_capability(_method, suffix, result):
        if suffix != "capabilities":
            return result
        if json_lights:
            caps = capability_document(panel.state, json_lights=True, json_climate=True)
            if profile == "appliances":
                caps["features"].append("appliance-json-readback.v1")
                caps["validation"]["json_appliances"] = {"max_humidifiers":2, "max_sockets":1}
            return response(caps)
        caps = capability_document(panel.state, readings=True)
        caps["runtime"]["preview_compiled"] = True
        caps["validation"]["read_only_light"] = {"entity":"light.bedroom_corner_light",
            "min_color_temperature":2000, "max_color_temperature":7042}
        caps["features"].extend(["light-readback-write.v1", "light-runtime-source.v1"])
        return response(caps)

    panel.change = light_capability
    # Preserve non-canonical whitespace and CRLF in the export/download round trip.
    panel.documents["active"] = b" \r\n" + panel.documents["active"] + b"\r\n"
    panel.state["active"] = metadata(panel.documents["active"])
    entry = MockConfigEntry(domain=DOMAIN, title="Bedroom / Спальня", unique_id=DEVICE_ID,
                            data={CONF_URL: "http://panel.test", CONF_ACCESS_KEY: TOKEN})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    areas, entities = ar.async_get(hass), er.async_get(hass)
    bedroom, kitchen = areas.async_create("Спальня"), areas.async_create("Кухня")
    for domain, key, name, area, extra in (
        ("scene", "evening", "Вечер", bedroom, {}),
        ("script", "good_night", "Ночь", kitchen, {}),
        ("scene", "hidden", "Hidden", bedroom, {"hidden_by":er.RegistryEntryHider.USER}),
        ("button", "missing", "Missing", bedroom, {}),
    ):
        entity = entities.async_get_or_create(domain, DOMAIN, key, suggested_object_id=key,
                                              original_name=name, **extra)
        entities.async_update_entity(entity.entity_id, area_id=area.id)
        hass.states.async_set(entity.entity_id, "unavailable" if key == "missing" else "unknown")
    for index in range(30):
        hass.states.async_set(f"button.extra_{index:02}", "unknown", {"friendly_name":f"Extra {index}"})
    hass.states.async_set("sensor.bedroom_temperature", "25.1", {"friendly_name":"Bedroom temperature",
        "unit_of_measurement":"\u00b0C", "device_class":"temperature"})
    hass.states.async_set("sensor.bedroom_humidity", "unavailable", {"friendly_name":"Bedroom humidity",
        "unit_of_measurement":"%", "device_class":"humidity"})
    hass.states.async_set("binary_sensor.plug_problem", "on", {"friendly_name":"Plug fault", "device_class":"problem"})
    hass.states.async_set("light.bedroom_corner_light", "off", {"friendly_name":"Corner Light",
        "supported_color_modes":["rgb", "color_temp"], "min_color_temp_kelvin":2000, "max_color_temp_kelvin":7042})
    hass.states.async_set("light.test_light_group", "on", {"friendly_name":"Test Light Group",
        "supported_color_modes":["rgb", "color_temp"], "min_color_temp_kelvin":1700, "max_color_temp_kelvin":6500})
    hass.states.async_set("light.dim_only", "on", {"friendly_name":"Dim only", "supported_color_modes":["brightness"]})
    hass.states.async_set("light.third", "off", {"friendly_name":"Third light",
        "supported_color_modes":["rgb", "color_temp"], "min_color_temp_kelvin":1700, "max_color_temp_kelvin":6500})
    if json_lights:
        hass.states.async_set("light.white_only", "off", {"friendly_name":"Mirror Light",
            "supported_color_modes":["color_temp"], "min_color_temp_kelvin":2000, "max_color_temp_kelvin":6536})
        hass.states.async_set("light.rgb_only", "off", {"friendly_name":"RGB light", "supported_color_modes":["xy"]})
    hass.states.async_set("climate.bedroom_ac", "cool", {"friendly_name":"Bedroom AC", "temperature":24})
    hass.states.async_set("humidifier.bedroom", "off", {"friendly_name":"Bedroom humidifier", "min_humidity":30,
        "max_humidity":60, "available_modes":["Off", "Auto", "Sleep"]})
    hass.states.async_set("switch.plug", "off", {"friendly_name":"Plug"})
    hass.states.async_set("sensor.tank", "1", {"friendly_name":"Tank level"})
    hass.states.async_set("sensor.plug_power", "0", {"friendly_name":"Plug power"})
    unloaded = MockConfigEntry(domain=DOMAIN, title='<img src=x onerror="window.injected=1">',
                               unique_id="unloaded-preview", data={})
    unloaded.add_to_hass(hass)
    await hass.http.async_register_static_paths([
        StaticPathConfig("/home_panel_browser_fixture", str(ROOT / "tests/fixtures/ha_frontend"), False)])
    client = await hass_client()
    output = ROOT / "build/ha-frontend"
    output.mkdir(parents=True, exist_ok=True)
    process = await asyncio.create_subprocess_exec(
        "node", str(ROOT / "tests/ha_frontend_web.cjs"), cwd=ROOT,
        env={**os.environ, "HA_BROWSER_ORIGIN": str(client.make_url("/")).rstrip("/"),
             "HA_BROWSER_TOKEN": hass_access_token, "HA_BROWSER_ENTRY": entry.entry_id,
             "HA_BROWSER_UNLOADED": unloaded.entry_id,
             "HA_BROWSER_JSON_LIGHTS": "1" if json_lights else "0",
             "HA_BROWSER_APPLIANCES_ONLY": "1" if profile == "appliances" else "0",
             "PLANT_SETTINGS_DISTRO_PLAYWRIGHT": "0" if MANAGED_BROWSER else "1"},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 220)
        assert process.returncode == 0, stdout.decode()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await hass.async_block_till_done()
    if profile != "appliances":
        assert (output / "download.json").read_bytes() == panel.documents["active"]
    assert {path for method, path, *_ in panel.calls if method == "POST"} == {
        "/panel/runtime/api/export", "/panel/runtime/api/validate"}
