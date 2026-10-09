'use strict';
// Offline browser-script regressions, not a substitute for real browser/device checks.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('web/verify-email.js', 'utf8').replace('\ninitializeVerification();\n', '\n');
async function check(status, account, hash = '') {
  const ids = ['verification-message', 'verification-account', 'verification-login', 'verification-confirm', 'verification-resend'];
  const elements = Object.fromEntries(ids.map(id => ['#' + id, {hidden: true, textContent: '', events: {},
    button: {disabled: false}, querySelector() { return this.button; }, addEventListener(name, callback) { this.events[name] = callback; }}]));
  const requests = [];
  const history = [];
  const context = {URLSearchParams, console, document: {querySelector: selector => elements[selector]},
    window: {location: {hash}, history: {replaceState: (...args) => history.push(args)}},
    fetch: async (path, options) => {
      requests.push({path, options});
      const result = path === '/api/account' ? account : {email_verified: true};
      return {status: path === '/api/account' ? status : 200,
        ok: path !== '/api/account' || status === 200, json: async () => result};
    }};
  vm.createContext(context);
  vm.runInContext(source, context);
  await context.initializeVerification();
  assert.equal(history[0][2], '/verify-email');
  assert.equal(requests.length, 1, 'Reading a link must not confirm ownership');
  assert.equal(requests[0].path, '/api/account', 'No token in GET URL');
  if (status === 401) {
    assert.equal(elements['#verification-login'].hidden, false);
    assert.equal(elements['#verification-confirm'].hidden, true);
    assert.match(elements['#verification-login'].href, /^\/login\?next=\/verify-email/);
  } else if (account.email_verified) {
    assert.equal(elements['#verification-confirm'].hidden, true);
    assert.equal(elements['#verification-resend'].hidden, true);
  } else if (hash) {
    assert.equal(elements['#verification-confirm'].hidden, false);
    elements['#verification-confirm'].events.submit({preventDefault() {}});
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(requests[1].path, '/api/auth/verification/confirm');
    assert.equal(JSON.parse(requests[1].options.body).token, new URLSearchParams(hash.slice(1)).get('token'));
    assert.equal(elements['#verification-confirm'].hidden, true);
  } else {
    assert.equal(elements['#verification-resend'].hidden, !account.verification_available);
    if (!account.verification_available) assert.match(elements['#verification-message'].textContent, /not configured/);
  }
}
(async () => {
  await check(401, {}, '#token=private-test-token');
  await check(200, {email: 'verified@example.test', email_verified: true, verification_available: true});
  await check(200, {email: 'pending@example.test', email_verified: false, verification_available: true}, '#token=private-test-token');
  await check(200, {email: 'pending@example.test', email_verified: false, verification_available: false});
  await check(200, {email: 'pending@example.test', email_verified: false, verification_available: true});
  console.log('Verification UI: explicit confirmation, no token GET leakage, sign-in handoff and unavailable delivery: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
