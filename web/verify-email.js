'use strict';
const select = selector => document.querySelector(selector);
const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
// Keep the email secret out of server URLs, history and subsequent navigation.
window.history.replaceState(null, '', '/verify-email');
const message = select('#verification-message');
const confirmForm = select('#verification-confirm');
const resendForm = select('#verification-resend');
let busy = false;

async function submit(path, payload) {
  if (busy) return;
  busy = true;
  const buttons = [confirmForm, resendForm].map(form => form.querySelector('button'));
  buttons.forEach(button => { button.disabled = true; });
  message.textContent = 'Please wait…';
  try {
    const response = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Verification could not be completed.');
    message.textContent = result.message || 'Your email address is verified.';
    if (result.email_verified) { confirmForm.hidden = true; resendForm.hidden = true; }
  } catch (error) {
    message.textContent = error.message;
  } finally {
    busy = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}
confirmForm.addEventListener('submit', event => { event.preventDefault(); submit('/api/auth/verification/confirm', {token}); });
resendForm.addEventListener('submit', event => { event.preventDefault(); submit('/api/auth/verification/request', {}); });

async function initializeVerification() {
  try {
    const response = await fetch('/api/account');
    if (response.status === 401) {
      select('#verification-account').textContent = 'Sign in to the account you created before confirming its email.';
      const login = select('#verification-login');
      login.hidden = false;
      login.href = '/login?next=/verify-email' + (token ? '#token=' + encodeURIComponent(token) : '');
      return;
    }
    const account = await response.json();
    if (!response.ok) throw new Error(account.error || 'Your account could not be checked.');
    select('#verification-account').textContent = account.email;
    if (account.email_verified) { message.textContent = 'Your email address is already verified.'; return; }
    confirmForm.hidden = !token;
    resendForm.hidden = !account.verification_available;
    if (!token && !account.verification_available) message.textContent = 'Email delivery is not configured yet. Your account is unchanged.';
  } catch (error) { message.textContent = error.message; }
}
initializeVerification();
