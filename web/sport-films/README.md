# Dashboard sports films

Reviewed films and matching posters replace the existing animation only on their own
sport's dashboard. Other pages and NHL retain their existing behavior. The video player
uses native controls, honors reduced motion, and pauses offscreen and in background tabs.

Each installed film uses `<sport>.mp4` and `<sport>.jpg`. Supported sports are football,
basketball, tennis, volleyball and rugby. Install both files together after checking the
rendered action, duration, dimensions and poster. Missing pairs keep the existing scene.
The local server and Caddy serve only these explicitly named assets, with byte ranges
supported for MP4 seeking.

The football clip was generated with HeyGen Video 1, ID
`4a67b4171804433bb67477dc5d513741`. Although 2K was requested, the downloaded source
is 1344 × 768 with a 6.666-second container duration. The dashboard copy is a six-second,
3840 × 2160 upscale, with a small central crop to 16:9 and its blank opening removed.
It is not native 4K and upscaling does not restore missing source detail. The original
and generation provenance are retained privately under `data/operations/cinematics/`.

The football finish now has a local ball-only correction starting at 4.35 seconds.
The ball enters the goal below the crossbar at 5.25 seconds and drops inside the net.
The original athlete, camera, stadium, run-up and kick are retained. Thirty decoded
frames were checked, and pixels outside the ball repair were compared against the
original footage. The previous dashboard file is retained privately as
`football-before-goal-fix.mp4`. Video URLs include a file version so refreshes load
the corrected finish instead of a cached copy.

The remaining four films are pending. HeyGen exhausted its free-video allowance.
An official public Wan2.1 demo failed to start a render, and LTX-2.5 refused the requested
GPU duration under its free limit. The official LTX Video Fast demo generated two
5.9-second basketball candidates at 1024 × 576, but both failed visual review because
of branding and synthetic appearance. Neither was installed. Free tennis, volleyball
and rugby attempts returned terminal errors without a clip. Detailed attempt records
are private under `data/operations/cinematics/free-generation-attempts.json`.
Their existing scenes stay active. The budget remains ₹0: no credits, subscription,
paid trial, account or billing settings were purchased or changed.
