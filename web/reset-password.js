'use strict';
const select = selector => document.querySelector(selector);
const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
window.history.replaceState(null, '', '/reset-password');
const requestForm = select('#recovery-request');
const confirmForm = select('#recovery-confirm');
const message = select('#recovery-message');
requestForm.hidden = Boolean(token);
confirmForm.hidden = !token;
select('#recovery-again').hidden = !token;
if (token) message.textContent = 'Choose a password with at least 8 characters, a capital letter, a number and a symbol like @. Submitting will sign out all previous sessions.';
// Without email delivery a link can never arrive, so say that instead of showing the form.
if (!token) (async () => {
  try {
    const response = await fetch('/api/auth/providers');
    if (!response.ok || (await response.json()).password_reset !== false) return;
    requestForm.hidden = true;
    select('#recovery-intro').textContent = 'Password reset is not available yet, because IceEdge cannot send emails. If you know your password, you can still sign in.';
  } catch (_error) { /* keep the form */ }
})();
let busy = false;
async function submit(path, payload) {
  if (busy) return;
  busy = true;
  const buttons = [requestForm, confirmForm].map(form => form.querySelector('button'));
  buttons.forEach(button => { button.disabled = true; });
  message.textContent = 'Please wait…';
  try {
    const response = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Password recovery could not be completed.');
    message.textContent = result.message;
    if (path.endsWith('confirm')) {
      confirmForm.hidden = true;
      select('#recovery-password').value = '';
      select('#recovery-repeat').value = '';
    }
  } catch (error) { message.textContent = error.message; }
  finally { busy = false; buttons.forEach(button => { button.disabled = false; }); }
}
requestForm.addEventListener('submit', event => {
  event.preventDefault();
  submit('/api/auth/recovery/request', {email: select('#recovery-email').value});
});
confirmForm.addEventListener('submit', event => {
  event.preventDefault();
  const password = select('#recovery-password').value;
  if (password !== select('#recovery-repeat').value) { message.textContent = 'The passwords must match.'; return; }
  submit('/api/auth/recovery/confirm', {token, password});
});
