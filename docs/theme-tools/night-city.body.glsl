// a speed rounded so it repeats exactly once an hour: the clock wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// The city repeats every 64 blocks each way; in an hour the camera flies exactly (128, 256) blocks, so the wrap is unseen.
const float PER = 64.0;
const vec2 DIR = vec2(0.4472136, 0.8944272);   // flight direction (1, 2): the street grid is seen on the diagonal
const vec2 PERP = vec2(-0.8944272, 0.4472136);
const float FOG = 0.080;
// neon without gold or orange: hot pink -> violet -> cobalt -> ice cyan
vec3 neon(float x) {
  x = fract(x) * 4.0;
  vec3 c0 = vec3(1.00, 0.16, 0.58), c1 = vec3(0.62, 0.24, 1.00), c2 = vec3(0.16, 0.42, 1.00), c3 = vec3(0.08, 0.86, 0.98);
  float f = fract(x); f = f * f * (3.0 - 2.0 * f);
  if (x < 1.0) return mix(c0, c1, f);
  if (x < 2.0) return mix(c1, c2, f);
  if (x < 3.0) return mix(c2, c3, f);
  return mix(c3, c0, f);
}
// districts: slow changes over the city, repeating every 64 blocks: x = how tall it is built, y = how violet its light
vec2 district(vec2 c) {
  vec2 a = c * (6.2831853 / PER);
  return 0.5 + 0.5 * vec2(sin(a.x * 3.0 + a.y * 2.0 + 0.8), sin(a.y * 4.0 - a.x + 4.0));
}
// the colour of the light at street level: pink quarters, cyan quarters, violet here and there
vec3 streetCol(vec2 dz) {
  vec3 c1 = mix(vec3(1.00, 0.08, 0.50), vec3(0.02, 0.78, 0.95), smoothstep(0.40, 0.60, dz.x));
  return mix(c1, vec3(0.42, 0.20, 1.00), 0.30 * dz.y);
}
// a block's building: height, kind (0 ordinary, 1 a great tower, 2 an open plaza), and two more random numbers for it
float bheight(vec2 c, out float kind, out vec2 rr, out vec2 dd) {
  rr = hash22(mod(c, PER) + 0.5);
  dd = district(c);
  float r = rr.x, r2 = rr.y, dz = 0.5 * (dd.x + dd.y);
  float h = 0.35 + 1.2 * r * r + 2.6 * dz * dz * (0.30 + 0.70 * r);
  kind = 0.0;
  if (r2 > 0.935) { h = 5.0 + 3.8 * r; kind = 1.0; }
  if (r2 < 0.06) { h = 0.05; kind = 2.0; }
  // nothing tall in the camera's lane
  float lane = abs(dot(c + 0.5, PERP));
  float cap = mix(3.3, 40.0, smoothstep(1.1, 2.2, lane));
  if (h > cap) { h = cap; kind = 0.0; }
  return h;
}
bool box(vec3 ro, vec3 rd, vec3 ird, vec3 bmin, vec3 bmax, out float tN, out vec3 n) {
  vec3 t0 = (bmin - ro) * ird, t1 = (bmax - ro) * ird;
  vec3 tmin = min(t0, t1), tmax = max(t0, t1);
  tN = max(max(tmin.x, tmin.y), tmin.z);
  float tF = min(min(tmax.x, tmax.y), tmax.z);
  n = -sign(rd) * step(tmin.yzx, tmin.xyz) * step(tmin.zxy, tmin.xyz);
  return tN < tF && tF > 0.0;
}
vec3 skyCol(vec3 rd, float t) {
  float up = max(rd.y, 0.0);
  vec3 c = vec3(0.002, 0.004, 0.012);
  float az = 0.5 + 0.5 * sin(atan(rd.x, rd.z) * 2.0 + 0.6);   // the horizon glows pink one way, cyan another
  c += mix(vec3(0.32, 0.04, 0.19), vec3(0.02, 0.15, 0.24), smoothstep(0.25, 0.75, az)) * exp(-up * 11.0);
  c += vec3(0.006, 0.016, 0.050) * exp(-up * 2.6);
  // a low cloud deck, lit from below
  vec2 q = rd.xz / (up + 0.22) * 1.3 + 0.7 * vec2(sin(t * W(0.008)), cos(t * W(0.008)));
  float cl = smoothstep(0.42, 0.85, fbm(q));
  c += mix(vec3(0.12, 0.03, 0.11), vec3(0.02, 0.08, 0.14), smoothstep(0.25, 0.75, az)) * cl * smoothstep(0.02, 0.30, up) * exp(-up * 1.4);
  return c;
}
vec3 scene(vec2 sp, float t) {
  float s = t / 3600.0 * 128.0 * 2.2360680;
  vec3 ro = vec3(DIR.x * s, 4.7, DIR.y * s);
  ro.xz += PERP * 0.45 * sin(t * W(0.05));
  ro.y += 0.2 * sin(t * W(0.037));
  float yaw = 0.34 + 0.16 * sin(t * W(0.021));
  vec2 fd = vec2(DIR.x * cos(yaw) + DIR.y * sin(yaw), DIR.y * cos(yaw) - DIR.x * sin(yaw));
  vec3 fwd = normalize(vec3(fd.x, -0.33, fd.y));
  vec3 right = normalize(cross(vec3(0.0, 1.0, 0.0), fwd));
  vec3 up = cross(fwd, right);
  vec3 rd = normalize(fwd + right * sp.x + up * sp.y);
  rd.xz += step(abs(rd.xz), vec2(1e-4)) * 2e-4;
  vec3 ird = 1.0 / rd;

  vec2 cell = floor(ro.xz), stp = sign(rd.xz);
  vec2 tMax = (cell + max(stp, 0.0) - ro.xz) * ird.xz, tDelta = abs(ird.xz);
  float tPrev = 0.0, tHit = -1.0, hHit = 0.0, kHit = 0.0, mHit = 0.0, topHit = 0.0;
  vec3 nHit = vec3(0.0, 1.0, 0.0), glow = vec3(0.0);
  vec2 cHit = cell;
  vec2 rHit = vec2(0.0), dHit = vec2(0.5);
  for (int i = 0; i < 40; i++) {
    float tNext = min(tMax.x, tMax.y);
    float y0 = ro.y + rd.y * tPrev, y1 = ro.y + rd.y * tNext;
    float kind; vec2 rr, dd; float h = bheight(cell, kind, rr, dd);
    // the light of the streets hanging in the haze between the buildings
    float ym = max(0.5 * (y0 + y1), 0.0);
    if (ym < 4.5) glow += streetCol(dd) * exp(-ym * 1.05 - tPrev * FOG) * (tNext - tPrev);
    if (min(y0, y1) < h) {
      float m = 0.09 + 0.11 * fract(rr.x * 17.3) - 0.05 * kind;
      bool crown = kind == 1.0 || fract(rr.y * 31.7) > 0.5;
      float h1 = crown ? h * (kind == 1.0 ? 0.78 : 0.70) : h;
      float tN; vec3 n;
      vec3 lo = vec3(cell.x + m, 0.0, cell.y + m), hi = vec3(cell.x + 1.0 - m, h1, cell.y + 1.0 - m);
      if (box(ro, rd, ird, lo, hi, tN, n)) { tHit = tN; nHit = n; cHit = cell; rHit = rr; dHit = dd; hHit = h; kHit = kind; mHit = m; topHit = h1; break; }
      if (crown) {
        float m2 = m + 0.12;
        lo = vec3(cell.x + m2, 0.0, cell.y + m2); hi = vec3(cell.x + 1.0 - m2, h, cell.y + 1.0 - m2);
        if (box(ro, rd, ird, lo, hi, tN, n)) { tHit = tN; nHit = n; cHit = cell; rHit = rr; dHit = dd; hHit = h; kHit = kind; mHit = m2; topHit = h; break; }
      }
    }
    if (y1 < 0.0) { tHit = -ro.y / rd.y; nHit = vec3(0.0, 1.0, 0.0); cHit = cell; dHit = dd; hHit = 0.0; kHit = 3.0; break; }
    if (rd.y > 0.0 && y1 > 9.0) break;
    if (tMax.x < tMax.y) { cell.x += stp.x; tMax.x += tDelta.x; } else { cell.y += stp.y; tMax.y += tDelta.y; }
    tPrev = tNext;
  }

  vec3 haze = skyCol(normalize(vec3(rd.x, max(rd.y, 0.0), rd.z)), t);
  vec3 col = haze;
  if (tHit > 0.0) {
    vec3 p = ro + rd * tHit;
    vec2 f = p.xz - cHit, cm = mod(cHit, PER);     // cm: the block's number within the repeating city
    vec3 sc = streetCol(dHit);
    float bid = fract(rHit.x * 43.1 + rHit.y * 7.7), near = 1.0 - smoothstep(7.0, 18.0, tHit);
    vec3 c = vec3(0.0);
    if (kHit == 3.0) {
      // the street: wet asphalt lit in the quarter's colour, and traffic as beads of light
      vec2 e = min(f, 1.0 - f);
      c = sc * (0.10 + 0.10 * exp(-min(e.x, e.y) / 0.05));
      float lz = step(e.x, e.y);                          // 1 on a street running along z
      float along = mix(p.x, p.z, lz), side = mix(f.y, f.x, lz), off = min(side, 1.0 - side);
      float dir = side < 0.5 ? 1.0 : -1.0, lane = mix(cm.y, cm.x, lz) + (side < 0.5 ? 0.0 : 0.5);
      float v = along * 2.0 + dir * t * 0.2844444 + hash(vec2(lane, lz)) * 7.0;
      float q = fract(v), on = step(0.55, hash(vec2(mod(floor(v), 128.0), lane * 2.0 + lz)));
      float bead = smoothstep(0.0, 0.12, q) * smoothstep(0.42, 0.12, q) * exp(-pow((off - 0.045) / 0.030, 2.0));
      c += mix(vec3(0.75, 0.90, 1.0), vec3(1.0, 0.25, 0.55), step(0.0, dir)) * bead * on * 0.42 * near;
    } else if (nHit.y > 0.5) {
      // a roof: dark, some edged in a neon line; a plaza is a pool of light
      vec2 e = min(f - mHit, 1.0 - mHit - f);
      float de = min(e.x, e.y);
      c = vec3(0.004, 0.005, 0.012) + sc * (0.008 + 0.05 * exp(-de / 0.05));
      if (bid < 0.34 && kHit != 2.0) {
        vec2 bq = f - 0.5 - (rHit - 0.5) * 0.3;
        c += mix(vec3(1.0, 0.20, 0.55), vec3(0.70, 0.92, 1.0), step(0.17, bid)) * exp(-dot(bq, bq) / 0.0022) * (0.30 + 0.25 * sin(t * W(1.4) + bid * 90.0)) * (0.35 + 0.65 * near);
      }
      if (kHit == 2.0) c = sc * (0.10 + 0.16 * exp(-dot(f - 0.5, f - 0.5) * 9.0));
      else if (bid > 0.62) c += neon(bid * 3.0 + 0.1) * exp(-de / 0.016) * 0.30 * (0.3 + 0.7 * near);
    } else {
      // a wall: dark glass, lit from the street below, with windows and now and then a sign
      float u = abs(nHit.x) > 0.5 ? f.y : f.x;
      float face = nHit.x > 0.5 ? 0.0 : nHit.x < -0.5 ? 1.0 : nHit.z > 0.5 ? 2.0 : 3.0;
      c = sc * exp(-p.y * 1.1) * 0.19 + vec3(0.003, 0.004, 0.010);
      c += vec3(0.04, 0.05, 0.13) * pow(1.0 - abs(dot(nHit, rd)), 3.0) * smoothstep(0.0, hHit, p.y) * 0.4;
      vec2 wg = vec2(u * 11.0, p.y * 12.0), wi = floor(wg), wf = fract(wg);
      float wr = hash(wi + cm * 13.7 + face * 5.3), frac = mix(0.12, 0.36, fract(rHit.y * 13.3));
      float wm = smoothstep(0.14, 0.24, wf.x) * smoothstep(0.86, 0.76, wf.x) * smoothstep(0.22, 0.34, wf.y) * smoothstep(0.84, 0.72, wf.y);
      float w = mix(frac * 0.40, step(1.0 - frac, wr) * wm, near);
      vec3 wc = mix(vec3(0.62, 0.90, 1.00), neon(bid * 2.0 + 0.55), step(0.4, fract(bid * 7.0)) * 0.85);
      wc = mix(wc, neon(wr * 9.0), 0.25);
      c += wc * w * (0.35 + 0.65 * fract(wr * 57.0)) * 0.34;
      if (kHit == 1.0) {
        // a great tower: lit edges, and a wall of slow moving colour high up
        float edge = exp(-min(u - mHit, 1.0 - mHit - u) / 0.012);
        c += neon(bid * 5.0) * edge * 0.26;
        float band = smoothstep(0.30, 0.36, p.y / hHit) * smoothstep(0.95, 0.90, p.y / hHit) * smoothstep(0.02, 0.06, min(u - mHit, 1.0 - mHit - u)) * (0.55 + 0.45 * step(0.5, mod(face + floor(bid * 4.0), 2.0)));
        float flow = 0.5 + 0.5 * sin(p.y * 1.3 + u * 3.0 + t * W(0.25) + bid * 20.0);
        float pk = step(0.5, fract(bid * 9.0));
        c += mix(mix(neon(0.0), neon(0.75), pk), mix(neon(0.22), neon(0.52), pk), flow) * band * (0.16 + 0.16 * flow);
      } else if (bid > 0.70 && hHit > 1.4 && mod(face + floor(rHit.x * 40.0), 2.0) < 0.5) {
        float sg = smoothstep(0.26, 0.29, u) * smoothstep(0.74, 0.71, u) * smoothstep(0.35, 0.38, p.y / topHit) * smoothstep(0.95, 0.92, p.y / topHit);
        c = mix(c, mix(neon(0.97 + 0.12 * rHit.x), neon(0.70 + 0.10 * rHit.x), step(0.5, fract(rHit.y * 9.0))) * (0.5 + 0.5 * smoothstep(0.3, 1.0, p.y / topHit)) * (0.34 + 0.08 * sin(p.y * 14.0 - t * W(0.6))), sg);
      }
    }
    float fogT = exp(-tHit * FOG);
    col = mix(mix(vec3(0.004, 0.010, 0.032), haze * 0.75, smoothstep(0.35, 0.95, 1.0 - fogT)), c, fogT);
  }
  col += glow * 0.050;
  // a few craft in the air lanes: a white-blue lamp and a pink one behind it, passing between the towers
  for (int k = 0; k < 5; k++) {
    float fk = float(k), dirk = mod(fk, 2.0) < 0.5 ? -1.0 : 1.0;
    float ahead = dirk * (17.5 - mod(t * (0.35 + 0.35 * mod(fk, 3.0)) + fk * 9.1, 35.0)) + 4.0;
    vec3 rel = vec3(0.0, 0.0, 0.0);
    rel.xz = DIR * ahead + PERP * (dirk * (1.2 + 1.1 * fk) - 0.45 * sin(t * W(0.05)));
    rel.y = -0.6 + 0.55 * fk - 0.2 * sin(t * W(0.037));
    float z = dot(rel, fwd);
    if (z < 0.6 || (tHit > 0.0 && tHit < z)) continue;
    vec2 d = sp - vec2(dot(rel, right), dot(rel, up)) / z;
    float fade = smoothstep(0.6, 2.5, z) * exp(-z * 0.06);
    col += (vec3(0.75, 0.92, 1.0) * exp(-dot(d, d) * z * z / 0.0016) + vec3(1.0, 0.2, 0.55) * 0.5 * exp(-dot(d, d) * z * z / 0.012)) * fade * 0.5;
  }
  col -= vec3(0.066, 0.060, 0.185);    // his Brightness lifts everything by the page colour (blue): take it out so the unlit parts go dark
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.15;
  vec3 col = scene(sp, clock());
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
