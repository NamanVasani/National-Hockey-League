# Security notes

## Review status — Oct 6, 2026

Both original source-review findings are now fixed: email-only OAuth merging and the
check-then-copy backup manifest race. The independent follow-up found no additional concrete
exploitable defects in the inspected paths and independently passed the security regressions,
including logout during provider exchange. The repository is untracked, so this was a current-source
review, not a conventional branch diff review. It covered authentication, sessions, OAuth,
request boundaries, private artifacts, backups and deployment configuration; it preceded the
new email-verification changes below and was not penetration testing, a real-provider login
test or a production-network audit.

Accounts use SQLite with unique emails, random salts and PBKDF2-SHA256 password hashes
(600,000 iterations). Session tokens are stored only as SHA-256 hashes. Passwords, raw
session tokens and provider secrets are never returned by account APIs. Google/Apple identities
use the verified provider subject, not email alone. Connecting an existing account requires an
explicit authenticated action and a still-valid original session after provider exchange.
OAuth state is server-stored, browser-bound, expires after ten minutes and can be consumed once.
Email signup alone does not verify email ownership; its email is not trusted to authorize social linking.
Google/Apple passwords are never collected. Private backups include account password hashes;
protect them as sensitive customer data and encrypt off-server copies before launch.

## Email-verification implementation

An additive SQLite migration preserves IDs and password hashes. Existing email accounts remain
unverified until ownership is confirmed. Verification is optional and does not block login or
authorize social merging. A verified provider email marks ownership only when it matches the
bound account email, not a different Apple relay address.

Verification secrets are random, stored only as SHA-256 hashes, expire after 30 minutes and are
consumed atomically once, including concurrent attempts. Resends invalidate previous tokens.
Links use URL fragments rather than server request URLs; the page removes the secret from
browser history. Visiting a link never confirms ownership: sign-in to the same account and an
explicit CSRF-protected POST are required. APIs never return pending tokens. Request/confirmation
and resend limits are included.

Mail uses certificate-checked SMTP SSL/STARTTLS or a fixed HTTPS Resend endpoint. HTTPS delivery
rejects redirects, bounds provider replies, validates acknowledgement and uses a hashed idempotency
key without returning credentials or raw tokens to the client. Delivery failure
removes only that attempt's pending token, never reports a successful send, and leaves ownership
unchanged. Both providers are unconfigured locally; isolated tests mock delivery, not a real inbox.
New verification regressions passed locally, but this code has not had an independent source
review or production penetration test.

The installed pandas, scikit-learn, joblib, Waitress, NumPy, SciPy, threadpoolctl,
python-dateutil, pytz and tzdata versions returned no matching advisories from the OSV API
on the review date. This does not rule out unknown vulnerabilities or runtime/OS issues.
The new preview runtime is Python 3.11.15. Its bundled pip/setuptools initially had advisories;
they were upgraded to patched pip 26.2 and setuptools 83.0.0 before activation. CI now includes
`audit_dependencies.py`, which checks every installed package and fails on advisories or scan errors.
Use supported, patched Python in production; do not deploy the old Python 3.9 preview runtime.
Basic semantic and concurrent isolated-request checks do not replace device/browser,
assistive-technology, public HTTPS or realistic production-load testing.

## Existing controls

- The updater permits HTTPS requests only to `api.nhle.com` and `api-web.nhle.com`.
- Network calls have a timeout, response-size limit, content-type check, JSON/schema validation,
  and bounded season inputs.
- Processed CSV files are written atomically so a failed refresh does not replace good data.
- The local web server binds only to loopback, validates the `Host` header, rate-limits API calls
  and authentication attempts by IP/email with bounded in-memory buckets,
  limits request bodies, requires exact JSON fields, validates dates and caches schedule requests.
- Browser responses use a restrictive CSP, MIME sniffing protection, referrer and permissions
  policies, cross-origin isolation headers, and `no-store` caching.
- Browser-rendered NHL values are inserted with `textContent`; upstream strings are never passed to
  `innerHTML`.
- The saved model has a SHA-256 companion file that is checked before `joblib.load`. This detects
  accidental or one-file tampering, but it is not a digital signature against an attacker who can
  rewrite both files.
- Dependencies are pinned and should be vulnerability-scanned again before every deployment.
- Never load a `.joblib` file from an upload, URL, email, or other untrusted source. Joblib uses
  Python pickle and loading a malicious artifact can execute code.
- NHL data needs no API key. Google/Apple OAuth requires private registered provider credentials.
  Do not add them to source files; local `.env`, private keys, SQLite journals and private
  data/model backups are ignored by Git. See `deploy/README.md` for registration instructions.
- Backups copy captured release-manifest bytes, validate active/previous release coverage and
  model checksums before publication, and restore only to a new empty destination. A real scratch
  recovery loaded both verified models and historical data; it does not replace off-server testing.
- The included HTTP server is for localhost only. Before a public launch, put the app behind a
  maintained production server and HTTPS reverse proxy, run as an unprivileged user/container,
  keep the same loopback origin restriction internally, add platform-level rate limiting and logs,
  automate vulnerability scans, back up model/data artifacts, and configure uptime/error alerts.
- Do not expose `--data-dir`, model paths, or model uploads as web parameters. If the model must be
  distributed across machines, use a signed artifact or a safer non-pickle interchange format.
