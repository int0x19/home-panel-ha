"""HA administrator Send using the installed core and synthetic flash only."""

import asyncio
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
from unittest.mock import Mock

import pytest

from custom_components.home_panel._core import TransportError
from custom_components.home_panel.websocket_api import PREFIX, _run
from custom_components.home_panel import coordinator
from custom_components.home_panel._core import AiohttpTransport
from candidate_panel import CandidatePanel
from support import DEVICE_ID, TOKEN, capability_document, response
from test_websocket_api import command, connect_ws, entry, ws


@pytest.fixture
def panel():
    return CandidatePanel()


async def prepare(ws, entry, source="active"):
    imported = await command(ws, entry, "import", source=source)
    assert imported["success"]
    imported = imported["result"]
    doc = json.loads(imported["document"])
    if source != "candidate":
        doc["revision"] = imported["status"]["high_water_revision"] + 1
        doc["rooms"][0]["name"] = "Детская"
    checked = await command(ws, entry, "validate", document=json.dumps(doc, indent=2), import_id=imported["import_id"])
    assert checked["success"]
    assert checked["result"]["validation"]["valid"]
    return imported["import_id"], checked["result"]["candidate_document"]


def uploads(panel):
    return [call for call in panel.calls if call[:2] == ("POST", "/panel/runtime/api/upload")]


async def test_send_exact_checked_bytes_without_apply_or_changing_loaded_ui(ws, entry, panel):
    original = deepcopy(panel.state)
    token, document = await prepare(ws, entry)
    result = await command(ws, entry, "send", import_id=token, document=document)
    assert result["success"]
    sent = result["result"]
    assert sent["candidate"] == {"revision": 32, "bytes": len(document.encode()),
        "sha256": hashlib.sha256(document.encode()).hexdigest(), "changed": True, "applied": False}
    assert panel.documents["candidate"] == document.encode() == uploads(panel)[0][3]
    for key in ("loaded_revision", "loaded_source", "active", "backup", "dispatch_enabled", "pending_trial", "restarting"):
        assert panel.state[key] == original[key]
    assert not sent["management_ready"] and not sent["deployment_ready"]
    assert entry.runtime_data.read_backend.import_id is None
    assert not entry.runtime_data.read_backend.busy
    for secret in (TOKEN, DEVICE_ID, panel.state["session_id"], original["write_base_sha256"], "http://panel.test"):
        assert secret not in json.dumps(sent)
    assert {path for method, path, *_ in panel.calls if method == "POST"} <= {
        "/panel/runtime/api/upload", "/panel/runtime/api/export", "/panel/runtime/api/validate"}
    before = len(panel.calls)
    again = await command(ws, entry, "send", import_id=token, document=document)
    assert again["error"]["code"] == "candidate_conflict" and len(panel.calls) == before


async def test_unchecked_or_changed_bytes_never_upload(ws, entry, panel):
    imported = (await command(ws, entry, "import", source="active"))["result"]
    for document in (imported["document"], "broken"):
        result = await command(ws, entry, "send", import_id=imported["import_id"], document=document)
        assert result["error"]["code"] == "candidate_conflict"
    token, document = await prepare(ws, entry)
    result = await command(ws, entry, "send", import_id=token, document=document + " ")
    assert result["error"]["code"] == "candidate_conflict"
    assert not uploads(panel)


async def prepare_light(ws, entry, panel, *, writable=False, runtime=False):
    profile = {"entity": "light.bedroom_corner_light", "min_color_temperature": 2000,
               "max_color_temperature": 7042}

    def light_capabilities(_method, suffix, result):
        if suffix != "capabilities":
            return result
        caps = capability_document(panel.state, readings=True)
        caps["runtime"]["preview_compiled"] = True
        caps["validation"]["read_only_light"] = profile
        if writable or runtime:
            caps["features"].append("light-readback-write.v1")
        if runtime:
            caps["features"].append("light-runtime-source.v1")
        return response(caps)

    panel.change = light_capabilities
    imported = (await command(ws, entry, "import", source="active"))["result"]
    caps = imported["capabilities"]
    assert caps["validation"]["read_only_light"] == profile
    assert "widget.light" not in caps["features"] and "light" not in caps["widget_types"]
    doc = json.loads(imported["document"])
    doc["revision"] += 1
    room = next(room for room in doc["rooms"] if room.get("kind") != "actions")
    chosen = {"entity":"light.test_light_group", "min_color_temperature":1700,
              "max_color_temperature":6500} if runtime else profile
    room["widgets"].append({"id": "corner_light", "type": "light", "settings": {
        **chosen, "name": "Corner Light", "light_type": "rgb_color_temp"}})
    doc["requires"] = sorted({*doc["requires"], "widget.light"})
    token = imported["import_id"]
    checked = (await command(ws, entry, "validate", document=json.dumps(doc), import_id=token))["result"]
    assert checked["validation"]["valid"]
    return token, checked["candidate_document"]


async def test_read_only_light_capability_allows_validation_but_not_send(ws, entry, panel):
    token, document = await prepare_light(ws, entry, panel)
    before = len(panel.calls)
    sent = await command(ws, entry, "send", document=document, import_id=token)
    assert sent["error"]["code"] == "invalid_document"
    assert len(panel.calls) == before and "candidate" not in panel.documents


async def test_runtime_light_catalog_and_send_share_the_opt_in(ws, entry, panel, hass):
    unsupported = await command(ws, entry, "entities", scope="light")
    assert unsupported["error"]["code"] == "unsupported_light_source"
    compatible = {"supported_color_modes":["rgb", "color_temp"], "min_color_temp_kelvin":1700,
                  "max_color_temp_kelvin":6500, "brightness":89, "rgb_color":[255, 14, 10]}
    hass.states.async_set("light.test_light_group", "on", compatible)
    hass.states.async_set("light.bedroom_corner_light", "off", compatible)
    hass.states.async_set("light.dim_only", "on", {"supported_color_modes":["brightness"]})
    hass.states.async_set("light.bad_bounds", "on", {**compatible, "min_color_temp_kelvin":True})
    hass.states.async_set("light.no_kelvin", "on", {**compatible, "supported_color_modes":["rgb"]})
    token, document = await prepare_light(ws, entry, panel, runtime=True)
    before_count = len(panel.calls)
    reply = await command(ws, entry, "entities", scope="light", domain="light", limit=1)
    assert reply["success"] and reply["result"]["total"] == 2
    assert reply["result"]["next_offset"] == 1
    assert reply["result"]["items"][0]["defaults"] == {
        "min_color_temperature":2000, "max_color_temperature":7042}
    result = (await command(ws, entry, "entities", scope="light", offset=1))["result"]
    picked, = result["items"]
    assert picked["entity_id"] == "light.test_light_group"
    assert picked["defaults"] == {"min_color_temperature":1700, "max_color_temperature":6500}
    assert "brightness" not in json.dumps(result) and "rgb_color" not in json.dumps(result)
    assert len(panel.calls) == before_count
    sent = await command(ws, entry, "send", document=document, import_id=token)
    assert sent["success"] and not sent["result"]["candidate"]["applied"]
    assert panel.documents["candidate"] == document.encode()
    assert not any(path.endswith("/apply") for _, path, *_ in panel.calls)


async def test_json_light_catalog_and_four_source_send(ws, entry, panel, hass):
    white = {"min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6536}
    for name, modes, attributes in (
        ("mirror", ["color_temp"], white), ("dimmer", ["brightness"], {}), ("rgb", ["xy"], {}),
        ("combined", ["color_temp", "hs"], white), ("out_of_range", ["color_temp"], {**white, "min_color_temp_kelvin": 999}),
        ("unsupported", ["rgbw"], {}), ("relay", ["onoff"], {}),
    ):
        hass.states.async_set(f"light.{name}", "off", {"supported_color_modes": modes, **attributes})

    def capabilities(_method, suffix, result):
        return response(capability_document(panel.state, json_lights=True)) if suffix == "capabilities" else result

    panel.change = capabilities
    imported = (await command(ws, entry, "import", source="active"))["result"]
    assert imported["capabilities"]["validation"]["json_lights"]["max_sources"] == 4
    assert "read_only_light" not in imported["capabilities"]["validation"]
    reply = await command(ws, entry, "entities", scope="light")
    assert reply["success"]
    items = {row["entity_id"]: row["defaults"] for row in reply["result"]["items"]}
    assert items == {
        "light.mirror": {"light_type": "color_temp", "min_color_temperature": 2000, "max_color_temperature": 6536},
        "light.combined": {"light_type": "rgb_color_temp", "min_color_temperature": 2000, "max_color_temperature": 6536},
        "light.dimmer": {"light_type": "dimmer"}, "light.rgb": {"light_type": "rgb"},
    }
    doc = json.loads(imported["document"])
    doc["revision"] += 1
    doc["requires"] = sorted({*doc["requires"], "widget.light"})
    room = next(room for room in doc["rooms"] if room.get("kind") != "actions")
    room["widgets"].extend({"id": entity.split(".")[1], "type": "light",
                             "settings": {"entity": entity, "name": entity, **profile}}
                            for entity, profile in items.items())
    token = imported["import_id"]
    checked = (await command(ws, entry, "validate", document=json.dumps(doc), import_id=token))["result"]
    assert checked["validation"]["valid"]
    sent = await command(ws, entry, "send", document=checked["candidate_document"], import_id=token)
    assert sent["success"] and panel.documents["candidate"] == checked["candidate_document"].encode()
    assert not sent["result"]["candidate"]["applied"] and not any(path.endswith("/apply") for _, path, *_ in panel.calls)

async def test_appliance_catalog_and_guarded_send(ws, entry, panel, hass):
    hass.states.async_set("humidifier.test", "off", {"min_humidity":30, "max_humidity":60,
        "available_modes":["Off", "Auto", "Sleep", "Auto"], "not_editor_data":"private"})
    hass.states.async_set("switch.test_plug", "off", {"friendly_name":"Test plug"})
    for scope in ("humidifier", "socket"):
        reply = await command(ws, entry, "entities", scope=scope)
        assert reply["error"]["code"] == "unsupported_appliance_source"

    def capabilities(_method, suffix, result):
        if suffix != "capabilities":
            return result
        caps = capability_document(panel.state, readings=True)
        caps["runtime"]["preview_compiled"] = True
        caps["features"].append("appliance-json-readback.v1")
        caps["validation"]["json_appliances"] = {"max_humidifiers":2, "max_sockets":1}
        return response(caps)

    panel.change = capabilities
    imported = (await command(ws, entry, "import", source="active"))["result"]
    assert imported["capabilities"]["validation"]["json_appliances"] == {"max_humidifiers":2, "max_sockets":1}
    count = len(panel.calls)
    humidifier = (await command(ws, entry, "entities", scope="humidifier"))["result"]["items"][0]
    plug = (await command(ws, entry, "entities", scope="socket"))["result"]["items"][0]
    assert len(panel.calls) == count and "not_editor_data" not in humidifier
    assert humidifier["defaults"] == {"humidity_min":30, "humidity_max":60, "humidity_step":5,
        "modes":[{"label":mode, "value":mode} for mode in ("Auto", "Sleep")], "card_modes":["Auto", "Sleep"]}
    doc = json.loads(imported["document"])
    doc["revision"] += 1
    doc["requires"] = sorted({*doc["requires"], "widget.humidifier", "widget.socket"})
    doc["rooms"][0]["widgets"].extend([
        {"id":"humidifier", "type":"humidifier", "settings":{"entity":humidifier["entity_id"], "name":"Humidifier",
            "humidifier":{**humidifier["defaults"], "water_entity":"sensor.tank", "water_attribute":"level"}}},
        {"id":"plug", "type":"socket", "settings":{"entity":plug["entity_id"], "name":"Plug", "widget":"socket",
            "socket":{"power":{"entity":"sensor.power", "kind":"numeric", "name":"Power", "scale":"1",
                               "precision":1, "unit":"W"}}}},
    ])
    token = imported["import_id"]
    checked = (await command(ws, entry, "validate", document=json.dumps(doc), import_id=token))["result"]
    assert checked["validation"]["valid"]
    sent = await command(ws, entry, "send", document=checked["candidate_document"], import_id=token)
    assert sent["success"] and panel.documents["candidate"] == checked["candidate_document"].encode()
    assert not sent["result"]["candidate"]["applied"] and not any(path.endswith("/apply") for _, path, *_ in panel.calls)


async def test_second_tab_import_invalidates_previous_baseline(ws, entry, panel, connect_ws):
    token, document = await prepare(ws, entry)
    other = await connect_ws()
    new = await command(other, entry, "import", source="active")
    assert new["result"]["import_id"] != token
    before = len(panel.calls)
    result = await command(ws, entry, "send", import_id=token, document=document)
    assert result["error"]["code"] == "candidate_conflict"
    assert len(panel.calls) == before and not uploads(panel)


@pytest.mark.parametrize("phase", ["check", "send"])
async def test_changed_panel_base_cannot_be_rebound(ws, entry, panel, phase):
    token, document = await prepare(ws, entry)
    panel.state["write_base_sha256"] = "c" * 64
    operation = "validate" if phase == "check" else "send"
    result = await command(ws, entry, operation, import_id=token, document=document)
    assert result["error"]["code"] == "candidate_conflict"
    assert not uploads(panel)


async def test_lost_reply_requires_inspection_and_import_never_replay(ws, entry, panel):
    token, document = await prepare(ws, entry)
    def lose(method, suffix, result):
        if suffix == "upload":
            raise TransportError("PRIVATE " + TOKEN)
        return result
    panel.change = lose
    result = await command(ws, entry, "send", import_id=token, document=document)
    assert result["error"]["code"] == "outcome_unknown" and TOKEN not in json.dumps(result)
    assert entry.runtime_data.read_backend.requires_status_refresh
    assert entry.runtime_data.read_backend.import_id is None
    assert panel.documents["candidate"] == document.encode() and len(uploads(panel)) == 1
    for operation in ("send", "validate"):
        result = await command(ws, entry, operation, import_id=token, document=document)
        assert result["error"]["code"] == "status_refresh_required"
    panel.change = lambda method, suffix, result: result
    assert (await command(ws, entry, "status"))["success"]
    result = await command(ws, entry, "send", import_id=token, document=document)
    assert result["error"]["code"] == "candidate_conflict"
    # Explicitly import and verify the saved candidate without a second flash write.
    token, same = await prepare(ws, entry, "candidate")
    result = await command(ws, entry, "send", import_id=token, document=same)
    assert result["success"] and not result["result"]["candidate"]["changed"]
    assert len(uploads(panel)) == 1


async def test_busy_send_blocks_other_tabs_and_poll_unload_cancels(hass, ws, entry, panel, connect_ws):
    token, document = await prepare(ws, entry)
    other = await connect_ws()
    started = asyncio.Event()
    request = panel.request
    async def hold(method, path, **kwargs):
        result = await request(method, path, **kwargs)
        if path.endswith("/upload"):
            started.set()
            await asyncio.Event().wait()
        return result
    panel.request = hold
    await ws.send_json_auto_id({"type": PREFIX + "send", "entry_id": entry.entry_id, "import_id": token, "document": document})
    await asyncio.wait_for(started.wait(), 2)
    backend = entry.runtime_data.read_backend
    before = len(panel.calls)
    result = await command(other, entry, "status")
    assert result["error"]["code"] == "panel_busy"
    await entry.runtime_data.async_refresh()
    assert len(panel.calls) == before
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert (await ws.receive_json())["error"]["code"] == "panel_unavailable"
    assert backend.closed and not backend.busy and backend.requires_status_refresh
    assert backend.import_id is None and len(uploads(panel)) == 1


async def test_later_import_invalidates_first_tab_and_changed_bytes_require_check(ws, entry, panel, connect_ws):
    token, document = await prepare(ws, entry)
    altered = json.loads(document)
    altered["rooms"][0]["name"] = "Another name"
    result = await command(ws, entry, "send", import_id=token, document=json.dumps(altered))
    assert result["error"]["code"] == "candidate_conflict"
    other = await connect_ws()
    second, _ = await prepare(other, entry)
    assert second != token
    before = len(panel.calls)
    result = await command(ws, entry, "send", import_id=token, document=document)
    assert result["error"]["code"] == "candidate_conflict" and len(panel.calls) == before
    assert not uploads(panel)


@pytest.mark.parametrize("document", ["broken", "", "a" * 65537, '{"revision":1,"revision":2}'])
async def test_prepare_rejects_invalid_or_oversized_model_before_post(ws, entry, panel, document):
    imported = (await command(ws, entry, "import", source="active"))["result"]
    panel.calls.clear()
    result = await command(ws, entry, "validate", import_id=imported["import_id"], document=document)
    assert result["error"]["code"] == "invalid_document"
    assert not any(method == "POST" for method, *_ in panel.calls)


async def test_unpaired_unicode_is_rejected_before_device_io(hass, ws, entry, panel):
    # HA's JSON WebSocket serializer itself refuses surrogate code points.
    # Exercise our independent input boundary without asking it to emit one.
    imported = (await command(ws, entry, "import", source="active"))["result"]
    connection = Mock()
    before = len(panel.calls)
    await _run(hass, connection, {"id":1, "entry_id":entry.entry_id,
        "document":"\ud800", "import_id":imported["import_id"]}, "validate")
    assert connection.send_error.call_args.args[1] == "invalid_document"
    assert len(panel.calls) == before


async def test_send_over_real_shared_ha_http_session(hass, panel, monkeypatch, aiohttp_server, socket_enabled, hass_ws_client):
    from aiohttp import web
    from pytest_homeassistant.common import MockConfigEntry
    from custom_components.home_panel.const import CONF_ACCESS_KEY, CONF_URL, DOMAIN
    monkeypatch.setattr(coordinator, "AiohttpTransport", AiohttpTransport)
    async def handler(request):
        result = await panel.request(request.method, request.path, headers=request.headers,
                                     body=await request.read(), max_bytes=16384)
        return web.Response(status=result.status, body=result.body, headers=result.headers)
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handler)
    server = await aiohttp_server(app)
    configured = MockConfigEntry(domain=DOMAIN, title="Panel", unique_id=DEVICE_ID,
        data={CONF_URL:str(server.make_url("/")).rstrip("/"), CONF_ACCESS_KEY:TOKEN})
    configured.add_to_hass(hass)
    assert await hass.config_entries.async_setup(configured.entry_id)
    socket = await hass_ws_client()
    try:
        token, document = await prepare(socket, configured)
        result = await command(socket, configured, "send", import_id=token, document=document)
        assert result["success"] and result["result"]["candidate"]["changed"]
        assert len(uploads(panel)) == 1
    finally:
        await socket.close()
        await hass.async_block_till_done()


@pytest.mark.skipif(not shutil.which("node") or (os.environ.get("HA_BROWSER_MANAGED_PLAYWRIGHT") != "1" and
                    not Path("/usr/bin/chromium").exists()), reason="Chromium/Node required")
@pytest.mark.parametrize("lost", [False, True])
async def test_send_in_chromium(hass, entry, panel, hass_client, hass_access_token, lost):
    from homeassistant.components.http import StaticPathConfig
    from homeassistant.setup import async_setup_component
    from custom_components.home_panel.frontend import async_setup_panel
    root = Path(__file__).resolve().parents[2]
    loaded = (panel.state["loaded_source"], panel.state["loaded_revision"])
    assert await async_setup_component(hass, "frontend", {})
    assert await async_setup_panel(hass)
    await hass.http.async_register_static_paths([
        StaticPathConfig("/home_panel_browser_fixture", str(root / "tests/fixtures/ha_frontend"), False)])
    client = await hass_client()
    process = await asyncio.create_subprocess_exec("node", str(root / "tests/ha_frontend_send.cjs"), cwd=root,
        env={**os.environ, "HA_BROWSER_ORIGIN":str(client.make_url("/")).rstrip("/"),
             "HA_BROWSER_TOKEN":hass_access_token, "HA_BROWSER_ENTRY":entry.entry_id,
             "HA_SEND_LOST":"1" if lost else "0"},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 120)
        assert process.returncode == 0, stdout.decode()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await hass.async_block_till_done()
    assert len(uploads(panel)) == 1
    assert (panel.state["loaded_source"], panel.state["loaded_revision"]) == loaded
    assert not panel.state["pending_trial"]
    assert {path for method, path, *_ in panel.calls if method == "POST"} == {
        "/panel/runtime/api/validate", "/panel/runtime/api/export", "/panel/runtime/api/upload"}
