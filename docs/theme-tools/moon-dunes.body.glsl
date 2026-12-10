// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// smoother than the shared noise, so the dunes' flanks have no creases
float soft(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
// We glide round a ring 900 long (0.25 a second), so the hour ends where it began
const float RING = 143.2394;
// the height of the sand: big dunes with a sharp crest and a long windward slope, smaller ones riding on them
float dunes(vec2 p) {
  vec2 w = vec2(sin(p.y * 0.13 + 1.0) + 0.6 * sin(p.x * 0.071 + p.y * 0.05), sin(p.x * 0.11 + 4.0) + 0.6 * sin(p.y * 0.083 - p.x * 0.04));   // the wind bends the ridges
  float m = 2.0 * soft(p * 0.21 + 0.55 * w) - 1.0;
  float big = 1.0 - sqrt(m * m + 0.006);                                          // a ridge where the noise crosses its middle
  float small = 1.0 - abs(2.0 * soft(p * 0.55 + 9.0 + 0.3 * w) - 1.0);
  return big * big * 1.55 + small * small * 0.28;
}
vec3 sky(vec3 rd, float t, float mr) {
  float h = max(rd.y, 0.0);
  vec3 c = mix(vec3(0.95, 0.20, 0.58), vec3(0.34, 0.14, 0.80), smoothstep(0.0, 0.16, h)) * (0.30 - 0.17 * smoothstep(0.0, 0.2, h));
  c = mix(c, vec3(0.05, 0.05, 0.20), smoothstep(0.18, 0.75, h));
  c += vec3(0.20, 0.82, 0.92) * (smoothstep(0.060, 0.052, mr) * 0.46 + exp(-mr * mr / 0.006) * 0.26 + exp(-mr * mr / 0.09) * 0.11);   // a sea-green moon and its halo
  // stars, fewer toward the horizon
  vec2 sg = rd.xz / (rd.y + 0.35) * 26.0; vec2 id = floor(sg), sf = fract(sg) - 0.5;
  vec2 so = (hash22(id) - 0.5) * 0.7;
  float star = step(0.86, hash(id + 3.0)) * exp(-dot(sf - so, sf - so) / 0.003) * (0.55 + 0.45 * sin(t * W(0.9 * (0.5 + hash(id + 5.0))) + hash(id) * 40.0));
  return c + vec3(0.78, 0.86, 1.0) * star * 0.55 * smoothstep(0.05, 0.4, h);
}
vec3 scene(vec2 sp, vec2 hx, float t) {
  float th = t * 0.0017453293;                                     // once round the ring an hour
  vec3 out3 = vec3(cos(th), 0.0, sin(th)), fwd = vec3(-sin(th), 0.0, cos(th)), up = vec3(0.0, 1.0, 0.0);
  vec2 at = out3.xz * RING;
  vec3 ro = vec3(at.x, 3.7 + 0.25 * dunes(at), at.y);                           // floating a little above the crests
  vec3 f = normalize(fwd + out3 * (-0.10 + 0.06 * sin(t * W(0.031))) - up * 0.26);
  vec3 r = normalize(cross(f, up)), u = cross(r, f);
  vec3 rd = normalize(f * 1.05 + r * sp.x + u * sp.y);
  // the low pink sun has just set ahead and to the left; the moon stands high to the right. Both stay put in our view
  vec3 dusk = normalize(f * 0.42 - r * 0.88 + up * 0.20), moonDir = normalize(f * 1.05 + r * (0.42 * hx.x) + u * (0.60 * hx.y + 0.2 * hx.y));
  float dist = 0.0, was = 0.0, hgt = 0.0; bool hit = false;
  if (rd.y < 0.03) for (int i = 0; i < 64; i++) {                  // a ray going up never meets the sand: we fly above every crest
    vec3 p = ro + rd * dist;
    hgt = p.y - dunes(p.xz);
    if (hgt < 0.0) { hit = true; break; }
    was = dist;
    dist += min(hgt * 0.30, 1.4) + 0.01 + 0.008 * dist;
    if (dist > 60.0) break;
  }
  if (hit) for (int i = 0; i < 6; i++) {                             // close in on the exact spot, or the far slopes show steps
    float mid = 0.5 * (was + dist); vec3 p = ro + rd * mid;
    if (p.y - dunes(p.xz) < 0.0) dist = mid; else was = mid;
  }
  vec3 col = sky(rd, t, length(sp - vec2(0.42 * hx.x, 0.80 * hx.y)));
  if (hit || rd.y < -0.01) {                                        // a ray that ran out of steps low down is far sand, not sky
    if (!hit) dist = max(dist, 40.0);
    vec3 p = ro + rd * dist;
    float e = 0.02 + 0.004 * dist;
    float h0 = dunes(p.xz);
    vec3 n = normalize(vec3(h0 - dunes(p.xz + vec2(e, 0.0)), e, h0 - dunes(p.xz + vec2(0.0, e))));
    // fine wind ripples across the sand, only near enough to see
    float rip = sin(dot(p.xz, vec2(0.80, 0.60)) * 26.0 + 3.0 * soft(p.xz * 1.3)) * exp(-dist * 0.16);
    n = normalize(n + vec3(0.8, 0.0, 0.6) * rip * 0.035);
    float dl = max(dot(n, dusk), 0.0), ml = max(dot(n, moonDir), 0.0);
    // is this slope in a dune's shadow from the dusk? a few steps toward the light
    float sh = 1.0;
    for (int j = 1; j <= 5; j++) { vec3 q = p + dusk * float(j) * 0.55; sh = min(sh, clamp((q.y - dunes(q.xz)) * 2.2 + 0.25, 0.0, 1.0)); }
    vec3 sand = vec3(1.0, 0.22, 0.56) * pow(dl, 0.8) * sh * 0.56          // the dusk rakes the windward slopes pink
              + vec3(0.10, 0.60, 0.80) * (0.25 + 0.75 * ml) * 0.24                        // moonlight fills the rest sea green
              + vec3(0.14, 0.08, 0.40) * (0.5 + 0.5 * n.y) * 0.26;        // and the sky gives the shadows a violet floor
    // grains catching the light, near us
    vec2 gg = p.xz * 42.0; float gl = step(0.975, hash(floor(gg))) * exp(-dot(fract(gg) - 0.5, fract(gg) - 0.5) / 0.02) * (0.5 + 0.5 * sin(t * W(1.3) + hash(floor(gg) + 2.0) * 30.0));
    sand += vec3(1.0, 0.75, 0.92) * gl * dl * sh * 0.5 * exp(-dist * 0.22);
    float fog = 1.0 - exp(-dist * 0.03 - dist * dist * 0.0012);
    vec3 air = mix(vec3(0.34, 0.14, 0.70), vec3(0.92, 0.20, 0.58), pow(max(dot(rd, dusk), 0.0), 3.0)) * 0.22;
    col = mix(sand, air, fog);
  }
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  // the same view on a tall phone and a wide Mac window: sized by the window's area, not one side
  vec2 hx = 0.5 * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.2;
  vec2 sp = (uv - 0.5) * 2.0 * hx;
  sp.y += 0.2 * hx.y;                                                          // the horizon sits above the middle
  vec3 col = scene(sp, hx, clock()) - vec3(0.085, 0.085, 0.08);   // may go below zero: darker than the ground behind it
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;   // a grain too fine to see, so the soft light doesn't show steps
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
