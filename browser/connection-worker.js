const lens = `
precision highp float;
uniform vec2 size, center;
uniform float time, warp, star;

float bell(float x) { return 1. / (1. + x*x); }
float spiral(vec2 uv) {
  float t = time - 2.35;
  float rise = smoothstep(2., 4., time);
  float aperture = .18 + .19*rise + 1.22*smoothstep(4.35, 6.15, time);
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
  float detail = cos(43.*h - 5.*m + 3.*b + 3.*t) + .46*cos(116.*h + 2.5*t + 3.*m);
  float rim = .14*bell(d*23.) + .28*bell(d*150.);
  float arc = 5.6*bell(h*104.) + 1.12*bell(h*23.) + .64*bell(h*7.);
  arc += 1.86*bell(w*132.) + .71*bell(w*21.);
  arc *= .09 + .88*m*m + .6*(m*b + .32)*(m*b + .32);
  arc += .48*bell(z*81.) + .24*bell(z*10.) + .14*bell(5.*z);
  float waves = cos(17.*h + 3.3*b + 5.*m - 2.*t);
  arc += .23*bell(3.5*(h-.19))*(1. + .53*waves + .19*detail);
  return arc*(1. + .085*detail)*smoothstep(-.18,.06,d) + .09*bell(1.65*h) + rim;
}
void main() {
  vec2 uv = gl_FragCoord.xy / size;
  uv.y = 1. - uv.y;
  vec2 p = (uv - center)*vec2(1.96, 1.55);
  float light = 0.;
  if (warp > 0.) light = warp*spiral(p);
  float dist = length((uv - center)*size)/size.x;
  light += star*(5.2*bell(dist*430.) + .58*bell(dist*66.) + .09*bell(dist*15.));
  vec3 energy = light*vec3(.068 + .235*light, 1.13, .60 + .077*light);
  vec3 sky = vec3(.013, .035, .05) + vec3(.01, .04, .05)*bell(dot(p,p));
  gl_FragColor = vec4(1. - (1. - sky)*exp(-energy), 1.);
}`;

const surface = `
attribute vec4 point;
uniform float time, crowd, scale;
uniform mediump float glow;
varying mediump float light;
void main() {
  float u = point.x, z = point.y, layer = point.z, seed = point.w;
  float t = time - 6.7;
  vec2 pos;
  float radius;
  if (layer < 0.) {
    pos = vec2(u + .02*cos(5.*z + .4*t), z + .08*sin(.4*t + u*5. + seed*3.));
    radius = 1.3 + 2.*seed;
    light = .62*seed*seed;
  } else {
    float depth = (z - .54)*2.;
    u += .07*depth + .07*sin(5.*z + .7*t) + .082*sin(6.3*z + .4*t) - .041*t;
    float x = u*1020.*(1. + .30*depth) + 50.*sin(3.*z + 2.*u + .7*t + layer*2.) + 27.*depth;
    float phase = 3.1*u + 4.25*z + .68*t + 3.45*layer;
    float y = 103.*sin(phase) + 57.*sin(5.9*u - 3.*z - .7*t + 2.*layer)
            + 94.*cos(4.3*z + 1.75*u + .7*t + layer);
    float bend = 125.*sin(1.65*u - .37*t + 3.2*layer) + 51.*cos(5.*z + 6.3*u + .67*t);
    if (layer == 0.) y = (y + bend)*(.84 + depth*.37) + depth*228. - 30. - 82.*u;
    else y = .79*y - bend*.75 - 84. - 184.*depth - 119.*u;
    pos = vec2(x/960., y/474.);
    float focus = max(0., abs(depth - .13 + .23*cos(u*2. + .71*t + 2.*layer)) - .45);
    float blur = focus*focus*7.;
    float cluster = .5 + .5*cos(4.*u + z*5. + .6*t + layer*2.);
    float entry = smoothstep(0., .75, crowd - .12*(1. + sin(phase + z*4. + 1.1*u)));
    light = entry*(.42 + .88*cluster)*(.4 + .6*seed)/(1. + 2.65*blur*blur);
    radius = 2. + 4.6/(1.03 - .6*depth) + min(9., 4.*blur);
    if (layer > 0.) light *= .57;
  }
  gl_Position = vec4(pos.x, -pos.y, 0., 1.);
  gl_PointSize = max(1.5, radius*scale) + glow*8.;
}`;

const pointLight = `
precision mediump float;
varying float light;
uniform float glow;
void main() {
  vec2 d = gl_PointCoord*2. - 1.;
  float k = max(0., 1. - dot(d,d));
  vec3 color = mix(vec3(.65, 1., .84), vec3(.007, .046, .031), glow);
  gl_FragColor = vec4(color*light*k*k*k, 1.);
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

onmessage = ({ data: { surface: canvas, short, point } }) => {
  const gl = canvas.getContext("webgl", {
    alpha: false, antialias: false, depth: false, failIfMajorPerformanceCaveat: true,
  });
  if (!gl) return postMessage("static");
  canvas.addEventListener("webglcontextlost", () => postMessage("static"));
  const background = program(gl,
    "attribute vec2 point; void main() { gl_Position = vec4(point, 0., 1.); }",
    lens, new Float32Array([-1, -1, 3, -1, -1, 3]), ["size", "center", "time", "warp", "star"]);
  const dust = 3600;
  const layers = short ? [] : [[272, 94], [210, 56]];
  const count = dust + layers.reduce((sum, [x, z]) => sum + x*z, 0);
  const points = new Float32Array(count*4);
  let i = 0;
  function add(x, y, layer) {
    points[i++] = x;
    points[i++] = y;
    points[i++] = layer;
    points[i++] = Math.random();
  }
  for (let j = 0; j < dust; j++) add(Math.random()*2.2 - 1.1, Math.random()*2.2 - 1.1, -1);
  layers.forEach(([nx, nz], layer) => {
    for (let z = 0; z < nz; z++) {
      for (let x = 0; x < nx; x++) {
        const u = (x + (z%2)*.5 + Math.random()*.18)/nx;
        add((2*u - 1)*1.52, (z + .5)/nz, layer);
      }
    }
  });
  const field = program(gl, surface, pointLight, points, ["time", "crowd", "scale", "glow"]);
  gl.blendFunc(gl.ONE, gl.ONE);
  let low = false;
  function resize(width) {
    canvas.width = width;
    canvas.height = width/2;
    gl.viewport(0, 0, canvas.width, canvas.height);
  }
  resize(960);
  function draw(elapsed) {
    const t = short ? 2.55 + elapsed*1.44 : 1.34 + elapsed*1.15;
    const warp = short ? smooth(0, .48, elapsed) : smooth(2.24, 3.54, t)*(1 - smooth(4.48, 5.88, t));
    const move = smooth(1.34, 2.74, t);
    const drift = smooth(2.7, 4.7, t);
    const x = point[0] + (.5 - point[0])*move + .024*Math.sin(1.27*(t - 2.74))*drift;
    const y = point[1] + (.5 - point[1])*move - .05*Math.sin(Math.PI*move) + .038*Math.sin(2.05*t)*drift;
    gl.disable(gl.BLEND);
    const base = background(2, t);
    gl.uniform2f(base.size, canvas.width, canvas.height);
    gl.uniform2f(base.center, x, y);
    gl.uniform1f(base.warp, warp);
    gl.uniform1f(base.star, 1 - smooth(5.5, 6.36, t));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    gl.enable(gl.BLEND);
    const dots = field(4, t);
    gl.uniform1f(dots.scale, canvas.width/1920);
    gl.uniform1f(dots.crowd, smooth(4.45, 6.34, t));
    gl.uniform1f(dots.glow, 0);
    gl.drawArrays(gl.POINTS, 0, t < 4.45 ? dust : count);
    if (!low && !short && t >= 4.45) {
      gl.uniform1f(dots.glow, 1);
      gl.drawArrays(gl.POINTS, dust, count - dust);
    }
  }
  let start, previous, misses = 0;
  let interval = 1000/60;
  function frame(now) {
    start ??= now;
    const elapsed = (now - start)/1000;
    const gap = now - (previous ?? now);
    if (gap > 4) interval = Math.min(interval, gap);
    const limit = low ? 42 : Math.max(12, interval*1.65);
    misses = gap > limit ? misses + 1 : Math.max(0, misses - 1);
    previous = now;
    if (misses >= 4) {
      if (low) return postMessage("static");
      low = true;
      resize(576);
      misses = 0;
    }
    draw(elapsed);
    if (!elapsed) postMessage("playing");
    if (elapsed < (short ? 1.12 : 6.6)) request = requestAnimationFrame(frame);
    else postMessage("done");
  }
  let request = requestAnimationFrame(frame);
  onmessage = () => cancelAnimationFrame(request);
};
