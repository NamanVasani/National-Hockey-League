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

$('#auth-toggle').addEventListener('click', () => {
  mode = mode === 'login' ? 'signup' : 'login';
  const signup = mode === 'signup';
  document.title = signup ? 'Create account — IceEdge' : 'Access IceEdge — NHL Live Intelligence';
  $('#auth-title').textContent = signup ? 'Join the live center' : 'Welcome back';
  $('#auth-caption').textContent = signup ? 'Create your IceEdge account in seconds.' : 'Sign in to enter the live center.';
  $('#auth-submit').firstChild.textContent = signup ? 'Create account ' : 'Sign in ';
  $('#auth-toggle').textContent = signup ? 'Already have an account? Sign in' : 'New to IceEdge? Create an account';
  $('#auth-password').autocomplete = signup ? 'new-password' : 'current-password';
  $('#auth-message').textContent = '';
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
      body: JSON.stringify({email: $('#auth-email').value.trim(), password: $('#auth-password').value}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Authentication failed.');
    afterSignIn(payload.redirect || '/');
  } catch (error) {
    $('#auth-message').textContent = error.message;
    button.disabled = false;
  }
});
