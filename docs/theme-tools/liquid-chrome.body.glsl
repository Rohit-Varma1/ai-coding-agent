// a speed rounded so it repeats exactly once an hour: Ghostty's clock (and ai's) wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// a slow drift at about `speed` a second that comes back to where it started after exactly an hour (round a big circle)
vec2 drift(float speed, float seed) { float w = 0.0017453293; float r = speed / w; return r * vec2(cos(seed + w * mod(iTime, 3600.0)), sin(seed + w * mod(iTime, 3600.0))); }
// the metal's surface: long smooth swells folding through each other, made of slow waves only (a mirror shows every
// crease, and noise has creases). Every wave's speed is a whole number of turns an hour
float swell(vec2 p, float t) {
  vec2 w = p + 0.42 * vec2(sin(p.y * 1.31 + t * W(0.031)) + sin(p.x * 0.73 - t * W(0.023) + 1.0),
                           sin(p.x * 1.13 + t * W(0.027) + 2.0) + sin(p.y * 0.89 + t * W(0.019) + 4.0));
  float h = sin(w.x * 1.7 + 1.2 * sin(w.y * 1.3 + t * W(0.020)))
          + sin(w.y * 2.1 + 1.3 * sin(w.x * 0.9 - t * W(0.017)) + 2.0)
          + 0.55 * sin((w.x + w.y) * 2.3 + t * W(0.025) + 0.7 * sin(w.x * 1.9 - w.y * 1.1))
          + 0.35 * sin((w.x - w.y) * 3.1 - t * W(0.029) + 5.0);
  return h * 0.25;
}
// the dark room the metal mirrors: neon all round its walls (pink, violet, blue, sea green by turns), two thin bright
// tubes, a dim violet ceiling. The room turns slowly
vec3 room(vec2 d, float t) {
  float rr = length(d), ang = atan(d.y, d.x) + t * W(0.010);
  float wall = exp(-pow((rr - 1.0) / 0.55, 2.0));
  float k = ang / 6.2831853;
  vec3 c0 = vec3(1.0, 0.14, 0.58), c1 = vec3(0.50, 0.20, 1.0), c2 = vec3(0.10, 0.36, 1.0), c3 = vec3(0.06, 0.84, 0.86);
  float x = fract(k) * 4.0, f = fract(x); f = f * f * (3.0 - 2.0 * f);
  vec3 neon = x < 1.0 ? mix(c0, c1, f) : x < 2.0 ? mix(c1, c2, f) : x < 3.0 ? mix(c2, c3, f) : mix(c3, c0, f);
  float gaps = 0.5 + 0.5 * smoothstep(-0.2, 0.5, sin(ang * 3.0 + 1.0));             // dark stretches of wall between the lights
  vec3 c = neon * wall * gaps * 0.95;
  float tube1 = exp(-pow((rr - 0.62) / 0.035, 2.0)) * smoothstep(0.55, 0.95, sin(ang + 0.6));
  float tube2 = exp(-pow((rr - 1.55) / 0.05, 2.0)) * smoothstep(0.5, 0.95, sin(ang + 3.4));
  c += vec3(1.0, 0.80, 0.95) * tube1 * 0.9 + vec3(0.75, 0.95, 1.0) * tube2 * 0.8;
  c += vec3(0.22, 0.16, 0.85) * exp(-rr * rr / 0.6) * 0.34 + vec3(0.05, 0.22, 0.55) * exp(-dot(d - vec2(0.3, 0.25), d - vec2(0.3, 0.25)) / 0.12) * 0.22;
  c += neon * 0.07 * smoothstep(1.6, 3.5, rr);                                       // the floor of the room, far out, keeps a little colour
  return c;
}
vec3 scene(vec2 q, float t) {
  vec2 p = q * 3.4;
  float e = 0.02;
  float hx = swell(p + vec2(e, 0.0), t) - swell(p - vec2(e, 0.0), t), hy = swell(p + vec2(0.0, e), t) - swell(p - vec2(0.0, e), t);
  vec2 g = vec2(hx, hy) / (2.0 * e);
  vec3 n = normalize(vec3(-g * 0.80, 1.0));
  vec3 r = reflect(vec3(0.0, 0.0, -1.0), n);                  // we look straight down; the mirror sends the eye up into the room
  vec2 d = r.xy / max(r.z, 0.12);
  vec3 col = room(d, t) * 0.50;
  // where the mirror finds no light it is blacker than the window's ground: black chrome
  col -= vec3(0.080, 0.080, 0.074);
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  float a = iResolution.x / iResolution.y;
  vec3 col = scene((uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y), clock());   // may go below zero: darker than the ground behind it
  col += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.004;   // a grain too fine to see, so the soft light doesn't show steps
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
