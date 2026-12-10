// a speed rounded so it repeats exactly once an hour: the clock wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// creaseless smooth noise
float sn(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
// the jewel colours Rohit likes: pink, cyan, violet, blue, magenta, sea green (never gold or orange)
vec3 jewel(float h) {
  h = fract(h) * 6.0;
  return h < 1.0 ? vec3(1.00, 0.25, 0.62) : h < 2.0 ? vec3(0.20, 0.90, 1.00) : h < 3.0 ? vec3(0.62, 0.36, 1.00) : h < 4.0 ? vec3(0.25, 0.50, 1.00) : h < 5.0 ? vec3(1.00, 0.30, 0.90) : vec3(0.20, 1.00, 0.78);
}
// smooth noise that repeats every `per` cells, so a drift can run all hour and come back where it began
float pn(vec2 p, vec2 per) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(mod(i, per)), b = hash(mod(i + vec2(1.0, 0.0), per)), c = hash(mod(i + vec2(0.0, 1.0), per)), d = hash(mod(i + vec2(1.0, 1.0), per));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
float stars(vec2 p, float dens) {
  vec2 i = floor(p), f = fract(p); vec2 o = hash22(i);
  float d = length(f - 0.2 - 0.6 * o);
  return step(1.0 - dens, hash(i + 7.3)) * smoothstep(0.15, 0.0, d) * (0.3 + 0.7 * hash(i + 3.1)) * (0.70 + 0.30 * sin(clock() * W(0.9 + 1.6 * o.x) + 6.283 * o.y));
}
const vec3 LIFT = vec3(0.0651, 0.0651, 0.1263);
// the lit signs over the street and their glow in the wet air (x across, y up from the far end of the street)
vec3 signs(vec2 q, float t, float blur) {
  vec3 c = vec3(0.0);
  for (int i = 0; i < 11; i++) {
    float fi = float(i); vec2 h = hash22(vec2(fi, 3.7));
    vec2 sz = vec2(0.022 + 0.040 * hash(vec2(fi, 9.1)), 0.030 + 0.110 * hash(vec2(fi, 5.5)));
    vec2 ctr = vec2((fi - 5.0) * 0.165 + (h.x - 0.5) * 0.09, 0.05 + sz.y + 0.30 * h.y);
    vec2 d = abs(q - ctr) - sz;
    float sd = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0);
    float lines = 0.55 + 0.45 * step(0.5, fract((q.y - ctr.y) / 0.022 + h.x)) * step(abs(q.x - ctr.x), sz.x * (0.35 + 0.5 * hash(vec2(fi, floor((q.y - ctr.y) / 0.022 + h.x)))));   // rows of lit writing on the panel
    float live = 0.80 + 0.20 * sin(t * W(0.35 + 0.5 * h.x) + 6.283 * h.y);
    c += jewel(fi * 0.37 + 0.05) * live * (smoothstep(blur, -blur, sd) * 0.42 * lines + exp(-abs(sd + 0.004) / (0.004 + blur * 0.6)) * 1.0 + 0.42 * exp(-max(sd, 0.0) / (0.075 + blur)));   // a tube of light round a dim panel, and its bloom in the wet air
  }
  return c;
}
vec3 scene(vec2 sp, vec2 uv, float t) {
  float hy = 0.64 * iResolution.y / sqrt(iResolution.x * iResolution.y);
  float hz = 0.36 * hy;                                                // the far end of the street, 68% of the way up
  float up = sp.y - hz;
  float fogn = fbm(vec2(sp.x * 1.6 + 0.4 * sin(t * W(0.03)), up * 2.2 + 0.4 * cos(t * W(0.025))));
  if (up >= 0.0) {
    vec3 c = vec3(0.030, 0.020, 0.075) + vec3(0.10, 0.04, 0.16) * exp(-up * 4.0);
    c += signs(vec2(sp.x, up), t, 0.004) * (0.62 + 0.30 * fogn);
    float tw = hash(floor(vec2(sp.x * 9.0, 1.0))); float top = 0.20 + 0.45 * tw;                 // dark buildings behind the signs, a few windows lit
    c *= 0.72 + 0.28 * smoothstep(top, top - 0.01, up);
    
    return c;
  }
  float dn = -up, z = 0.25 / max(dn, 0.004);
  vec2 g = vec2(sp.x * z, z) * 4.0;
  // rain: rings opening on the wet road
  vec2 push = vec2(0.0); float ringl = 0.0;
  vec2 gi = floor(g * 1.6), gf = fract(g * 1.6);
  for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {
    vec2 cc = vec2(float(x), float(y)); vec2 id = gi + cc; vec2 o = hash22(id);
    float cyc = t / 3.0 + o.x, k = floor(cyc), ph = fract(cyc);
    vec2 pos = hash22(id + mod(k, 400.0) * 1.37);
    vec2 dv = gf - cc - pos; float d = length(dv), r = ph * 0.55;
    float w = exp(-pow((d - r) * 16.0, 2.0)) * (1.0 - ph) * (1.0 - ph);
    push += dv / (d + 0.01) * w * sin((d - r) * 60.0); ringl += w;
  }
  float grain = 0.6 * sn(g * vec2(11.0, 2.2)) + 0.4 * sn(g * vec2(27.0, 5.0) + 7.0);
  vec3 refl = vec3(0.0);
  for (int k = 0; k < 3; k++) {                                         // each sign drawn long down the road, as wet tarmac does
    float fk = float(k);
    vec2 q = vec2(sp.x + (grain - 0.5) * 0.034 + push.x * 0.020, dn * (0.15 + 0.17 * fk) + 0.02 + push.y * 0.030);
    refl += signs(q, t, 0.034 + 0.022 * fk);
  }
  refl /= 3.0;
  float near = smoothstep(0.0, 0.9 * hy, dn);
  vec3 col = vec3(0.012, 0.012, 0.036) + refl * (0.45 + 0.75 * grain) * mix(1.10, 0.70, near);
  col += refl * pow(grain, 4.0) * 1.1;            // wet grit catching the light
  col += (vec3(0.10, 0.10, 0.20) + refl * 0.8) * ringl * 0.35;
  col = mix(col, vec3(0.10, 0.04, 0.16), exp(-dn * 22.0) * 0.8);
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.28;
  // scene() gives the colour wanted on the page at Rohit's Brightness (65%): the page shows BG + 2.4 * col + its lift
  vec3 T = scene(sp, uv, clock());
  T += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.006;
  vec3 col = (T - BG) / 2.4 - LIFT;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
