# IceEdge design: copy this

Chosen by Naman: **light = Sand & Navy**, **dark = Graphite Ice**. One website, with a light/dark switch.

## Files in this folder
- `index.html`: open it to see every screen of both themes.
- `dark-graphite-ice/`: the layout to build (data desk). Pages: `desktop-*` (1440 wide), `app-*` (phone app, 390), `web-*` (phone browser, 390).
- `light-sand-navy/`: shows the light colours (its layout is the older one; use only its colours).
- `design-tokens.json`: exact colours, font, corner radius and spacing.
- `assets/`: hero video (`iceedge-cinematic.mp4` + poster) and the small motion (`motion2.css`, `motion2.js`).

## Rules for whoever builds it
1. Use the **Graphite Ice layout for both themes**. Light mode = same layout with Sand & Navy colours from `design-tokens.json`.
2. Keep every module, its data and wording exactly as the live app; only the arrangement and looks change.
3. Small details are required:
   - rings fill only to their value (58% = 58% of the circle)
   - half-circle accuracy gauge with the 52% "always pick home" marker
   - win bars sized to the real split, in team colours
   - W/L/OT form pills, sparkline, soft-pulsing LIVE badge
   - tabular numbers, today highlighted in the date strip
   - empty and loading states, tooltips
4. Motion should feel human: rings sweep in with easing, numbers count up, bars grow, cards lift on hover. No constant-speed or robotic movement. The hero is the real side-view ice video (muted, loops, Pause button). Respect "reduced motion" by showing the poster.
5. Text must pass WCAG AA contrast in both themes.
6. The hero video shows NHL branding: check the licence before going public.
