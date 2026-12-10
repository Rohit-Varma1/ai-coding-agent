// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// vivid jewel-neon spectrum without gold, orange or brown: hot rose -> orchid -> violet -> cobalt -> ice cyan -> sea emerald
vec3 neonHue(float x) {
  x = fract(x) * 5.0;
  vec3 c0 = vec3(1.00, 0.14, 0.54); // hot rose-magenta
  vec3 c1 = vec3(0.64, 0.20, 1.00); // royal violet
  vec3 c2 = vec3(0.14, 0.44, 1.00); // electric cobalt
  vec3 c3 = vec3(0.06, 0.88, 0.96); // ice cyan
  vec3 c4 = vec3(0.06, 0.92, 0.66); // luminous emerald
  float f = fract(x); f = f * f * (3.0 - 2.0 * f);
  if (x < 1.0) return mix(c0, c1, f);
  if (x < 2.0) return mix(c1, c2, f);
  if (x < 3.0) return mix(c2, c3, f);
  if (x < 4.0) return mix(c3, c4, f);
  return mix(c4, c0, f);
}
// rounded architectural portal frame distance (squircle / chamfered archway)
float portalDist(vec2 p, vec2 b, float r) {
  vec2 q = abs(p) - b + r;
  return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}
// gentle 3D curving corridor path, periodic in z (period = 120 units) so hourly travel wraps seamlessly
vec2 pathAt(float z) {
  float a = z * 0.0523598776; // 2*pi / 120
  return vec2(0.42 * sin(a * 2.0) + 0.18 * cos(a * 3.0 + 0.7),
              0.28 * cos(a * 2.0 + 0.5) + 0.14 * sin(a * 3.0 - 0.4));
}
vec3 scene(vec2 sp, float t) {
  // Calm hypnotic glide: exactly 360 units (3 full path periods, 200 portals of spacing 1.8) per 3600s -> 0.10 u/s
  float travel = (t / 3600.0) * 360.0;
  float spacing = 1.8;
  vec2 camXY = pathAt(travel);
  vec2 aheadXY = pathAt(travel + 4.8);
  vec2 sway = vec2(0.06 * sin(t * W(0.07)), 0.05 * cos(t * W(0.06) + 1.0));
  vec3 ro = vec3(camXY + sway, travel);
  vec3 fwd = normalize(vec3((aheadXY - camXY) * 0.78, 4.8));
  vec3 up0 = vec3(0.05 * sin(t * W(0.05)), 1.0, 0.0);
  vec3 right = normalize(cross(fwd, up0));
  vec3 up = cross(right, fwd);
  // Wider architectural lens (0.86) so outer neon portals sweep right past the screen corners on BOTH phone and Mac
  vec3 rd = normalize(fwd * 0.86 + right * sp.x + up * sp.y);

  vec3 col = vec3(0.0);
  // Soft distant core glow at the vanishing point
  float centerR = length(sp);
  vec3 vanishTint = neonHue((t / 3600.0) * 18.0 + 0.25);
  col += vanishTint * exp(-centerR * centerR / 0.12) * 0.065;

  // Analytical 3D perspective portal layers: 20 receding luminous neon frames + obsidian reflections
  float baseIdx = floor(travel / spacing);
  float colShift = (t / 3600.0) * 20.0; // exact integer cycles per hour

  for (int i = 0; i <= 19; i++) {
    float idx = baseIdx + float(i);
    float zPlane = idx * spacing;
    float dz = zPlane - ro.z;
    if (dz <= 0.15 || rd.z <= 0.01) continue;
    float rayT = dz / rd.z;
    vec2 hitXY = ro.xy + rd.xy * rayT;
    vec2 p = hitXY - pathAt(zPlane);

    // Gentle twist along depth: 200 portals per hour -> 2*pi * 4 / 200 = 0.125663706 rad/portal -> exact wrap
    float twist = 0.22 * sin(idx * 0.125663706 + t * W(0.05));
    float cs = cos(twist), sn = sin(twist);
    vec2 rp = mat2(cs, -sn, sn, cs) * p;

    // Frame dimensions breathe subtly (200 portals -> 2*pi * 10 / 200 = 0.314159265 -> exact wrap)
    float breath = 1.0 + 0.07 * sin(idx * 0.314159265 - t * W(0.14));
    vec2 frameSize = vec2(1.18, 1.18) * breath;
    float sd = portalDist(rp, frameSize, 0.30 * breath);
    float d = abs(sd);

    float nearFade = smoothstep(0.18, 1.35, dz);
    float farFade = exp(-dz * 0.078);
    float fade = nearFade * farFade;

    // Vivid color progression across consecutive rings (200 portals * 0.09 = 18.0 integer cycles -> exact wrap)
    vec3 ringCol = neonHue(idx * 0.09 - colShift);
    float tubeW = 0.016 + 0.0020 * dz;
    float core = exp(-pow(d / tubeW, 2.0));
    float halo = exp(-pow(d / (0.13 + 0.015 * dz), 2.0));
    vec3 tubeGlow = mix(ringCol, vec3(0.96, 0.95, 1.0), 0.56) * core * 0.52 + ringCol * halo * 0.22;

    // Travelling pulse of light gliding round each portal's perimeter (exact 200-portal integer wrap)
    float ang = atan(rp.y, rp.x);
    float runner = pow(0.5 + 0.5 * sin(ang * 2.0 - t * W(0.32) + idx * 0.62831853), 3.6);
    tubeGlow *= 0.72 + 0.52 * runner;

    // Kusama-style corner star orbs suspended along the mirror chamber
    vec2 cornerP = abs(rp) - frameSize * 0.74;
    float cd = length(cornerP);
    float orb = exp(-cd * cd / (0.0014 + 0.00022 * dz)) * 0.58 + exp(-cd * cd / (0.016 + 0.0018 * dz)) * 0.14;
    vec3 orbCol = neonHue(idx * 0.09 - colShift + 0.34);

    // Rich mirror reflections streaking outward across the 4 obsidian glass walls (fills corners on phone & Mac)
    float outMask = smoothstep(-0.02, 0.08, sd);
    float reflX = exp(-pow(abs(rp.x) / (0.52 + 0.05 * dz), 2.0));
    float reflY = exp(-pow(abs(rp.y) / (0.52 + 0.05 * dz), 2.0));
    float mirrorGlow = outMask * exp(-d * 1.15) * (0.28 + 0.72 * max(reflX, reflY)) * 0.16;

    col += (tubeGlow + orbCol * orb + ringCol * mirrorGlow) * fade;
  }

  // Polished dark obsidian chamber walls with perspective light rails reaching the viewport edges
  vec2 absRd = abs(rd.xy / max(rd.z, 0.12));
  float wallDist = max(absRd.x, absRd.y);
  float glassRim = smoothstep(0.32, 1.15, wallDist);
  // Perspective depth coordinate along the outer mirror walls (integer wraps per 3600s: 360 * 0.5 = 180, 360 * 0.05 = 18)
  float wallZ = 2.0 / max(wallDist, 0.22) + travel;
  float rail = exp(-pow(abs(fract(wallZ * 0.5) - 0.5) / 0.08, 2.0));
  float diagRail = exp(-pow(abs(absRd.x - absRd.y) / 0.08, 2.0)) * glassRim;
  vec3 wallTint = neonHue(wallZ * 0.05 - colShift);
  col += wallTint * (glassRim * (0.045 + 0.14 * rail) + diagRail * 0.085) * exp(-0.85 / max(wallDist, 0.25) * 0.35);

  // Deep obsidian black under Brightness 65% lift
  col -= vec3(0.085, 0.085, 0.080);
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
