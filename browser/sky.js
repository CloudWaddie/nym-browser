(() => {
  let scene, received, visible, sky;

  function refresh() {
    if (!visible || !scene || document.hidden) {
      sky?.remove();
      sky = null;
      return;
    }
    if (sky?.dataset.scene === String(scene.id)) return;
    sky?.remove();
    sky = document.createElement("div");
    sky.id = "nym-sky";
    sky.dataset.scene = scene.id;
    sky.setAttribute("aria-hidden", "true");
    const plate = document.createElement("div");
    sky.append(plate);
    const delta = performance.now() - received;
    const age = scene.age + delta;
    const switched = scene.switched + delta;
    const east = scene.east + delta;
    const fast = scene.mode === "fast";

    function layer(name, x, y, width, height, parent = plate) {
      const node = document.createElement("span");
      Object.assign(node.style, {
        left: `${x / 19.2}%`, top: `${(y - 42) / 10.8}%`,
        width: `${width / 19.2}%`, height: `${height / 10.8}%`,
      });
      if (name) node.style.backgroundImage = `url("chrome://browser/content/nym/sky-${name}.webp")`;
      parent.append(node);
      return node;
    }
    function drift(node, duration, frames) {
      node.animate(frames, {
        duration, delay: -(age % (2 * duration)), iterations: Infinity,
        easing: "ease-in-out", direction: "alternate",
      });
    }
    function envelope(node, time, keys, remove = false) {
      const start = keys[0][0];
      const duration = keys.at(-1)[0] - start;
      const frames = keys.map(([at, opacity]) => ({ offset: (at - start) / duration, opacity }));
      const animation = node.animate(frames, { duration, delay: start - time, fill: "both" });
      if (remove) animation.onfinish = () => node.remove();
    }
    const mist = layer("mist", 185, 812, 1590, 268);
    drift(mist, 14300, {
      transform: ["translateX(-4%)", "translateX(6%)"], opacity: [.45, .83],
    });
    const water = layer("water", 798, 920, 400, 160);
    drift(water, 3800, { opacity: fast ? [.85, 1] : [.14, .31] });
    if (!fast || switched < 1400) {
      const folds = layer(null, 0, 42, 1920, 1080);
      if (switched < 1400) {
        envelope(folds, switched, [[0, fast ? 1 : 0], [1400, fast ? 0 : 1]], fast);
      }
      function silk(name, right, period, reverse, parent = folds) {
        const node = layer(name, right ? 1280 : 0, 42, 640, 680, parent);
        node.style.transformOrigin = `${right ? 60 : 43}% bottom`;
        const frames = [
          { transform: "skewX(-6deg) scale(1.08, 1.04)", opacity: .93 },
          { transform: "skewX(1deg) scale(.97, 1.12)", opacity: .55 },
          { transform: "skewX(6deg) scale(1.06, 1)", opacity: .1 },
        ];
        drift(node, period, reverse ? frames.reverse() : frames);
      }
      silk("fold", false, 5400, false);
      silk("veil", false, 5400, true);
      if (!Number.isFinite(east) || east < 1850) {
        const edge = layer(null, 0, 42, 1920, 1080, folds);
        if (east < 1850) envelope(edge, east, [[0, 1], [1850, 0]], true);
        const curtain = layer("east-fold", 1280, 42, 640, 680, edge);
        drift(curtain, 4250, {
          transform: ["skewX(-6deg) scaleY(1.04)", "skewX(6deg) scaleY(1.14)"],
          opacity: [.63, .97],
        });
      }
      if (Number.isFinite(east)) {
        const edge = layer(null, 0, 42, 1920, 1080, folds);
        if (east < 1850) envelope(edge, east, [[0, 0], [1850, 1]]);
        silk("east-crest", true, 4700, false, edge);
        silk("east-silk", true, 4700, true, edge);
      }
    }
    if (fast || switched < 1380) {
      const arch = layer("arch", 140, 42, 1640, 708);
      drift(arch, 3100, { transform: ["scaleY(.987)", "scaleY(1.019)"] });
      if (switched < 1380) {
        envelope(arch, switched, [[0, fast ? 0 : 1], [1380, fast ? 1 : 0]], !fast);
      }
    }
    if (!fast && switched < 6900) {
      const crowd = layer(null, 0, 42, 1920, 1080);
      envelope(crowd, switched, [[0, 0], [1710, 1], [3200, 1], [6900, 0]], true);
      for (const [name, reverse] of [["braid", false], ["weave", true], ["points", false], ["stars", true]]) {
        const node = layer(name, 140, 42, 1640, 708, crowd);
        const frames = [
          { transform: "skewX(-4deg) scaleY(.95)", opacity: .12 },
          { transform: "skewX(3deg) scaleY(1.04)", opacity: .98 },
        ];
        drift(node, name === "stars" || name === "points" ? 1870 : 2640, reverse ? frames.reverse() : frames);
      }
    }
    const time = scene.elapsed + delta;
    if (scene.strike && time < 5600) {
      const exit = scene.strike === "exit";
      const pulse = (name, lead, rise, decay) => {
        if (time >= lead + decay * 4) return;
        const node = layer(`${scene.strike}-${name}`, exit ? 820 : 0, 132, 1100, name === "haze" ? 948 : 768);
        envelope(node, time - lead, [
          [-2 * rise, 0], [-rise, .37], [0, 1], [decay, .37], [decay * 2, .14], [decay * 4, 0],
        ], true);
      };
      pulse("cloud", -190, 340, 560);
      pulse("light", 0, exit ? 135 : 116, exit ? 420 : 500);
      pulse("bolt", 0, 91, 283);
      pulse("haze", 380, 320, exit ? 1200 : 1380);
      for (let i = 0; i < 16; i++) {
        const phase = time - (exit ? 330 + 1290 * i/15 : 300 + 1640 * i/15);
        if (phase >= 3540) continue;
        const bend = layer("river", 798, 920, 400, 160);
        bend.style.backgroundSize = "400% 400%";
        bend.style.backgroundPosition = `${i%4 * 100/3}% ${Math.floor(i/4) * 100/3}%`;
        envelope(bend, phase, [[-320, 0], [-160, .36], [0, exit ? .84 : 1], [1010, .36], [2100, .13], [3540, 0]], true);
      }
    }
    document.body.prepend(sky);
  }

  window.addEventListener("NymSky", ({ detail }) => {
    scene = detail;
    received = performance.now();
    refresh();
  });
  window.addEventListener("NymState", ({ detail }) => {
    visible = detail.phase === "connected" || (detail.authenticated && detail.phase === "connecting");
    refresh();
  });
  document.addEventListener("visibilitychange", refresh);
})();
