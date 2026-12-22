const quad = "attribute vec2 point; void main() { gl_Position = vec4(point, 0., 1.); }";
const triangle = new Float32Array([-1, -1, 3, -1, -1, 3]);
const lens = `
precision highp float;
uniform vec2 size, center;
uniform float time, warp, star, fold, flow;

float bell(float x) { return 1. / (1. + x*x); }
float spiral(vec2 uv) {
  float t = time - 2.35 + flow;
  float rise = smoothstep(2., 4., time);
  float aperture = .18 + .19*rise + 1.22*smoothstep(4.35, 6.15, time);
  uv /= vec2(980. - 390.*fold, 610. - 571.*fold);
  uv.y += 1.44*fold*(1.-fold)*(1.-uv.x*uv.x);
  uv.y += uv.x*(.27 + .16*sin(t));
  uv.x -= uv.y*.13;
  float r = sqrt(dot(uv,uv) + .00001);
  float angle = (1.67 + .58*rise)*log(.24 + r) + .8 + .82*t;
  float c = cos(angle), s = sin(angle);
  float m = (uv.x*c - uv.y*s)/r, b = (uv.y*c + uv.x*s)/r;
  float d = r - aperture*(.89 + .16*m + .12*b + .13*b*m);
  float h = (d - .61*m*m + .19*m*b - .215*m)/(r + .135);
  float w = h - .085 - .1*b - .072*m + .06*m*b;
  float z = h - .25 + .28*m*b + .28*b;
  float detail = cos(43.*h - 5.*m + 3.*b + 3.*t) + .46*cos(116.*h + 2.5*t + 3.*m) + .32*cos(250.*h - 4.*t + 6.*b);
  float rim = .11*bell(d*23.) + .28*bell(d*150.);
  float arc = 5.6*bell(h*104.) + .86*bell(h*23.) + .37*bell(h*7.);
  arc += 1.86*bell(w*132.) + .58*bell(w*21.);
  arc *= .09 + .88*m*m + .6*(m*b + .32)*(m*b + .32);
  arc += .68*(.68*bell(z*81.) + .26*bell(z*10.) + .125*bell(5.*z));
  float waves = cos(17.*h + 3.3*b + 5.*m - 2.*t);
  arc += .21*bell(3.5*(h-.19))*(1. + .53*waves + .19*detail);
  float fog = .04*bell(1.65*h) + .021*exp(-2.89*r*r);
  return (arc*(1. + .085*detail)*smoothstep(-.18,.06,d) + fog + rim)*.93*(1.-fold*smoothstep(1.12,1.96,r));
}
float spot(float dist, float radius) {
  float f = max(0., 1.-.25*dist/(radius*radius));
  return f*f*f*f;
}
void main() {
  vec2 uv = gl_FragCoord.xy / size;
  uv.y = 1. - uv.y;
  vec2 p = uv*vec2(1920.,948.) + vec2(0.,132.);
  float light = 0.;
  if (warp > 0.) light = warp*spiral(p - center);
  if (star > 0.) {
    vec2 trail = vec2(1094.,533.) - vec2(91.,63.)*(time-6.3);
    vec2 d = p - mix(center,trail,smoothstep(5.18,6.32,time));
    float r = 4.65 + 2.35*smoothstep(1.,2.3,time) - 4.7*smoothstep(5.26,6.22,time);
    float v = dot(d,d);
    light += star*(.072*spot(v,122.) + .41*spot(v,39.) + 1.14*(.22*spot(v,r*4.) + .78*spot(v,r*1.65) + 4.6*spot(v,r)));
  }
  gl_FragColor = vec4(1., 8., 0., 0.) * (light/5.);
}`;

const surface = `
attribute vec4 point;
uniform float time, crowd, scale, dust, fold, flash, portion, target;
varying mediump float light;
void main() {
  float u = point.x, z = point.y, layer = point.z, seed = point.w;
  float t = time - 6.7;
  vec2 pos;
  float radius;
  if (layer < 0.) {
    float drift = 15.*time*(seed-.5)/(1920.*1.16);
    pos = vec2((fract(u + drift)*1.16-.08)*1920. + 22.*cos(5.*z + .4*time),
               z*1080. + 47.*sin(.4*time + 5.*u + 3.*seed));
    float size = pow(seed,10.);
    radius = .65 + 1.24*seed + size*5.;
    float shimmer = sin(13.*z + 8.*u + .4*time);
    light = dust*(-.7-layer)*(.3+.7*shimmer*shimmer)/(1.+36.*size*size);
  } else {
    float depth = (z - .54)*2.;
    u += .07*depth + .07*sin(5.*z + .7*t) + .082*sin(6.3*z + .4*t) - .041*t;
    u = mod(u + 1.52, 3.04) - 1.52;
    float x = u*1020.*(1. + .30*depth) + 50.*sin(3.*z + 2.*u + .7*t + layer*2.) + 27.*depth;
    float phase = 3.1*u + 4.25*z + .68*t + 3.45*layer;
    float y = 103.*sin(phase) + 57.*sin(5.9*u - 3.*z - .7*t + 2.*layer)
            + 94.*cos(4.3*z + 1.75*u + .7*t + layer);
    float bend = 125.*sin(1.65*u - .37*t + 3.2*layer) + 51.*cos(5.*z + 6.3*u + .67*t);
    if (layer == 0.) y = (y + bend)*(.84 + depth*.37) + depth*228. - 30. - 82.*u;
    else if (layer == 1.) y = .79*y - bend*.75 - 84. - 184.*depth - 119.*u;
    else y = (y*1.25 + bend)*1.23 + 340.*depth - 170.*u + 54.;
    pos = vec2(x+960., y+594.);
    if (fold > 0.) {
      float s = smoothstep(0.,1.,fold+.18*sin(3.*u+depth)*sin(3.14159*fold));
      pos = mix(pos, vec2(target+.59*x,102.),s)
          + sin(3.14159*s)*vec2(110.*(depth-.35),-115.*cos(1.15*u+depth*1.32));
    }
    float focus = max(0., abs(depth - .13 + .23*cos(u*2. + .71*t + 2.*layer)) - .45);
    float blur = focus*focus*7.;
    float cluster = .5 + .5*cos(4.*u + z*5. + .6*t + layer*2.);
    float entry = smoothstep(0., .75, crowd - .12*(1. + sin(phase + z*4. + 1.1*u)));
    float size = .94/(1.03-.6*depth);
    float band = sin(2.*u-4.*z+layer+.3*t);
    light = entry*portion*(.28 + .83*cluster + .43*band*band)*(.35 + .65*seed)
          * (1.1 + 1.2*size)*(.95 + 1.2*flash)/(1. + 2.65*blur*blur);
    radius = .56 + 1.41*size;
    if (layer == 1.) { light *= .48; radius *= .84; }
    if (layer == 2.) { light *= .18; radius *= 1.18; }
    radius = (radius + 2.25*blur)*(.8+.22*fract(seed*127.));
  }
  gl_Position = vec4((pos.x-960.)/960., (606.-pos.y)/474., 0., 1.);
  float diameter = 4.*radius*scale;
  gl_PointSize = max(2.,diameter);
  light *= min(1.,diameter*diameter*.25);
}`;

const pointLight = `
precision mediump float;
varying float light;
void main() {
  vec2 d = gl_PointCoord*2. - 1.;
  float k = max(0., 1. - dot(d,d));
  gl_FragColor = vec4(1., 8., 0., 0.) * (light*k*k*k*k/5.);
}`;

const develop = `
precision highp float;
uniform sampler2D exposure;
uniform vec2 size;
uniform float time, crowd, fold, flash, arrival, quick, switching, arc;
float bell(float x) { return 1./(1.+x*x); }
void main() {
  vec2 uv = gl_FragCoord.xy/size;
  float y = 1080.-948.*uv.y;
  float u = uv.x*2.-1., v = (y-593.)/548.;
  float base = max(0.,1.-(u*u+.7*v*v)*.68);
  float light = 0.;
  float back = switching;
  if (arc >= 0.) {
    float h = 465.-320.*sin(3.14159*uv.x)+14.*sin(6.28318*uv.x);
    float d = y-86.-mix(h,38.4*uv.x,smoothstep(.60,1.,arc));
    float f = smoothstep(0.,.09,arc-uv.x*.38)*(1.-smoothstep(.81,1.,arc));
    light = f*(5.7*exp(-d*d*.205) + .32*bell(d*.14) + .16*bell(d*.026));
  } else {
    float level = log2(size.x/1920.);
    vec2 bloom = .37*texture2D(exposure,uv,4.8+level).rg + .64*texture2D(exposure,uv,7.2+level).rg;
    float haze = mix(bloom.g/8., bloom.r, smoothstep(.015,.12,bloom.r));
    light = 5.*(texture2D(exposure,uv).r + haze*(crowd*.85+.58));
  }
  if (flash > 0.) {
    float w = (y-mix(595.,97.,fold))/(50.+430.*(1.-fold));
    float curve = w+.1*sin(4.*u+time*1.1)+.17*u;
    float shape = u*u*.8649+curve*curve;
    light += flash*(6.5*bell(3.1*shape)+1.4*bell(2.3*w)+.44*base);
  }
  if (arrival > 0.) {
    if (quick > 0.) back = smoothstep(.84,1.47,arrival+.14*v);
    else {
      back = smoothstep(9.89,10.95,arrival+.33*v*v+.35*v);
      light *= (1.-smoothstep(10.58,11.11,arrival))*
               (1.-smoothstep(.08,.75,fold)*(1.-smoothstep(0.,1.,fold))*smoothstep(.26,.97,v));
    }
  }
  vec3 energy = light*vec3(.068 + .235*light, 1.13, .60 + .077*light);
  vec3 sky = (vec3(3.,9.,13.)+base*vec3(2.,6.,8.)+.6*(.28+.95*base)*vec3(2.,6.,6.))/255.;
  vec3 color = 1.-exp(-energy);
  gl_FragColor = vec4(color+(1.-color)*sky*(1.-back), 1.-back*(1.-color.g));
}`;

function program(gl, vertex, fragment, vertices, attributes) {
  const pass = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(pass, shader);
    gl.deleteShader(shader);
  }
  gl.bindAttribLocation(pass, 0, "point");
  gl.linkProgram(pass);
  if (!gl.getProgramParameter(pass, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pass));
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  const locations = {};
  for (const key of attributes) locations[key] = gl.getUniformLocation(pass, key);
  return (width, t) => {
    gl.useProgram(pass);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.vertexAttribPointer(0, width, gl.FLOAT, false, 0, 0);
    gl.uniform1f(locations.time, t);
    return locations;
  };
}

function smooth(start, end, time) {
  const f = Math.min(1, Math.max(0, (time - start) / (end - start)));
  return f*f*(3 - 2*f);
}

function random(index) {
  let n = Math.imul(index ^ (index >>> 16), 0x7feb352d);
  n = Math.imul(n ^ (n >>> 15), 0x846ca68b);
  return ((n ^ (n >>> 16)) >>> 0)/4294967296;
}

onmessage = ({ data }) => {
  if (data === "stop") return close();
  const { surface: canvas, short, sustain, point = [.5, .48], mode, width } = data;
  const gl = canvas.getContext("webgl", {
    antialias: false, depth: false, failIfMajorPerformanceCaveat: true,
  });
  if (!gl) return postMessage("static");
  canvas.addEventListener("webglcontextlost", () => postMessage("static"));
  const fast = mode === "fast";
  const background = !fast && program(gl, quad, lens, triangle, ["size", "center", "time", "warp", "star", "fold", "flow"]);
  const finish = program(gl, quad, develop, triangle,
    ["size", "time", "crowd", "fold", "flash", "arrival", "quick", "switching", "arc"]);
  const dust = fast ? 0 : 5100;
  const layers = short || fast ? [] : [[298, 106], [254, 62], [172, 28]];
  const count = dust + layers.reduce((sum, [x, z]) => sum + x*z, 0);
  const points = new Float32Array(count*4);
  let i = 0;
  function add(x, y, layer, seed) {
    points[i++] = x;
    points[i++] = y;
    points[i++] = layer;
    points[i++] = seed;
  }
  for (let j = 0; j < dust; j++) {
    const seed = 5*j+21;
    add(random(seed), random(seed+1), -1-random(seed+3), random(seed+2));
  }
  layers.forEach(([nx, nz], layer) => {
    for (let z = 0; z < nz; z++) {
      for (let x = 0; x < nx; x++) {
        const seed = 5*(z*nx+x+19380*layer);
        const u = (x + (z%2)*.5 + random(seed)*.18)/nx;
        add((2*u - 1)*1.52, (z + .5)/nz, layer, random(seed+1));
      }
    }
  });
  const field = !fast && program(gl, surface, pointLight, points,
    ["time", "crowd", "scale", "dust", "flash", "fold", "portion", "target"]);
  gl.blendFunc(gl.ONE, gl.ONE);
  const buffer = gl.createFramebuffer();
  const texture = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, texture);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  for (const edge of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) {
    gl.texParameteri(gl.TEXTURE_2D, edge, gl.CLAMP_TO_EDGE);
  }
  let low = false, resolution;
  function resize(w) {
    canvas.width = w;
    canvas.height = w/2;
    resolution = fast ? 2 : w > 1024 ? 2048 : low ? 512 : 1024;
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, resolution, resolution/2, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    if (fast) {
      gl.generateMipmap(gl.TEXTURE_2D);
      return;
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error("No render target");
  }
  let requested = width >= 1200 ? 1920 : 960;
  let ceiling = 1920, resizingUntil = 0;
  resize(requested);
  const end = mode ? fast ? 1.01 : 4.52 : short ? .82 : 7.63;
  let landing, target = 817, scene = 0, flow = 0;
  function draw(elapsed) {
    const age = landing === undefined ? 0 : elapsed-landing;
    const arrival = landing === undefined ? 0 : (short ? .82 : 8.97)+age;
    const p = scene + age;
    const t = mode ? 23.03+p : short ? 3.02+1.71*(.66*smooth(0,1.36,p)+.34*p/1.6) : 1.34+p;
    const fold = short ? smooth(.87,1.51,arrival) : smooth(9.65,11.02,arrival);
    const flash = short ? .32*smooth(.82,1.21,arrival)*(1-smooth(1.25,1.53,arrival))
      : smooth(8.97,10.03,arrival)*(1-smooth(10.34,11.05,arrival));
    const crowd = mode ? smooth(0,1.02,p)*(1-smooth(3.81,4.52,p)) : short ? 0 : smooth(4.45,6.34,t);
    if (!fast) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
      gl.viewport(0, 0, resolution, resolution/2);
      gl.disable(gl.BLEND);
      const warp = short ? smooth(0,.48,p)*(1-smooth(1.22,1.51,arrival))
        : smooth(2.24,3.54,t)*(1-smooth(4.48,5.88,t));
      const move = short ? 1 : smooth(1.34,2.74,t);
      const drift = smooth(2.7,4.7,t);
      const clock = t + flow;
      const x = point[0]*1920*(1-move) + 960*move + 47*Math.sin(1.27*(clock-2.74))*drift;
      const y = (132+point[1]*948)*(1-move) + 587*move - 47*Math.sin(Math.PI*move) + 36*Math.sin(2.05*clock)*drift;
      const base = background(2,t);
      gl.uniform1f(base.flow,flow);
      gl.uniform2f(base.size,resolution,resolution/2);
      gl.uniform2f(base.center,x+(target-x)*fold,y+(98-y)*fold);
      gl.uniform1f(base.fold,fold);
      gl.uniform1f(base.warp,warp);
      gl.uniform1f(base.star,short ? 1-smooth(1.18,1.44,arrival) : 1-smooth(5.65,6.44,t));
      gl.drawArrays(gl.TRIANGLES,0,3);
      gl.enable(gl.BLEND);
      const dots = field(4,clock);
      gl.uniform1f(dots.scale,resolution/1920);
      gl.uniform1f(dots.target,target);
      gl.uniform1f(dots.dust,mode ? .55*crowd : short ? .51*(1-fold)
        : smooth(.98,2.15,t)*(.27+.59*warp+.48*crowd)*(1-fold)**2);
      gl.uniform1f(dots.crowd,crowd);
      gl.uniform1f(dots.portion,mode ? crowd : 1);
      gl.uniform1f(dots.fold,fold);
      gl.uniform1f(dots.flash,flash);
      gl.drawArrays(gl.POINTS,0,crowd ? count : dust);
      gl.disable(gl.BLEND);
      gl.generateMipmap(gl.TEXTURE_2D);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER,null);
    gl.viewport(0,0,canvas.width,canvas.height);
    const output = finish(2,t);
    gl.uniform2f(output.size,canvas.width,canvas.height);
    gl.uniform1f(output.crowd,crowd);
    gl.uniform1f(output.flash,flash);
    gl.uniform1f(output.fold,fold);
    gl.uniform1f(output.arrival,arrival);
    gl.uniform1f(output.quick,short ? 1 : 0);
    gl.uniform1f(output.switching,mode ? fast ? 1 : 1-.81*crowd : 0);
    gl.uniform1f(output.arc,fast ? smooth(0,1.01,p) : -1);
    gl.drawArrays(gl.TRIANGLES,0,3);
  }
  let start, previous, request, lastWaitFrame, misses = 0;
  let interval = 1000/60, waitMisses = 0, backoffUntil = 0;
  function frame(now) {
    request = null;
    start ??= now;
    const elapsed = (now - start)/1000;
    const gap = now - (previous ?? now);
    if (gap > 4) interval = Math.min(interval, gap);
    const budget = Math.max(12, interval*1.65);
    const limit = low ? 42 : budget;
    const resizing = now < resizingUntil;
    misses = resizing && low ? 0 : gap > limit ? misses + 1 : Math.max(0, misses - 1);
    previous = now;
    if (misses >= 4) {
      if (low) return postMessage("static");
      low = canvas.width <= 960;
      ceiling = low ? 576 : 960;
      misses = 0;
    }
    if (landing === undefined && low && lastWaitFrame) {
      if (now >= backoffUntil) {
        waitMisses = gap > budget ? waitMisses + 1 : Math.max(0, waitMisses - 1);
        if (waitMisses >= 4) {
          backoffUntil = now + 3000;
          waitMisses = 0;
        }
      }
      if (now < backoffUntil && now - lastWaitFrame < 32) {
        request = requestAnimationFrame(frame);
        return;
      }
    }
    if (landing === undefined) {
      scene = Math.min(elapsed,end);
      flow = Math.max(0,elapsed-end);
    }
    const width = Math.min(requested, ceiling);
    if (canvas.width > width || (!resizing && canvas.width < width)) resize(width);
    draw(elapsed);
    if (!elapsed) postMessage("playing");
    if (landing === undefined && elapsed >= end) {
      if (!lastWaitFrame) postMessage("done");
      if (!sustain) return;
      lastWaitFrame = now;
    }
    if (landing !== undefined && elapsed-landing >= (short ? .78 : 2.16)) return postMessage("landed");
    request = requestAnimationFrame(frame);
  }
  request = requestAnimationFrame(frame);
  onmessage = ({data}) => {
    if (data === "stop") {
      if (request !== null) cancelAnimationFrame(request);
      close();
      return;
    }
    if (data.target !== undefined) target = data.target*1920;
    if (data.width !== undefined) {
      requested = data.width >= 1200 ? 1920 : 960;
      resizingUntil = performance.now() + 1000;
      return;
    }
    landing = (performance.now()-start)/1000;
    previous = undefined;
    if (request === null) request = requestAnimationFrame(frame);
  };
};
