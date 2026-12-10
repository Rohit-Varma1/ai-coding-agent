// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// smooth quintic noise, creaseless for underwater caustics and sculpted limestone
float soft(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
// circular drift returning to exact start every 3600 s
vec2 drift(float speed, float seed, float t) {
  float w = 0.0017453293;
  float r = speed / w;
  return r * vec2(cos(seed + w * t), sin(seed + w * t));
}
// smooth interfering water wave height overhead (pure harmonics, zero creases)
float wave(vec2 p, float t) {
  return sin(p.x * 2.1 + p.y * 0.7 + t * W(0.46)) * 0.45
       + sin(p.x * 3.4 - p.y * 1.9 - t * W(0.37) + 1.3) * 0.30
       + sin(p.x * 5.2 + p.y * 3.1 + t * W(0.58) + 2.7) * 0.17
       + sin(p.x * 7.8 - p.y * 4.5 - t * W(0.71) + 4.1) * 0.08;
}
// crisp refracted caustic web (Voronoi-free smooth wave interference)
float causticNet(vec2 p, float t) {
  vec2 q = p * 2.4;
  float w1 = wave(q, t);
  float w2 = wave(q * 1.38 + vec2(1.7, -2.3) + 0.42 * vec2(w1, -w1), t);
  float r1 = 1.0 - abs(sin(q.x * 1.7 + w1 * 2.3 + t * W(0.16)));
  float r2 = 1.0 - abs(sin(q.y * 1.6 - q.x * 0.75 + w2 * 2.2 - t * W(0.13)));
  float r3 = 1.0 - abs(sin((q.x + q.y) * 1.95 + w2 * 2.0 + t * W(0.19)));
  return pow(max(0.0, r1 * 0.55 + r2 * 0.55 - 0.12), 4.5) * 0.85 + pow(max(0.0, r3), 7.0) * 0.50;
}
// Fan of delicate volumetric god-rays pouring down diagonally from the cenote opening overhead
vec3 godRays(vec2 sp, vec2 origin, float t, float phase, vec3 tint) {
  vec2 d = sp - origin;
  float dist = length(d);
  float ang = atan(d.x, -d.y); // 0 straight down
  float a = ang - 0.08 + 0.04 * sin(t * W(0.07) + phase);
  // overlapping dappled volumetric shafts using smooth angular interference
  float s1 = 0.5 + 0.5 * sin(a * 11.0 + sin(a * 3.7 + t * W(0.24) + phase) * 1.3 + t * W(0.17) + phase);
  float s2 = 0.5 + 0.5 * sin(a * 19.0 - sin(a * 5.1 - t * W(0.29) + phase) * 1.0 - t * W(0.21) + phase * 1.9);
  float s3 = 0.5 + 0.5 * sin(a * 31.0 + t * W(0.33) + phase * 2.7);
  float beam = pow(s1, 2.6) * 0.55 + pow(s1 * s2, 1.8) * 0.65 + pow(s2 * s3, 2.2) * 0.35;
  // Wide fan covering the whole cenote chamber (works on both phone and wide Mac)
  float cone = exp(-pow(a / (0.85 + 0.30 * smoothstep(0.1, 1.8, dist)), 2.0));
  float shimmer = 0.74 + 0.26 * sin(dist * 5.2 - t * W(0.48) + a * 5.0 + phase);
  float atten = exp(-dist * 0.68) * smoothstep(0.02, 0.24, dist);
  return tint * beam * cone * atten * shimmer;
}
// Rising silvery-mint bubbles catching the light shafts (hourly periodic vertical wrap)
vec3 bubbles(vec2 sp, float t, float density, float speedTurns, float seed, float lightMask) {
  float yShift = (t / 3600.0) * speedTurns;
  vec2 g = vec2(sp.x * density, sp.y * density - yShift);
  vec2 id = floor(g);
  vec2 f = fract(g);
  vec3 sum = vec3(0.0);
  for (int j = -1; j <= 1; j++) {
    for (int i = -1; i <= 1; i++) {
      vec2 cid = id + vec2(float(i), float(j));
      vec2 wid = vec2(cid.x, mod(cid.y, speedTurns));
      float k = hash(wid + seed);
      if (k < 0.72) continue;
      vec2 h = hash22(wid + seed + 13.7);
      float sway = 0.16 * sin(t * W(0.42 + 0.30 * h.x) + k * 40.0);
      vec2 pos = vec2(float(i), float(j)) + vec2(0.2 + 0.6 * h.x + sway, 0.2 + 0.6 * h.y);
      float rad = 0.026 + 0.052 * pow(h.y, 2.2);
      vec2 df = f - pos;
      float d = length(df);
      float rim = smoothstep(rad, rad * 0.55, d) * smoothstep(rad * 0.18, rad * 0.85, d);
      float glint = exp(-dot(df - vec2(-rad * 0.28, rad * 0.32), df - vec2(-rad * 0.28, rad * 0.32)) / (rad * rad * 0.15));
      float halo = exp(-d * d / (rad * rad * 5.5)) * 0.22;
      float pulse = 0.60 + 0.40 * sin(t * W(0.70) + k * 50.0);
      vec3 bc = mix(vec3(0.14, 0.94, 0.84), vec3(0.78, 1.0, 0.96), glint);
      sum += bc * (rim * 0.58 + glint * 1.25 + halo) * pulse * (0.20 + 0.95 * lightMask);
    }
  }
  return sum;
}
vec3 scene(vec2 sp, vec2 uv, float t) {
  float halfW = 0.5 * iResolution.x / sqrt(iResolution.x * iResolution.y) * 1.35;
  float halfH = 0.5 * iResolution.y / sqrt(iResolution.x * iResolution.y) * 1.35;
  vec2 openPos = vec2(0.08 * halfW + 0.04 * sin(t * W(0.05)), halfH + 0.22);
  vec3 col = vec3(0.0);

  // 1. Deep cenote water column: dark midnight sapphire below -> glowing emerald-teal overhead
  float upFade = smoothstep(-halfH, halfH, sp.y);
  col += mix(vec3(0.002, 0.012, 0.036), vec3(0.010, 0.088, 0.105), upFade * upFade) * 0.62;

  // 2. Overhead rippling Snell's window surface shimmer
  vec2 surfD = vec2((sp.x - openPos.x * 0.7) / max(halfW * 0.85, 0.45), (sp.y - halfH * 0.96) / 0.38);
  float surfWave = wave(sp * 3.5 + drift(0.05, 1.0, t), t);
  float snell = exp(-dot(surfD, surfD) / (0.85 + 0.12 * surfWave));
  float surfRipples = causticNet(vec2(sp.x * 1.4, sp.y * 2.2 + surfWave * 0.10), t);
  col += mix(vec3(0.03, 0.76, 0.64), vec3(0.36, 0.98, 0.94), snell) * snell * (0.24 + 0.22 * surfRipples);
  col += vec3(0.68, 1.0, 0.96) * pow(snell, 3.0) * (0.12 + 0.18 * surfRipples);

  // 3. Layered dappled volumetric god-rays fanning down across the whole water column
  vec3 rays = vec3(0.0);
  rays += godRays(sp, openPos, t, 0.0, vec3(0.04, 0.90, 0.68)) * 0.28;                       // lush jewel emerald
  rays += godRays(sp, openPos + vec2(-0.14, 0.08), t, 2.1, vec3(0.10, 0.84, 0.98)) * 0.24;   // crystalline aqua-cyan
  rays += godRays(sp, openPos + vec2(0.14, 0.04), t, 4.3, vec3(0.06, 0.56, 0.88)) * 0.16;    // deep sapphire-teal
  // subtle floating marine snow haze catching the shafts
  float haze = soft(sp * 2.8 + drift(0.03, 3.1, t)) * 0.65 + soft(sp * 6.0 + drift(0.045, 5.7, t)) * 0.35;
  rays *= 0.75 + 0.48 * haze;
  col += rays;

  // 4. Sculpted submerged limestone cavern arches framing left & right edges, laced with dancing caustics
  float sideRatio = abs(sp.x) / max(halfW, 0.4);
  float rockNoise = soft(vec2(sp.y * 2.6 + 3.0, sp.x * 2.1)) * 0.65
                  + soft(vec2(sp.y * 6.2 - 1.0, sp.x * 4.8)) * 0.35;
  float wallEdge = 0.66 + 0.18 * sin(sp.y * 2.2 + 0.6) + 0.16 * (rockNoise - 0.5) + 0.10 * upFade;
  float wallMask = smoothstep(wallEdge - 0.18, wallEdge + 0.12, sideRatio);
  if (wallMask > 0.001) {
    float rx = soft(vec2(sp.y * 2.6 + 3.0, (sp.x + 0.02) * 2.1)) - soft(vec2(sp.y * 2.6 + 3.0, (sp.x - 0.02) * 2.1));
    float ry = soft(vec2((sp.y + 0.02) * 2.6 + 3.0, sp.x * 2.1)) - soft(vec2((sp.y - 0.02) * 2.6 + 3.0, sp.x * 2.1));
    vec3 rn = normalize(vec3(-sign(sp.x) * 0.58 - rx * 8.0, 0.28 - ry * 8.0, 0.76));
    vec3 toLight = normalize(vec3(openPos - sp, 0.65));
    float ndl = max(dot(rn, toLight), 0.0);
    float cWeb = causticNet(sp * 1.4 + vec2(0.0, sp.y * 0.35), t);
    vec3 rockCol = vec3(0.004, 0.016, 0.024)
                 + vec3(0.04, 0.66, 0.54) * ndl * (0.12 + 0.52 * cWeb) * (0.28 + 0.72 * upFade)
                 + vec3(0.28, 0.98, 0.88) * pow(ndl, 2.8) * cWeb * 0.30;
    col = mix(col, rockCol, wallMask * 0.86);
  }

  // 5. Smooth deep submerged boulder glow near the bottom (no perspective singularity seam)
  float lowFade = smoothstep(-halfH * 0.25, -halfH * 1.05, sp.y);
  if (lowFade > 0.001) {
    float deepCaustic = causticNet(vec2(sp.x * 1.15, sp.y * 1.85) + drift(0.02, 7.0, t), t);
    col += vec3(0.05, 0.76, 0.64) * deepCaustic * lowFade * (1.0 - wallMask * 0.6) * 0.14;
  }

  // 6. Rising silvery-mint bubbles at two depths catching the god-rays
  float rayLum = clamp(dot(rays, vec3(0.3, 0.6, 0.3)) * 5.0 + snell * 0.8, 0.0, 1.5);
  col += bubbles(sp, t, 3.0, 150.0, 4.0, rayLum) * 0.23;
  col += bubbles(sp * 1.35 + vec2(0.4, 0.1), t, 5.2, 210.0, 19.0, rayLum) * 0.14;

  // 7. Deep abyssal contrast under Brightness 65% lift
  col -= vec3(0.088, 0.086, 0.082) * (1.0 - clamp(rayLum * 0.32 + snell * 0.50, 0.0, 0.70));
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.35;
  vec3 col = scene(sp, uv, clock());
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
