const assert = require('node:assert/strict');
const path = require('node:path');

module.exports = async function testClimate(page, output, available) {
  await page.evaluate(() => {
    const panel = harness.element;
    panel.$('draft-editor').begin(panel._original, panel._status.capabilities, 90);
  });
  await page.locator('#draft-room').selectOption('room');
  const add = page.locator('#draft-add-climate');
  assert.equal(await add.isVisible(), available);
  if (!available) return;
  await page.setViewportSize({width:320, height:900});
  await add.click();
  const entity = page.locator('#draft-sensor-entity');
  await page.locator('#draft-choose-sensor').click();
  await page.locator('[data-entity="climate.bedroom_ac"]').click();
  assert.equal(await entity.inputValue(), 'climate.bedroom_ac');
  assert.equal(await page.locator('#draft-climate-unit').inputValue(), '\u00b0C');
  assert.equal(await page.locator('#draft-sensor-group').isVisible(), false);
  assert.equal(await page.locator('#draft-sensor-class').isVisible(), false);
  await page.locator('#draft-sensor-form').screenshot({path:path.join(output, 'draft-climate-320.png')});
  await page.locator('#draft-update-sensor').click();
  const draft = () => page.evaluate(() => harness.element.$('draft-editor').document);
  const card = (await draft()).rooms.find(r => r.id === 'room').widgets.at(-1);
  assert.deepEqual(card.settings, {entity:'climate.bedroom_ac', name:'Bedroom AC', unit:'\u00b0C'});
  assert.equal(card.type, 'climate');
  assert.ok((await draft()).requires.includes('widget.climate'));
  assert.match(await page.locator('#draft-fit').textContent(), /^80 \/ /);
  await page.locator(`[data-widget-id="${card.id}"] .draft-widget-main`).click();
  await page.locator('#draft-sensor-target').selectOption('empty');
  await page.locator('#draft-update-sensor').click();
  assert.equal((await draft()).rooms.find(r => r.id === 'empty').widgets[0].id, card.id);
  await page.locator('#draft-model-check').click();
  await page.waitForFunction(() => !harness.element._busy);
  assert.match(await page.locator('#draft-model-status').textContent(), /Valid model/);
  await page.setViewportSize({width:1280, height:900});
};
