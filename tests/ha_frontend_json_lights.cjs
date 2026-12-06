// Exercise the negotiated catalog against the HA WebSocket, never ESP32.
const assert = require('node:assert/strict');
const path = require('node:path');

module.exports = async function testJsonLights(page, output) {
  const document = () => page.evaluate(() => harness.element.$('draft-editor').document);
  await page.locator('#tab-editor').click();
  await page.evaluate(() => {
    const panel = harness.element;
    panel.$('draft-editor').begin(panel._original, panel._status.capabilities, 80);
  });
  await page.locator('#draft-room').selectOption('room');
  const entries = [
    ['light.bedroom_corner_light', 'rgb_color_temp'], ['light.white_only', 'color_temp'],
    ['light.rgb_only', 'rgb'], ['light.dim_only', 'dimmer'],
  ];
  for (const [entity, profile] of entries) {
    await page.locator('#draft-add-light').click();
    assert.equal(await page.locator('#draft-light-entity').inputValue(), '');
    await page.locator('#draft-choose-light').click();
    const option = page.locator(`[data-entity="${entity}"]`);
    await option.click();
    await page.locator('#draft-update-light').click();
    assert.equal((await document()).rooms.find(room => room.id === 'room').widgets.at(-1).settings.light_type, profile);
  }
  const draft = await document();
  const lights = draft.rooms.find(room => room.id === 'room').widgets.filter(widget => widget.type === 'light');
  assert.deepEqual(lights.map(widget => widget.settings.entity), entries.map(entry => entry[0]));
  assert.ok(draft.requires.includes('widget.light') && !draft.requires.includes('light-json-sources.v1'));
  assert.equal(await page.locator('#draft-add-light').isDisabled(), true, 'No fifth source in a full light inventory');

  await page.locator('#draft-room').selectOption('empty');
  await page.locator('#draft-add-light').click();
  await page.locator('#draft-choose-light').click();
  const fifth = page.locator('[data-entity="light.third"]');
  await fifth.waitFor();
  assert.equal(await fifth.isDisabled(), true);
  await page.locator('[data-entity="light.white_only"]').click();
  await page.locator('#draft-update-light').click();
  assert.equal((await document()).rooms.find(room => room.id === 'empty').widgets.at(-1).settings.entity, 'light.white_only');
  await page.setViewportSize({width:320, height:900});
  const widgets = page.locator('#draft-widgets');
  assert.ok(await widgets.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
  await widgets.screenshot({path:path.join(output, 'json-light-room-320.png')});
  await page.setViewportSize({width:1280, height:900});
  await page.locator('#draft-model-check').click();
  await page.waitForFunction(() => !harness.element._busy);
  assert.match(await page.locator('#draft-model-status').textContent(), /Valid model/);
};
