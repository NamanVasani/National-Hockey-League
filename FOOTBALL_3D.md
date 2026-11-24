# Football human movement and pitch

Football dashboard only; NHL and other sports retain their current scenes. The 24-second story and kick/ball/goalkeeper timing stay connected.

The five athletes use Quaternius Universal Base Characters with a continuous skinned human mesh, a 65-bone humanoid skeleton, hair, opaque football kits and independent skeleton instances. Authored idle, walk and jog clips blend with travel speed; clip phase follows distance travelled. The kick adds weight transfer, hip/chest rotation, counterbalancing arms and a recovery step. Knees compress at takeoff and landing. The goalkeeper blends out of the crouch into an asymmetric dive. Skeletal IK keeps the supporting boot planted and the strike connected to the ball.

Kit boundaries are shaded in the original mesh coordinates for smooth hems, with a subtle fabric weave that fades at a distance. Sock cuffs close the ankle gaps, hair sits above the scalp and each athlete has matching hair and eyebrows. Skin normal strength and stadium lighting are softer. These are animated 3D humans, not filmed players or a photorealistic likeness.

The pitch uses ambientCG Grass 005 color, OpenGL normal and roughness maps, tiled every two metres. A transparent overlay supplies subtle mowing stripes, irregular variation, goalmouth wear and 12 cm painted markings. Low specular intensity keeps the turf dry. Sparse triangular grass blades have been removed. The camera is zoomed in by 12%, retaining a framing margin for the ball and goal across six viewport shapes. Players cast soft shadows on the grass.

## Sources and serving

- Character and compatible animations: https://quaternius.com/packs/universalbasecharacters.html and https://quaternius.com/packs/universalanimationlibrary.html (CC0). Original archive checksums and processing notes: web/football-assets/source.json. Included license: web/football-assets/LICENSE.txt.
- Three.js r180, GLTFLoader, BufferGeometryUtils and SkeletonUtils: official mrdoob/three.js r180, MIT. Only relative import paths changed.
- Turf: https://ambientcg.com/view?id=Grass005 by Lennart Demes, CC0 1.0. The three 1K JPEG maps are unmodified; archive and file checksums are recorded in web/football-assets/source.json. License: https://docs.ambientcg.com/license/.
- Textures stay on the same origin; no blob/data permissions or remote runtime services are required. Assets use explicit allowlists in app.py and deploy/Caddyfile. Asset cache version: turf-human-3.

## Verification

Run node test_football_motion.js for the human mesh/skeleton, independent actors, authored arm/pelvis motion, 2,881 geometry frames, chest/arm counterbalance, joint continuity, recovery step, landing compression, kit shader, boot contact, supporting-foot placement, shot timing, goalkeeper clearance, six zoomed camera shapes, turf map settings/checksums and bootstrap failure handling. The Node-only asset loader omits texture decoding; it uses the same GLB geometry, skeleton and clips served to browsers.

Safari/WebGL close-up review covers the windup, dive, kit, hair and shoe connections. Geometry checks cannot guarantee subjective realism or smooth playback on every device.
