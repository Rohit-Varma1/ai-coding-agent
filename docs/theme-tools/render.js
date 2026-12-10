// node render.js <shader.glsl> <bgHex> <outPrefix> t1,t2,...  : renders like ai's web app (Clear scene, boost 2.4), phone size
const { chromium } = require('playwright-core');
const fs = require('fs');
const [,, file, bgHex, out, times] = process.argv;
const src = fs.readFileSync(file, 'utf8');
const bg = [0, 2, 4].map(i => parseInt(bgHex.slice(i, i + 2), 16) / 255);
const head = "#version 300 es\nprecision highp float;\nuniform vec3 iResolution;uniform float iTime;uniform sampler2D iChannel0;uniform vec3 uBG;uniform float uBoost;uniform float uKnee;uniform float uLift;uniform vec3 uTone;\nuniform vec3 uBase,uC1,uC2,uC3,uC4;\n#define FLIP_Y 0\nout vec4 outColor;\n";
const tail = "\nvoid main(){vec4 o=vec4(0.);mainImage(o,gl_FragCoord.xy);vec3 c=uBG+(o.rgb-uBG)*uBoost;c+=(uTone-uBG)*uLift;" +
  "float l=dot(c,vec3(.2126,.7152,.0722));if(uKnee>0.&&l>uKnee){c*=(uKnee+(l-uKnee)*.3)/l;}outColor=vec4(c,1.);}";
(async () => {
  const W = +(process.env.W || 412), H = +(process.env.H || 915);
  const b = await chromium.launch({ executablePath: process.env.HOME + '/Library/Caches/ms-playwright/chromium-1254/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing', args: ['--use-angle=metal', '--enable-gpu'] });
  const p = await b.newPage({ viewport: { width: W, height: H } });
  p.on('console', m => console.log('page:', m.text()));
  await p.setContent(`<body style="margin:0;background:#000"><canvas id=c width=${W*1.5|0} height=${H*1.5|0} style="width:${W}px;height:${H}px"></canvas></body>`);
  const res = await p.evaluate(({ fs, bg, times, lift }) => {
    const c = document.getElementById('c'), gl = c.getContext('webgl2', { preserveDrawingBuffer: true });
    const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, "#version 300 es\nin vec2 p;void main(){gl_Position=vec4(p,0.,1.);}"));
    gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, fs)); gl.bindAttribLocation(pr, 0, 'p'); gl.linkProgram(pr); gl.useProgram(pr);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,3,-1,-1,3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(bg.map(x => Math.round(x * 255)).concat(255)));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    const u = n => gl.getUniformLocation(pr, n);
    const lum = b => .2126*b[0]+.7152*b[1]+.0722*b[2]; const l = Math.max(lum(bg), .004), k = .30 / l, m = Math.max(0, .35 - l * 2); const tone = bg.map(x => Math.min(1, x * k) * (1 - m) + .30 * m);
    gl.uniform3f(u('uBG'), ...bg); gl.uniform3f(u('uTone'), ...tone); gl.uniform1f(u('uBoost'), 2.4); gl.uniform1f(u('uKnee'), .3); gl.uniform1f(u('uLift'), lift);
    gl.uniform3f(u('iResolution'), c.width, c.height, 1);
    const out = [];
    for (const t of times) {
      gl.uniform1f(u('iTime'), t); gl.drawArrays(gl.TRIANGLES, 0, 3);
      const px = new Uint8Array(c.width * c.height * 4); gl.readPixels(0, 0, c.width, c.height, gl.RGBA, gl.UNSIGNED_BYTE, px);
      let s = 0, mx = 0, n = 0; for (let i = 0; i < px.length; i += 4 * 7) { const l = (.2126 * px[i] + .7152 * px[i+1] + .0722 * px[i+2]) / 255; s += l; mx = Math.max(mx, l); n++; }
      out.push({ t, mean: +(s / n).toFixed(3), max: +mx.toFixed(2), png: c.toDataURL('image/png') });
    }
    return out;
  }, { fs: head + src + tail, bg, times: times.split(',').map(Number), lift: +(process.env.LIFT ?? 0.65) });
  for (const r of res) { fs.writeFileSync(`${out}-${r.t}.png`, Buffer.from(r.png.split(',')[1], 'base64')); console.log(`t=${r.t} mean=${r.mean} max=${r.max}`); }
  await b.close();
})().catch(e => { console.error(e.message); process.exit(1); });
