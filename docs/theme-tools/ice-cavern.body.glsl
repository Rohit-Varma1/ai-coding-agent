// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
float hash3(vec3 p) { p = fract(p * 0.1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
float noise3(vec3 p) {
  vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash3(i), hash3(i + vec3(1.0, 0.0, 0.0)), f.x), mix(hash3(i + vec3(0.0, 1.0, 0.0)), hash3(i + vec3(1.0, 1.0, 0.0)), f.x), f.y),
             mix(mix(hash3(i + vec3(0.0, 0.0, 1.0)), hash3(i + vec3(1.0, 0.0, 1.0)), f.x), mix(hash3(i + vec3(0.0, 1.0, 1.0)), hash3(i + vec3(1.0, 1.0, 1.0)), f.x), f.y), f.z);
}
// The tunnel runs round a ring 126 long, so a slow glide (0.035 a second) comes back to its start after exactly an hour
const float RING = 20.0535;
// how far into the open air a point is (below zero: inside the ice). The passage widens into rooms and narrows again
float cave(vec3 p) {
  vec2 c = vec2(length(p.xz) - RING, p.y);
  float room = noise3(p * 0.42);
  float d = 1.2 + 1.0 * (room - 0.5) - length(c * vec2(1.0, 0.82));
  return d + 0.42 * (noise3(p * 1.25 + 7.0) - 0.5);
}
// the melt-scallops on the ice, too small to matter to the shape: only the light sees them
float scallop(vec3 p) { float a = abs(noise3(p * 3.4) - 0.5), b = abs(noise3(p * 7.9 + 3.0) - 0.5); return a * 1.3 + b * 0.5; }   // creased, like melted ice
vec3 scene(vec2 sp, float t) {
  float th = t * 0.0017453293;                                     // once round the ring an hour
  vec3 out3 = vec3(cos(th), 0.0, sin(th)), fwd = vec3(-sin(th), 0.0, cos(th)), up = vec3(0.0, 1.0, 0.0);
  vec3 ro = out3 * RING + up * (0.08 * sin(t * W(0.11)));
  // the head turns a little, slowly: toward the inside of the bend, and up and down
  float yaw = -0.16 + 0.10 * sin(t * W(0.037)), pitch = 0.05 * sin(t * W(0.029) + 1.0);
  vec3 f = normalize(fwd + out3 * yaw + up * pitch);
  vec3 r = normalize(cross(f, up)), u = cross(r, f);
  vec3 rd = normalize(f * 0.92 + r * sp.x + u * sp.y);
  float d = 0.0, dist = 0.0;
  for (int i = 0; i < 38; i++) {
    d = cave(ro + rd * dist);
    if (d < 0.003 * dist) break;
    dist += d * 0.8 + 0.004;
    if (dist > 16.0) break;
  }
  vec3 p = ro + rd * dist;
  vec2 e = vec2(0.012 + 0.003 * dist, 0.0);
  float bump = 0.16 / (1.0 + 0.12 * dist);
  vec2 k = vec2(1.0, -1.0);                                         // four samples round the spot give the slope
  vec3 n = normalize(k.xyy * (cave(p + k.xyy * e.x) + bump * scallop(p + k.xyy * e.x)) + k.yyx * (cave(p + k.yyx * e.x) + bump * scallop(p + k.yyx * e.x))
                   + k.yxy * (cave(p + k.yxy * e.x) + bump * scallop(p + k.yxy * e.x)) + k.xxx * (cave(p + k.xxx * e.x) + bump * scallop(p + k.xxx * e.x)));   // points into the air
  vec3 po = normalize(vec3(p.x, 0.0, p.z));                         // outward from the ring's middle, at this spot
  // daylight comes through the ice from above and from the outside of the bend: thin ice glows, thick ice stays deep blue
  vec3 sun = normalize(po * 0.55 + up * 0.83);
  float facing = clamp(dot(-n, sun) * 0.5 + 0.5, 0.0, 1.0);
  float thin = noise3(p * 0.7 + 11.0) * 0.65 + noise3(p * 2.3 + 2.0) * 0.35;
  float glow = pow(facing, 1.6) * smoothstep(0.38, 0.72, thin);
  vec3 col = vec3(0.004, 0.02, 0.09) * facing + mix(vec3(0.02, 0.20, 0.70), vec3(0.08, 0.80, 0.92), glow) * glow * 0.34;
  // further on, round the bend, the cave opens to cold daylight: it lights the walls that face it and wets their edges
  float ah = th + 0.48;
  vec3 dayAt = vec3(cos(ah), 0.0, sin(ah)) * RING + up * 0.25;
  vec3 ld = dayAt - p; float ll = length(ld); ld /= ll;
  float fall = 1.0 / (1.0 + 0.10 * ll * ll);
  col += vec3(0.20, 0.85, 1.0) * max(dot(n, ld), 0.0) * fall * 0.34;
  col += vec3(0.80, 1.0, 1.0) * pow(max(dot(n, normalize(ld - rd)), 0.0), 30.0) * fall * 0.8;       // wet glints on the creases
  // a pink lamp carried a little behind and to one side: it rakes the near walls and swings slowly
  vec3 lampAt = ro - f * 0.7 + r * (0.55 * sin(t * W(0.05))) + u * (0.35 + 0.25 * sin(t * W(0.041) + 2.0));
  vec3 kd = lampAt - p; float kl = length(kd); kd /= kl;
  float kfall = 1.0 / (1.0 + 0.35 * kl * kl);
  col += vec3(1.0, 0.16, 0.60) * max(dot(n, kd), 0.0) * kfall * 0.55;
  col += vec3(1.0, 0.65, 0.88) * pow(max(dot(n, normalize(kd - rd)), 0.0), 22.0) * kfall * 0.9;
  // violet where the walls turn away from both
  col += vec3(0.36, 0.16, 0.95) * pow(1.0 - max(dot(n, -rd), 0.0), 3.0) * 0.06;
  // the hollows between the creases go dark
  float ao = clamp(cave(p + n * 0.3) / 0.3, 0.0, 1.0);
  col *= 0.12 + 0.88 * ao * ao;
  // cold mist hangs in the passage and glows toward the far end
  float fog = 1.0 - exp(-dist * dist * 0.012);
  float ahead = pow(clamp(dot(rd, normalize(dayAt - ro)), 0.0, 1.0), 4.0);
  vec3 mist = mix(vec3(0.02, 0.04, 0.17), vec3(0.22, 0.74, 0.92), ahead) * (0.30 + 0.62 * ahead);
  col = mix(col, mist, fog * 0.9);
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  // the same view on a tall phone and a wide Mac window: sized by the window's area, not one side
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.25;
  vec3 col = scene(sp, clock()) - vec3(0.085, 0.085, 0.08);   // may go below zero: darker than the ground behind it
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;   // a grain too fine to see, so the soft light doesn't show steps
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
