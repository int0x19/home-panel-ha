// One negotiated light source; real browser/HA Store, no deployment.
const assert = require('node:assert/strict');
const path = require('node:path');

module.exports = async function testLight(page, output) {
  const document = () => page.evaluate(() => harness.element.$('draft-editor').document);
  const idle = () => page.waitForFunction(() => !harness.element._busy);
  await page.locator('#tab-editor').click();
  await page.evaluate(() => {
    const panel = harness.element;
    panel._lightOriginalCaps = structuredClone(panel._status.capabilities);
    panel._status.capabilities.features = panel._status.capabilities.features.filter(f => !f.startsWith('light-'));
    delete panel._status.capabilities.validation.read_only_light;
    panel._update();
    panel.$('draft-editor').begin(panel._original, panel._status.capabilities, 80);
  });
  assert.equal(await page.locator('#draft-add-light').isHidden(), true);
  await page.evaluate(() => {
    const panel = harness.element, caps = panel._status.capabilities;
    caps.validation.read_only_light = {
      entity:'light.bedroom_corner_light', min_color_temperature:2000, max_color_temperature:7042};
    panel._update(); panel.$('draft-editor').begin(panel._original, caps, 80);
  });
  await page.locator('#draft-add-light').click();
  assert.equal(await page.locator('#draft-light-entity').inputValue(), 'light.bedroom_corner_light');
  assert.equal(await page.locator('#draft-light-entity').evaluate(input => input.readOnly), true);
  assert.equal(await page.locator('#draft-choose-light').isHidden(), true);
  await page.locator('#draft-light-name').fill('\u0423\u0433\u043b\u043e\u0432\u043e\u0439 \u0441\u0432\u0435\u0442');
  for (const width of [320, 1280]) {
    await page.setViewportSize({width, height:900});
    assert.deepEqual(await page.evaluate(() => {
      const root = harness.element.$('draft-editor').shadowRoot;
      return [...root.querySelectorAll('.draft-toolbar, .draft-fields, button, input, select')]
        .filter(n => n.getClientRects().length && n.scrollWidth > n.clientWidth + 1).map(n => n.id || n.className);
    }), [], 'No overflow in the light form');
    await page.locator('#draft-light-form').screenshot({path:path.join(output, 'light-form-' + width + '.png')});
  }
  await page.locator('#draft-update-light').click();
  const draft = await document();
  assert.deepEqual(draft.rooms[0].widgets.at(-1).settings, {
    name:'\u0423\u0433\u043b\u043e\u0432\u043e\u0439 \u0441\u0432\u0435\u0442',
    entity:'light.bedroom_corner_light', light_type:'rgb_color_temp',
    min_color_temperature:2000, max_color_temperature:7042});
  assert.ok(draft.requires.includes('widget.light'));
  assert.equal(await page.locator('#draft-add-light').isDisabled(), true);
  await page.locator('#draft-model-check').click(); await idle();
  assert.match(await page.locator('#draft-model-status').textContent(), /Valid model/);
  await page.locator('#draft-save-ha').click(); await idle();
  await page.locator('#draft-load-ha').click(); await idle();
  assert.deepEqual(await document(), draft);
  // Every other readiness gate may pass, but an unadvertised document feature still blocks Send.
  await page.evaluate(() => {
    const editor = harness.element.$('draft-editor');
    editor._context = {...editor._context, canSend:true, fresh:true};
    editor._sendImport = 'synthetic';
    editor.acceptValidation({valid:true}, editor._version, JSON.stringify(editor.document));
  });
  assert.equal(await page.locator('#draft-send').isDisabled(), true);
  await page.evaluate(() => {
    const editor = harness.element.$('draft-editor');
    const caps = structuredClone(editor._caps);
    caps.features.push('light-readback-write.v1');
    editor._caps = caps;
    editor._context = {...editor._context, capabilities:caps};
    editor._controls();
  });
  assert.equal(await page.locator('#draft-send').isEnabled(), true);
  await page.evaluate(() => {
    const editor = harness.element.$('draft-editor');
    const changed = structuredClone(editor._caps);
    changed.features = changed.features.filter(feature => feature !== 'light-readback-write.v1');
    editor._context = {...editor._context, capabilities:changed};
    editor._controls();
  });
  assert.equal(await page.locator('#draft-send').isDisabled(), true);
  page.once('dialog', dialog => dialog.accept());
  await page.locator('#draft-delete-ha').click(); await idle();
  await page.evaluate(() => {
    const panel = harness.element;
    panel.$('draft-editor').clear(); panel._status.capabilities = panel._lightOriginalCaps;
    delete panel._lightOriginalCaps; panel._update();
    panel.$('draft-editor').begin(panel._original, panel._status.capabilities, 80);
  });
  await page.setViewportSize({width:320, height:900});
  const before = await page.evaluate(() => harness.calls.length);
  await page.locator('#draft-add-light').click();
  await page.locator('#draft-choose-light').click();
  const option = page.locator('[data-entity="light.test_light_group"]');
  await option.waitFor();
  for (const width of [320, 1280]) {
    await page.setViewportSize({width, height:900});
    const picker = page.locator('#entity-picker');
    assert.ok(await picker.evaluate(n => n.scrollWidth <= n.clientWidth + 1));
    await picker.screenshot({path:path.join(output, 'light-picker-' + width + '.png')});
  }
  assert.equal(await page.locator('[data-entity="light.dim_only"]').count(), 0);
  await option.click();
  assert.equal(await page.locator('#draft-light-entity').inputValue(), 'light.test_light_group');
  await page.locator('#draft-update-light').click();
  const selected = (await document()).rooms[0].widgets.at(-1);
  assert.deepEqual(selected.settings, {name:'Test Light Group', entity:'light.test_light_group',
    light_type:'rgb_color_temp', min_color_temperature:1700, max_color_temperature:6500});
  assert.deepEqual(await page.evaluate(start => harness.calls.slice(start).map(c => c.scope), before), ['light']);
  assert.equal(await page.locator('#draft-add-light').isDisabled(), true, 'Legacy panel keeps one placement');
  await page.evaluate(() => {
    const panel = harness.element, editor = panel.$('draft-editor');
    panel._legacyLightCaps = structuredClone(panel._status.capabilities);
    panel._status.capabilities.features.push('light-mixed-sources.v1');
    editor.clear(); panel._update(); editor.begin(panel._original, panel._status.capabilities, 80);
  });
  await page.locator('#draft-add-light').click();
  await page.locator('#draft-update-light').click();
  await page.locator('#draft-add-light').click();
  assert.equal(await page.locator('#draft-light-entity').inputValue(), '');
  assert.equal(await page.locator('#draft-update-light').isDisabled(), true);
  await page.locator('#draft-choose-light').click();
  assert.equal(await page.locator('[data-entity="light.bedroom_corner_light"]').isDisabled(), true);
  await page.locator('[data-entity="light.test_light_group"]').click();
  assert.equal(await page.locator('#draft-light-entity').inputValue(), 'light.test_light_group');
  await page.locator('#draft-update-light').click();
  const pair = await document();
  assert.deepEqual(pair.rooms[0].widgets.filter(w => w.type === 'light').map(w => w.settings.entity),
    ['light.bedroom_corner_light', 'light.test_light_group']);
  assert.ok(!pair.requires.includes('light-mixed-sources.v1'));
  assert.equal(await page.locator('#draft-add-light').isDisabled(), true);
  await page.locator('#draft-model-check').click(); await idle();
  assert.match(await page.locator('#draft-model-status').textContent(), /Valid model/);
  await page.locator('#draft-room').selectOption('empty');
  await page.locator('#draft-add-light').click();
  assert.equal(await page.locator('#draft-light-entity').inputValue(), 'light.bedroom_corner_light');
  await page.locator('#draft-choose-light').click();
  assert.equal(await page.locator('[data-entity="light.third"]').isDisabled(), true);
  await page.locator('#entity-cancel').click();
  await page.locator('#draft-update-light').click();
  assert.equal((await document()).rooms.find(r => r.id === 'empty').widgets.at(-1).settings.entity, 'light.bedroom_corner_light');
  await page.locator('#draft-room').selectOption('room');
  for (const width of [320, 1280]) {
    await page.setViewportSize({width, height:900});
    await page.locator('#draft-widgets').screenshot({path:path.join(output, 'mixed-light-widgets-' + width + '.png')});
  }
  await page.evaluate(() => {
    const panel = harness.element;
    panel._status.capabilities = panel._legacyLightCaps; delete panel._legacyLightCaps;
    panel.$('draft-editor').clear(); panel._update();
  });
};
