// Ghostty on a Mac runs shaders through Metal, which counts y from the TOP of the window (measured
// 2026-10-24). Scene maths here is written with y going up, so flip it; the browser preview sets FLIP_Y 0.
#ifndef FLIP_Y
#define FLIP_Y 1
#endif
vec2 sceneUV(vec2 fragCoord) { vec2 uv = fragCoord / iResolution.xy; return FLIP_Y == 1 ? vec2(uv.x, 1.0 - uv.y) : uv; }
// Random numbers without sin(): Ghostty compiles shaders with Metal's fast maths, where sin() of a large
// number is so rough that a sin-based hash gives the same value everywhere (Digital Rain drew nothing).
float hash(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * 0.1031); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.x + p3.y) * p3.z); }
vec2 hash22(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973)); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.xx + p3.yz) * p3.zy); }
// Ghostty's clock counts up from when the window opened, for hours; keep it small so the maths stays precise
float clock() { return mod(iTime, 3600.0); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
float fbm(vec2 p) { float v = 0.0, a = 0.5; for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.03 + 17.0; a *= 0.5; } return v; }
// 1 where the pixel is the theme's background (BG, written in for each theme), 0 on text: effects go behind the words
float behind(vec3 c) { return 1.0 - smoothstep(0.035, 0.16, distance(c, BG)); }
