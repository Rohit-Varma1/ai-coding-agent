// a speed rounded so it repeats exactly once an hour: the clock wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// floodlight colours without gold or orange: hot pink -> violet -> cobalt -> ice cyan -> sea green
vec3 neon(float x) {
  x = fract(x) * 5.0;
  vec3 c0 = vec3(1.00, 0.14, 0.56), c1 = vec3(0.62, 0.22, 1.00), c2 = vec3(0.14, 0.42, 1.00), c3 = vec3(0.06, 0.86, 0.98), c4 = vec3(0.06, 0.92, 0.62);
  float f = fract(x); f = f * f * (3.0 - 2.0 * f);
  if (x < 1.0) return mix(c0, c1, f);
  if (x < 2.0) return mix(c1, c2, f);
  if (x < 3.0) return mix(c2, c3, f);
  if (x < 4.0) return mix(c3, c4, f);
  return mix(c4, c0, f);
}
// noise that repeats every `per` cells in y, so falling water can scroll for an hour and come back to where it began
float pnoise(vec2 p, float per) {
  vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  float y0 = mod(i.y, per), y1 = mod(i.y + 1.0, per);
  return mix(mix(hash(vec2(i.x, y0)), hash(vec2(i.x + 1.0, y0)), f.x), mix(hash(vec2(i.x, y1)), hash(vec2(i.x + 1.0, y1)), f.x), f.y);
}
float pfbm(vec2 p, float per) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * pnoise(p, per); p = p * 2.0 + vec2(17.0, 0.0); per *= 2.0; a *= 0.5; }
  return v;
}
// The falls pour down the inside of a horseshoe cliff: a cylinder of radius R, its rim at about HR, a pool at y = 0.
const float R = 7.0, HR = 9.0;
float rimH(float th) { return HR + 0.45 * sin(th * 3.0 + 1.0) + 0.25 * sin(th * 7.0 + 0.5); }
// the lamps at the foot of the falls: each stretch of the wall has its own colour, all changing slowly
vec3 flood(float th, float y, float t) {
  float h = 0.9 * noise(vec2(th * 2.1 + 3.0, 0.5)) + 0.35 * sin(th * 0.9 + 0.6) + 0.018 * y;
  return neon(h + t / 3600.0 * 5.0 + 0.05 * sin(t * W(0.04) + th * 2.0));
}
// the cliff where the ray meets it: th is the angle round the horseshoe, y the height
vec3 wall(float th, float y, float t) {
  float arc = th * R, hr = rimH(th);
  float s = sqrt(clamp((hr - y) / hr, 0.0, 1.0));       // how long the water has been falling
  vec3 L = flood(th, y, t);
  float inten = 0.26 + 0.74 * exp(-y * 0.20);
  float n1 = pfbm(vec2(arc * 2.2, s * 6.0 - t * 0.4444444), 8.0);
  float n2 = pfbm(vec2(arc * 6.5 + 31.0, s * 14.0 - t * 0.72), 16.0);
  float n3 = pnoise(vec2(arc * 17.0 + 9.0, s * 9.0 - t * 0.9), 8.0);     // thin bright threads of falling water
  float wb = 0.74 * pow(n1, 1.4) + 0.52 * n2 * n2 + 0.42 * pow(n3, 5.0) * (0.4 + n1);
  wb = mix(0.34, wb, smoothstep(0.0, 0.14, s)) * mix(0.60, 1.15, s);
  vec3 water = L * wb * inten * 0.52 + vec3(0.70, 0.90, 1.00) * (pow(wb, 3.0) * 0.20 * inten + 0.02 * wb);
  float rk = fbm(vec2(arc * 1.3, y * 1.1));
  vec3 rock = L * (0.010 + 0.085 * pow(fbm(vec2(arc * 0.9 + 3.0, y * 3.4)), 2.0) * rk) * inten + vec3(0.004, 0.006, 0.012) * rk;
  float wm = smoothstep(-0.15, 0.25, sin(th * 2.3 + 0.4) + 0.6 * sin(th * 5.1 + 2.0) + 0.55 + 0.3 * (rk - 0.5));
  vec3 c = mix(rock, water, wm);
  // spray: billows climbing from the foot of the falls, holding the lamps' light
  float mist = exp(-y * 0.40) * (0.20 + 1.25 * pfbm(vec2(arc * 0.32 + 5.0, y * 0.45 - t * 0.1), 4.0));
  vec3 Lm = flood(th + 0.35, y + 6.0, t);
  c = mix(c, Lm * 0.30 + vec3(0.015, 0.020, 0.035), clamp(mist, 0.0, 1.0) * 0.88);
  return c;
}
float stars(vec2 q) {
  vec2 g = floor(q), f = fract(q), o = hash22(g);
  return smoothstep(0.07, 0.0, length(f - 0.15 - 0.7 * o)) * step(0.72, hash(g + 7.0)) * (0.4 + 0.6 * o.x);
}
// what a ray sees above the pool: the cliff, or the night sky over its rim
vec3 look(vec3 ro, vec3 rd, float t) {
  float a = dot(rd.xz, rd.xz), b = dot(ro.xz, rd.xz), c = dot(ro.xz, ro.xz) - R * R;
  float tc = (-b + sqrt(max(b * b - a * c, 0.0))) / a;
  vec3 p = ro + rd * tc;
  float th = atan(p.x, p.z), hr = rimH(th);
  if (p.y < hr) return wall(th, p.y, t);
  float up = max(rd.y, 0.0);
  vec3 sky = vec3(0.004, 0.008, 0.022) + vec3(0.010, 0.022, 0.050) * exp(-up * 2.5);
  sky += vec3(0.75, 0.85, 1.0) * stars(vec2(atan(rd.x, rd.z) * 26.0, rd.y * 30.0)) * 0.22 * smoothstep(0.0, 1.2, p.y - hr);
  // spray drifting up over the rim, still lit
  sky += flood(th + 0.35, 12.0, t) * exp(-(p.y - hr) * 0.75) * 0.07 * (0.5 + pfbm(vec2(th * R * 0.3 + 5.0, p.y * 0.45 - t * 0.1), 4.0));
  // the lip where the water turns over, catching the light
  sky += vec3(0.5, 0.8, 1.0) * exp(-(p.y - hr) * 26.0) * 0.10;
  return sky;
}
vec3 scene(vec2 sp, float t) {
  vec3 ro = vec3(1.1 * sin(t * W(0.03)), 1.0 + 0.15 * sin(t * W(0.045)), -5.0);
  vec3 ta = vec3(0.4 * sin(t * W(0.021) + 1.0), 4.0, 7.0);
  vec3 fwd = normalize(ta - ro), right = normalize(cross(vec3(0.0, 1.0, 0.0), fwd)), up = cross(fwd, right);
  vec3 rd = normalize(fwd + right * sp.x + up * sp.y);
  vec3 col;
  float tp = rd.y < -1e-4 ? -ro.y / rd.y : 1e9;
  vec3 pp = ro + rd * tp;
  if (dot(pp.xz, pp.xz) < R * R) {
    // the pool: it mirrors the lit falls, broken by slow ripples, with foam where the water lands
    float edge = R - length(pp.xz);
    vec2 rip = vec2(sin(pp.x * 3.1 + t * W(0.7)) + sin(pp.z * 4.3 - t * W(0.9) + pp.x * 1.7),
                    sin(pp.z * 2.7 + t * W(0.8)) + sin(pp.x * 3.9 + pp.z * 2.1 - t * W(1.1))) * (0.012 + 0.03 * exp(-edge * 0.5));
    vec3 n = normalize(vec3(rip.x, 1.0, rip.y));
    vec3 r = reflect(rd, n); r.y = abs(r.y) + 0.02;
    float fres = 0.30 + 0.70 * pow(1.0 - max(dot(-rd, n), 0.0), 3.0);
    col = look(pp, normalize(r), t) * fres + vec3(0.003, 0.008, 0.016);
    float th = atan(pp.x, pp.z);
    float foam = exp(-edge * 0.9) * (0.25 + 0.9 * pfbm(vec2(th * R * 1.3, edge * 1.6 + t * 0.2), 8.0));
    col = mix(col, flood(th + 0.35, 6.0, t) * 0.24 + vec3(0.04, 0.05, 0.07), clamp(foam, 0.0, 1.0) * 0.9);
  } else {
    col = look(ro, rd, t);
  }
  col -= vec3(0.045, 0.072, 0.145);    // his Brightness lifts everything by the page colour: take it out so the unlit parts go dark
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  // the height of the view is fixed (pool to sky); a wide window sees more of the horseshoe to each side
  vec2 sp = (uv - 0.5) * vec2(iResolution.x / iResolution.y, 1.0) * 1.12;
  vec3 col = scene(sp, clock());
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
