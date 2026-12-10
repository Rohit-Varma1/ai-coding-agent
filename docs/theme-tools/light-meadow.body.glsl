// a speed rounded so it repeats exactly once an hour: the clock wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// the lamps' colours, none of them gold or orange: hot pink -> violet -> cobalt -> ice cyan
vec3 neon(float x) {
  x = fract(x) * 4.0;
  vec3 c0 = vec3(1.00, 0.14, 0.56), c1 = vec3(0.60, 0.22, 1.00), c2 = vec3(0.14, 0.40, 1.00), c3 = vec3(0.06, 0.86, 0.98);
  float f = fract(x); f = f * f * (3.0 - 2.0 * f);
  if (x < 1.0) return mix(c0, c1, f);
  if (x < 2.0) return mix(c1, c2, f);
  if (x < 3.0) return mix(c2, c3, f);
  return mix(c3, c0, f);
}
// Rolling hills at night, planted with thousands of small lamps on stems. The land repeats every 32 units the way
// the camera walks (640 units an hour: 20 times round), so the hour's wrap is unseen.
const float CS = 0.5, PER = 64.0, KZ = 0.19634954, STEM = 0.22;
float PXL;                 // the width of one pixel at distance 1
float hill(vec2 p) {
  return 1.9 * sin(p.x * 0.085 + 0.6) * sin(p.y * KZ + 1.0) + 0.7 * sin(p.x * 0.21 + p.y * KZ * 2.0 + 2.0) + 0.25 * sin(p.x * 0.5 - p.y * KZ * 3.0);
}
// where the lamps are planted: most of the land, with dark paths wandering through
float dens(vec2 p) {
  return smoothstep(-0.20, 0.25, sin(p.x * 0.35 + 1.3 * sin(p.y * KZ * 2.0)) * sin(p.y * KZ * 3.0 + 0.8 * sin(p.x * 0.27)) + 0.50);
}
// colour washes slowly over the field in broad waves
float hueAt(vec2 p, float t) {
  return 0.62 + 0.30 * sin(p.x * 0.11 + p.y * KZ + t * W(0.020)) + 0.22 * sin(p.x * 0.23 - p.y * KZ * 2.0 - t * W(0.031));
}
// noise that repeats every `per` cells in y: the grass must be the same when the walk comes round again
float pnoise(vec2 p, float per) {
  vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  float y0 = mod(i.y, per), y1 = mod(i.y + 1.0, per);
  return mix(mix(hash(vec2(i.x, y0)), hash(vec2(i.x + 1.0, y0)), f.x), mix(hash(vec2(i.x, y1)), hash(vec2(i.x + 1.0, y1)), f.x), f.y);
}
float stars(vec2 q) {
  vec2 g = floor(q), f = fract(q), o = hash22(g);
  return smoothstep(0.08, 0.0, length(f - 0.15 - 0.7 * o)) * step(0.70, hash(g + 7.0)) * (0.3 + 0.7 * o.x);
}
vec3 skyCol(vec3 rd, float t) {
  float up = max(rd.y, 0.0), az = atan(rd.x, rd.z);
  vec3 c = vec3(0.003, 0.005, 0.014) + vec3(0.012, 0.022, 0.060) * exp(-up * 3.0);
  // the field's own light in the low haze, pink one way and cyan another
  c += mix(vec3(0.30, 0.05, 0.20), vec3(0.03, 0.17, 0.26), 0.5 + 0.5 * sin(az * 1.5 + t * W(0.020))) * exp(-up * 8.0) * 0.80;
  // stars, thicker along a faint band across the sky
  float band = exp(-pow((rd.y - 0.45 - 0.35 * rd.x) * 3.2, 2.0));
  vec2 q = vec2(az * 30.0, rd.y * 42.0);
  float tw = 0.75 + 0.25 * sin(t * W(1.3) + hash(floor(q)) * 40.0);
  c += vec3(0.75, 0.85, 1.0) * (stars(q) + band * stars(q * 1.9 + 11.0)) * 0.30 * tw * smoothstep(0.02, 0.25, up);
  c += mix(vec3(0.050, 0.018, 0.070), vec3(0.012, 0.045, 0.085), fbm(rd.xy * 3.0 + 7.0)) * band * (0.25 + 1.3 * fbm(rd.xy * 6.0 + 3.0)) * smoothstep(0.02, 0.3, up);
  return c;
}
vec3 scene(vec2 sp, float hz, float t) {
  vec3 ro;
  ro.xz = vec2(2.5 * sin(t * W(0.013)), t * 0.1777778);
  ro.y = 0.7 * hill(ro.xz) + 2.7;
  float yaw = 0.16 * sin(t * W(0.017));
  vec3 rd = normalize(vec3(sp.x, sp.y - hz, 1.0));       // the horizon sits above the middle of the window
  rd.xz = vec2(rd.x * cos(yaw) + rd.z * sin(yaw), rd.z * cos(yaw) - rd.x * sin(yaw));
  // walk the ray out over the hills (to the height of the lamps), then close in on where it meets them
  float ta = 0.0, tb = 1.5, tHit = -1.0;      // the camera is never nearer the ground than this
  for (int i = 0; i < 44; i++) {
    vec3 p = ro + rd * tb;
    if (p.y < hill(p.xz) + STEM) { tHit = tb; break; }
    if (rd.y > 0.0 && p.y > 3.2) break;
    ta = tb; tb *= 1.10;
  }
  vec3 haze = skyCol(normalize(vec3(rd.x, max(rd.y, 0.0), rd.z)), t);
  if (tHit < 0.0) return skyCol(rd, t) - vec3(0.053, 0.064, 0.170);
  for (int i = 0; i < 5; i++) {
    float tm = 0.5 * (ta + tb); vec3 p = ro + rd * tm;
    if (p.y < hill(p.xz) + STEM) tb = tm; else ta = tm;
  }
  tHit = tb;
  vec3 ps = ro + rd * tHit;
  // how much of the field one pixel takes in: far away and at a grazing angle, hundreds of lamps
  vec2 e = vec2(0.15, 0.0);
  vec2 grad = vec2(hill(ps.xz + e.xy) - hill(ps.xz - e.xy), hill(ps.xz + e.yx) - hill(ps.xz - e.yx)) / (2.0 * e.x);
  vec3 nrm = normalize(vec3(-grad.x, 1.0, -grad.y));
  float graze = 1.0 / max(dot(-rd, nrm), 0.05);
  float dn = dens(ps.xz), hu = hueAt(ps.xz, t);
  vec3 mean = neon(hu);
  // the grass, in the light of the lamps above it
  float gr = 0.55 + 0.9 * pnoise(ps.xz * 5.0, 160.0);
  vec3 col = vec3(0.003, 0.004, 0.010) + mean * dn * (0.052 * gr + 0.030 * exp(-(ps.y + 1.2) * 0.9));   // and a little mist in the hollows
  // the lamps near this spot, each a small bright head with a soft halo
  vec2 cell = floor(ps.xz / CS);
  float px = PXL * tHit, r1 = max(0.026, px * 0.8), k1 = 0.026 * 0.026 / (r1 * r1), r2 = max(0.12, px * 2.0);
  vec3 lamps = vec3(0.0);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
    vec2 c = cell + vec2(float(i), float(j));
    vec2 r = hash22(mod(c, PER) + 0.5);
    float rid = fract(r.x * 37.0 + r.y * 11.0);
    vec2 bp = (c + 0.5 + (r - 0.5) * 1.0) * CS;
    float on = smoothstep(0.0, 0.15, dn * 0.92 - rid);
    vec3 rel = vec3(bp.x, ps.y + dot(grad, bp - ps.xz) + STEM * (0.6 * r.y - 0.3), bp.y) - ro;
    vec3 dv = rel - rd * dot(rel, rd);
    float d2 = dot(dv, dv);
    float br = 0.55 + 0.45 * sin(bp.x * 0.4 + bp.y * KZ * 4.0 - t * W(0.35) + rid * 6.0);   // slow pulses crossing the field
    vec3 lc = neon(hu + 0.012 * dot(bp - ps.xz, vec2(1.0)) + 0.12 * (r.y - 0.5));
    float sz = 0.75 + 0.9 * r.x * r.x, ra = r1 * sz, rb = r2 * sz;
    lamps += (lc * (0.80 * exp(-d2 / (ra * ra)) * k1 + 0.105 * exp(-d2 / (rb * rb))) + vec3(0.9, 0.95, 1.0) * 0.45 * exp(-d2 / (ra * ra * 0.3)) * k1) * (0.30 + 0.70 * br) * (0.45 + 0.55 * r.y) * on;
  }
  // beyond where single lamps can be told apart, the field is a glowing carpet
  float far = smoothstep(5.0, 22.0, tHit);
  col += lamps * (1.0 - 0.6 * far) + mean * dn * 0.010 * min(graze, 14.0) * far;
  col = mix(haze, col, exp(-tHit * 0.016));
  col -= vec3(0.053, 0.064, 0.170);    // his Brightness lifts everything by the page colour: take it out so the unlit parts go dark
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  float sc = 1.15 / sqrt(iResolution.x * iResolution.y);
  PXL = sc;
  vec3 col = scene((uv - 0.5) * iResolution.xy * sc, 0.12 * iResolution.y * sc, clock());
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
