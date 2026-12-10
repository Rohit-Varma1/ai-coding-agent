// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// Smooth 3D sculptural wave sheet height & analytical slope (pure harmonics -> silky blown-glass, zero creases)
vec3 waveSheet(vec2 p, float t, float seed, float freq) {
  vec2 q = mat2(0.84, -0.54, 0.54, 0.84) * p * freq;
  float ph1 = q.x * 1.35 + 0.62 * sin(q.y * 1.10 + t * W(0.068) + seed) + t * W(0.078) + seed;
  float ph2 = q.x * 2.15 - q.y * 1.05 - t * W(0.056) + seed * 2.1;
  float ph3 = q.y * 1.75 + 0.42 * cos(q.x * 1.55 - t * W(0.072) + seed * 1.4) + t * W(0.050);
  float h = 0.54 * sin(ph1) + 0.29 * sin(ph2) + 0.17 * sin(ph3);
  float dhx = 0.54 * cos(ph1) * 1.35 + 0.29 * cos(ph2) * 2.15 - 0.17 * cos(ph3) * 0.42 * 1.55 * sin(q.x * 1.55 - t * W(0.072) + seed * 1.4);
  float dhy = 0.54 * cos(ph1) * 0.62 * 1.10 * cos(q.y * 1.10 + t * W(0.068) + seed) - 0.29 * cos(ph2) * 1.05 + 0.17 * cos(ph3) * 1.75;
  return vec3(h, dhx, dhy);
}
// One translucent blown-glass / velvet-silk 3D fold layer with crisp Fresnel rim, dark obsidian body & pearlescent edge
vec4 glassVeil(vec2 sp, float t, float yOffset, float seed, float freq, vec3 coreCol, vec3 rimCol, vec3 underCol, float depthFade) {
  vec2 p = sp - vec2(0.0, yOffset);
  vec3 w = waveSheet(p, t, seed, freq);
  float diag = p.y * 0.84 - p.x * 0.36;
  float d = diag - w.x * 0.28;
  // Sculpted tight ribbon profile: rich translucent belly + razor-sharp luminous glass rim + deep dark shadow beside it
  float thick = 0.145 + 0.055 * sin(p.x * 2.0 - t * W(0.10) + seed * 3.0);
  vec3 n = normalize(vec3(-w.y * 0.55, -d / max(thick, 0.06) * 1.35 - w.z * 0.40, 1.0));
  vec3 view = vec3(0.0, 0.0, 1.0);
  vec3 L1 = normalize(vec3(-0.55 + 0.22 * sin(t * W(0.07) + seed), 0.74, 0.56));
  vec3 L2 = normalize(vec3(0.60, -0.52 + 0.18 * cos(t * W(0.06) + seed), 0.50));

  float body = exp(-pow(d / thick, 2.0));
  // Sharp pearlescent blown-glass fold edge on the upper crest
  float upperEdge = exp(-pow((d - thick * 0.62) / (thick * 0.16), 2.0));
  float lowerEdge = exp(-pow((d + thick * 0.65) / (thick * 0.22), 2.0));
  float fresnel = pow(1.0 - max(dot(n, view), 0.0), 3.2);

  float diff1 = max(dot(n, L1), 0.0);
  float diff2 = max(dot(n, L2), 0.0);
  float spec = pow(max(dot(reflect(-L1, n), view), 0.0), 36.0) * 0.72
             + pow(max(dot(reflect(-L1, n), view), 0.0), 9.0) * 0.18;

  vec3 c = coreCol * body * (0.10 + 0.42 * pow(diff1, 1.4))
         + underCol * (body * 0.12 + lowerEdge * 0.28) * (0.35 + 0.65 * diff2)
         + rimCol * (upperEdge * 0.46 + fresnel * body * 0.34)
         + vec3(1.00, 0.88, 0.95) * spec * (0.22 * body + 0.68 * upperEdge);

  // Alpha-like occlusion so foreground dark obsidian folds softly shade what's behind them (creating true 3D depth)
  float occ = smoothstep(thick * 1.35, 0.0, abs(d)) * 0.52;
  return vec4(c * depthFade, occ);
}
vec3 scene(vec2 sp, float t) {
  vec3 col = vec3(0.0);

  // Deep velvety obsidian-wine studio ground
  float bgGrad = smoothstep(-0.90, 0.90, sp.y * 0.7 - sp.x * 0.3);
  col += mix(vec3(0.006, 0.004, 0.022), vec3(0.024, 0.004, 0.016), bgGrad) * 0.50;

  // 4 sculpted 3D translucent glass/silk veils composited back-to-front with dark obsidian shadow occlusion
  vec4 v1 = glassVeil(sp, t,  0.54, 0.5, 0.94,
                      vec3(0.46, 0.06, 0.56), vec3(0.38, 0.52, 1.00), vec3(0.10, 0.22, 0.80), 0.56);
  vec4 v2 = glassVeil(sp, t,  0.16, 2.7, 1.10,
                      vec3(0.84, 0.06, 0.32), vec3(1.00, 0.38, 0.74), vec3(0.32, 0.12, 0.84), 0.64);
  vec4 v3 = glassVeil(sp, t, -0.22, 5.4, 1.02,
                      vec3(0.96, 0.08, 0.38), vec3(1.00, 0.62, 0.84), vec3(0.16, 0.34, 0.96), 0.68);
  vec4 v4 = glassVeil(sp, t, -0.60, 8.2, 0.90,
                      vec3(0.74, 0.06, 0.42), vec3(0.76, 0.42, 1.00), vec3(0.14, 0.26, 0.82), 0.58);

  col = col * (1.0 - v1.a) + v1.rgb;
  col = col * (1.0 - v2.a) + v2.rgb;
  col = col * (1.0 - v3.a) + v3.rgb;
  col = col * (1.0 - v4.a) + v4.rgb;

  // Deep obsidian valleys under Brightness 65% lift (unlit hollows go velvety black, highlights stay jewel-vivid)
  float lum = dot(col, vec3(0.25, 0.55, 0.20));
  col -= vec3(0.088, 0.085, 0.082) * (1.0 - smoothstep(0.08, 0.40, lum) * 0.42);
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.28;
  vec3 col = scene(sp, clock());
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
