# Football motion correction

Only football uses `football-motion.js`; NHL and the other five sport renderers
are unchanged. The scene is a decisive shot on the existing grass pitch, with a white-kit
defender closing and sliding, and a blue-kit goalkeeper attempting a save.

The player uses photographic textures with continuous joint movement for the run-up,
arm swing, planted support leg, backswing, strike and follow-through. The ball remains
visible on the grass before contact; the boot reaches its near surface at
7.95 seconds. One continuous shot reaches the goal mouth at 9.15 seconds. The net
response and crowd effects begin only then, followed by the jump/turn and Siuuu pose.
Feet, small contact shadows and perspective scale locate players on the photographed
grass. The camera fits the full scene instead of cropping the ball or goal on phones.

This remains an AI-created photographic animation, not filmed match footage or a
full 3D simulation. The existing tribute disclosure remains visible. The opponent
sheet was generated using the built-in `image_gen` tool; its exact prompt is in
`football-v2-prompts.json`. Generated PNG alpha is preserved.

Run `node test_football_motion.js` for planted-foot, contact, trajectory, opponent,
viewport and playback checks. Browser appearance needs a separate visual check.
