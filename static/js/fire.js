// Makes the fire in the hero photo burn. A small WebGL canvas over the flames pulls the photo's own pixels upward,
// and a second canvas draws sparks and the glow. Decoration only: nothing runs for people who prefer reduced motion,
// it stops when the hero is off screen or the tab is hidden, and without WebGL the photo is simply still.
const hero = document.querySelector(".hero");
const photo = hero?.querySelector("img");
const canvas = hero?.querySelector(".sparks");
const context = canvas?.getContext("2d");

// The part of the photo that holds the flames, as fractions of its size.
const AREA = { x: 0.15, y: 0.3, w: 0.35, h: 0.62 };

const VERTEX = `attribute vec2 at; varying vec2 p; void main() { p = at * .5 + .5; gl_Position = vec4(at, 0., 1.); }`;
const FRAGMENT = `precision highp float;
varying vec2 p; uniform sampler2D photo; uniform float time; uniform vec4 area;
float hash(vec2 v) { return fract(sin(dot(v, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 v) {
  vec2 i = floor(v), f = fract(v); f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
vec3 look(vec2 q) { return texture2D(photo, area.xy + vec2(q.x, 1. - q.y) * area.zw).rgb; }
void main() {
  // Logs stay put, flame tips move most.
  float loose = smoothstep(.1, .6, p.y);
  vec2 lick = vec2(noise(vec2(p.x * 7., p.y * 4. - time * 1.7)) - .5, noise(vec2(p.x * 9. + 20., p.y * 5. - time * 2.3)) - .5);
  vec2 bend = vec2(lick.x * .13, lick.y * .12) * loose;
  // Two copies rise half a cycle apart and cross-fade, so the movement never visibly restarts.
  float a = fract(time * .9), b = fract(time * .9 + .5);
  float rise = .13 * smoothstep(.04, .5, p.y);
  vec3 color = mix(look(p + bend - vec2(0., rise * (a - .5))), look(p + bend - vec2(0., rise * (b - .5))), abs(2. * a - 1.));
  float bright = max(color.r - .25, 0.);
  color *= 1. + bright * (.55 * noise(vec2(time * 5., p.x * 3.)) - .12);
  float edge = smoothstep(0., .16, p.x) * smoothstep(1., .84, p.x) * smoothstep(0., .1, p.y) * smoothstep(1., .85, p.y);
  gl_FragColor = vec4(color * edge, edge);
}`;

function flames() {
  const surface = document.createElement("canvas");
  const gl = surface.getContext("webgl", { alpha: true, antialias: false });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  const at = gl.getAttribLocation(program, "at");
  gl.enableVertexAttribArray(at);
  gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, side, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, photo);
  gl.uniform4f(gl.getUniformLocation(program, "area"), AREA.x, AREA.y, AREA.w, AREA.h);
  const time = gl.getUniformLocation(program, "time");
  surface.className = "flames";
  surface.setAttribute("aria-hidden", "true");
  surface.addEventListener("webglcontextlost", () => surface.remove());
  photo.after(surface);
  return {
    place(box) {
      surface.width = box.w;
      surface.height = box.h;
      Object.assign(surface.style, { left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px` });
      gl.viewport(0, 0, surface.width, surface.height);
    },
    draw(now) {
      gl.uniform1f(time, (now / 1000) % 600);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    },
  };
}

if (context && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
  const sparks = [];
  let width, height, fire, flame, frame, last, visible = true;

  // Follows the photo through object-fit: cover.
  function measure() {
    if (!photo.naturalWidth) return;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    ({ width, height } = canvas.getBoundingClientRect());
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    const scale = Math.max(width / photo.naturalWidth, height / photo.naturalHeight);
    const [w, h] = [photo.naturalWidth * scale, photo.naturalHeight * scale];
    const [px, py] = getComputedStyle(photo).objectPosition.split(" ").map((v) => parseFloat(v) / 100);
    const [x, y] = [(width - w) * px, (height - h) * py];
    fire = { x: x + w * 0.325, y: y + h * 0.68, size: h * 0.14 };
    flame ??= flames();
    flame?.place({ x: x + w * AREA.x, y: y + h * AREA.y, w: w * AREA.w, h: h * AREA.h });
    // Start with a full plume, so the fire is already burning in the first frame.
    while (sparks.length < 110) sparks.push(spark(Math.random()));
  }

  function spark(progress = 0) {
    const life = 2 + Math.random() * 3.4;
    const age = life * progress;
    const rise = fire.size * (0.5 + Math.random() * 0.85);
    return {
      x: fire.x + (Math.random() - 0.5) * fire.size * 0.9,
      y: fire.y - Math.random() * fire.size - rise * age,
      rise, age, life,
      sway: (Math.random() - 0.35) * fire.size * 0.6,
      phase: Math.random() * 7,
      radius: 0.8 + Math.random() ** 2 * 2.4,
    };
  }

  function draw(now) {
    const step = Math.min((now - (last ?? now)) / 1000, 0.05);
    last = now;
    flame?.draw(now);
    context.clearRect(0, 0, width, height);
    context.globalCompositeOperation = "lighter";

    const flicker = 0.2 + 0.05 * Math.sin(now / 170) + 0.035 * Math.sin(now / 67);
    const glow = context.createRadialGradient(fire.x, fire.y, 0, fire.x, fire.y, fire.size * 4);
    glow.addColorStop(0, `rgb(255 120 40 / ${flicker})`);
    glow.addColorStop(1, "rgb(255 90 20 / 0)");
    context.fillStyle = glow;
    context.fillRect(0, 0, width, height);

    for (const s of sparks) {
      s.age += step;
      s.y -= s.rise * step;
      s.x += (s.sway * 0.4 + Math.sin(s.age * 2.4 + s.phase) * fire.size * 0.14) * step;
      const left = 1 - s.age / s.life;
      if (left <= 0) { Object.assign(s, spark()); continue; }
      context.fillStyle = `rgb(255 ${Math.round(110 + 110 * left)} ${Math.round(40 + 60 * left)} / ${Math.min(1, left * 1.6)})`;
      context.beginPath();
      context.arc(s.x, s.y, s.radius * (0.5 + left * 0.5), 0, 7);
      context.fill();
    }
    frame = requestAnimationFrame(draw);
  }

  function update() {
    cancelAnimationFrame(frame);
    last = undefined;
    if (visible && fire && !document.hidden) frame = requestAnimationFrame(draw);
  }

  new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; update(); }).observe(canvas);
  new ResizeObserver(() => { measure(); update(); }).observe(canvas);
  document.addEventListener("visibilitychange", update);
  photo.addEventListener("load", () => { measure(); update(); });
}
