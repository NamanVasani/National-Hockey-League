'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/reset-password.js', 'utf8');
async function check(token) {
  const ids = ['recovery-request', 'recovery-confirm', 'recovery-message', 'recovery-again', 'recovery-email', 'recovery-password', 'recovery-repeat'];
  const elements = Object.fromEntries(ids.map(id => ['#' + id, {value: '', hidden: false, textContent: '', events: {},
    button: {disabled: false}, querySelector() { return this.button; }, addEventListener(event, action) { this.events[event] = action; }}]));
  const requests = [], history = [];
  const context = {URLSearchParams, document: {querySelector: selector => elements[selector]},
    window: {location: {hash: token ? '#token=' + token : ''}, history: {replaceState: (...args) => history.push(args)}},
    fetch: async (path, options) => {
      requests.push({path, body: JSON.parse(options.body), method: options.method});
      return {ok: true, json: async () => ({message: 'Completed'})};
    }};
  vm.createContext(context); vm.runInContext(source, context);
  assert.equal(history[0][2], '/reset-password');
  assert.equal(requests.length, 0, 'Opening a link must never reset a password');
  assert.equal(elements['#recovery-request'].hidden, Boolean(token));
  assert.equal(elements['#recovery-confirm'].hidden, !token);
  if (token) {
    elements['#recovery-password'].value = 'new-test-password';
    elements['#recovery-repeat'].value = 'different-password';
    elements['#recovery-confirm'].events.submit({preventDefault() {}});
    assert.equal(requests.length, 0);
    assert.match(elements['#recovery-message'].textContent, /must match/);
    elements['#recovery-repeat'].value = 'new-test-password';
    elements['#recovery-confirm'].events.submit({preventDefault() {}});
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(requests[0], {path: '/api/auth/recovery/confirm', method: 'POST', body: {token, password: 'new-test-password'}});
    assert.equal(elements['#recovery-confirm'].hidden, true);
    assert.equal(elements['#recovery-password'].value, '');
  } else {
    elements['#recovery-email'].value = 'user@example.test';
    elements['#recovery-request'].events.submit({preventDefault() {}});
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(requests[0], {path: '/api/auth/recovery/request', method: 'POST', body: {email: 'user@example.test'}});
  }
}
(async () => { await check('private-test-token'); await check(''); console.log('Password recovery UI: explicit POST, matching passwords, secret removed from history: OK'); })().catch(error => { console.error(error); process.exitCode = 1; });
