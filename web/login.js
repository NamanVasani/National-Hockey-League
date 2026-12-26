'use strict';

const $ = (selector) => document.querySelector(selector);
let mode = 'login';
const verificationReturn = new URLSearchParams(window.location.search).get('next') === '/verify-email';
function afterSignIn(destination = '/') {
  window.location.assign(verificationReturn ? '/verify-email' + window.location.hash : destination);
}

const error = new URLSearchParams(window.location.search).get('error');
if (error) $('#auth-message').textContent = error;

for (const provider of ['google', 'apple']) {
  $(`#${provider}-login`).addEventListener('click', async (event) => {
    event.preventDefault();
    try {
      const response = await fetch('/api/auth/providers');
      if (!response.ok) throw new Error('Sign-in is temporarily unavailable.');
      const status = await response.json();
      if (!status[provider]) {
        $('#auth-message').textContent = `${provider === 'google' ? 'Google' : 'Apple'} sign-in is currently unavailable. Please use email sign-in.`;
        return;
      }
      window.location.assign(`/api/auth/${provider}`);
    } catch (error) {
      $('#auth-message').textContent = error.message;
    }
  });
}

// Only offer what works: hide sign-in buttons that are not set up, and say so before a click when a
// password reset email cannot be sent. If this check fails, everything stays visible as before.
(async () => {
  try {
    const response = await fetch('/api/auth/providers');
    if (!response.ok) return;
    const status = await response.json();
    for (const provider of ['google', 'apple']) $(`#${provider}-login`).hidden = !status[provider];
    if ($('#social-block')) $('#social-block').hidden = !status.google && !status.apple;
    if (status.password_reset === false && $('#forgot-link')) {
      $('#forgot-link').hidden = true;
      $('#forgot-note').hidden = false;
    }
  } catch (_error) { /* keep the page as it is */ }
})();

function setMode(next) {
  mode = next;
  const signup = mode === 'signup';
  document.title = signup ? 'Create account — IceEdge' : 'Access IceEdge — NHL Live Intelligence';
  $('#auth-title').textContent = signup ? 'Create your account' : 'Welcome to the arena';
  $('#auth-caption').textContent = signup ? 'Join IceEdge in seconds' : 'Sign in to your account';
  $('#auth-submit').textContent = signup ? 'Create account' : 'Sign in';
  if ($('#auth-switch-text')) $('#auth-switch-text').textContent = signup ? 'Already have an account?' : 'New to IceEdge?';
  $('#auth-toggle').textContent = signup ? 'Sign in' : 'Create an account';
  $('#auth-password').autocomplete = signup ? 'new-password' : 'current-password';
  if ($('#password-rule')) $('#password-rule').hidden = !signup;
  if ($('#auth-row')) $('#auth-row').classList.toggle('is-signup', signup);
  $('#auth-password').placeholder = signup ? 'For example Hockey@24' : 'Your password';
  $('#auth-message').textContent = '';
}
$('#auth-toggle').addEventListener('click', () => setMode(mode === 'login' ? 'signup' : 'login'));
if (/\/signup\/?$/.test(window.location.pathname || '')) setMode('signup');

const eye = $('#password-toggle');
if (eye) eye.addEventListener('click', () => {
  const show = $('#auth-password').type === 'password';
  $('#auth-password').type = show ? 'text' : 'password';
  eye.setAttribute('aria-pressed', String(show));
  eye.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
});

$('#auth-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = $('#auth-submit');
  button.disabled = true;
  $('#auth-message').textContent = mode === 'signup' ? 'Creating your account…' : 'Opening live center…';
  try {
    const response = await fetch(`/api/auth/${mode}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({email: $('#auth-email').value.trim(), password: $('#auth-password').value,
        remember: $('#auth-remember') ? $('#auth-remember').checked !== false : true}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Authentication failed.');
    afterSignIn(payload.redirect || '/');
  } catch (error) {
    $('#auth-message').textContent = error.message;
    button.disabled = false;
  }
});
