// Space Invaders canvas renderer. The server streams JSON snapshots at 20 Hz;
// this module interpolates between the last two and draws procedural sprites,
// a starfield and client-side effects (explosions, particles, popups, shake).
(function () {
  "use strict";

  var CELL = 16;
  var DEFAULT_W = 64;
  var DEFAULT_H = 40;

  var canvas = document.getElementById("board");
  if (!canvas) {
    return;
  }
  var ctx = canvas.getContext("2d");
  if (!ctx) {
    return;
  }

  var state = {
    prev: null,
    curr: null,
    prevTime: 0,
    currTime: 0,
    width: DEFAULT_W,
    height: DEFAULT_H,
    stars: makeStars(DEFAULT_W, DEFAULT_H),
    explosions: [],
    particles: [],
    popups: [],
    shakeUntil: 0,
    shakeMagnitude: 0,
    overlayOver: false,
    last: null
  };

  var hud = document.getElementById("hud");
  var overlay = document.getElementById("overlay");

  // Procedural sprites ----------------------------------------------------

  var ALIEN_SPRITES = {
    squid: [
      [
        "...#...#...",
        "....#.#....",
        "..#######..",
        ".##.###.##.",
        "###########",
        "#.#######.#",
        "#.#.....#.#",
        "...#...#..."
      ],
      [
        "...#...#...",
        "....#.#....",
        "..#######..",
        ".##.###.##.",
        "###########",
        "#.#######.#",
        "#.#.....#.#",
        "..#.....#.."
      ]
    ],
    crab: [
      [
        "..#.....#..",
        "...#...#...",
        "..#######..",
        ".##.###.##.",
        "###########",
        "#.#######.#",
        "..#.....#..",
        ".#.......#."
      ],
      [
        "..#.....#..",
        "#..#...#..#",
        "#.#######.#",
        "###.###.###",
        "###########",
        ".#########.",
        "..#.....#..",
        "#.........#"
      ]
    ],
    octopus: [
      [
        "...#####...",
        "..#######..",
        ".##.###.##.",
        "###########",
        "#.#######.#",
        "#.#.....#.#",
        "...#...#...",
        "..#.....#.."
      ],
      [
        "...#####...",
        "..#######..",
        ".##.###.##.",
        "###########",
        "#.#######.#",
        "#.#.....#.#",
        "..#.....#..",
        ".#.......#."
      ]
    ]
  };

  var SHIP_SPRITE = [
    "......#......",
    ".....###.....",
    ".....###.....",
    ".###########.",
    "#############",
    "#############",
    "#############",
    "##.#######.##"
  ];

  var UFO_SPRITE = [
    "...#######...",
    "..#########..",
    ".###########.",
    "##.##.##.##.##",
    "#############",
    ".###########.",
    "..##.....##.."
  ];

  // Helpers ---------------------------------------------------------------

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function clamp(v, lo, hi) {
    return v < lo ? lo : (v > hi ? hi : v);
  }

  function indexBy(list, keyFn) {
    var map = {};
    (list || []).forEach(function (item) {
      map[keyFn(item)] = item;
    });
    return map;
  }

  function alienKey(a) {
    return a.row + ":" + a.col;
  }

  function spriteScale(cellsWide, mapWidth) {
    return Math.max(1, Math.round((CELL * cellsWide) / mapWidth));
  }

  function drawSprite(map, cx, cy, scale, color, glow) {
    var w = map[0].length;
    var h = map.length;
    var x0 = cx - (w * scale) / 2;
    var y0 = cy - (h * scale) / 2;
    ctx.fillStyle = color;
    if (glow) {
      ctx.shadowColor = color;
      ctx.shadowBlur = glow;
    }
    for (var r = 0; r < h; r++) {
      var line = map[r];
      for (var c = 0; c < w; c++) {
        if (line.charAt(c) === "#") {
          ctx.fillRect(x0 + c * scale, y0 + r * scale, scale, scale);
        }
      }
    }
    ctx.shadowBlur = 0;
  }

  function alienKind(row) {
    if (row <= 0) {
      return "squid";
    }
    if (row <= 2) {
      return "crab";
    }
    return "octopus";
  }

  function alienColor(row) {
    if (row <= 0) {
      return "#d9ff4d";
    }
    if (row <= 2) {
      return "#35ff6d";
    }
    return "#4dffd2";
  }

  // Starfield -------------------------------------------------------------

  function makeStars(width, height) {
    var count = Math.max(40, Math.round((width * height) / 26));
    var stars = [];
    for (var i = 0; i < count; i++) {
      stars.push({
        x: Math.random(),
        y: Math.random(),
        size: 1 + Math.random() * 1.8,
        phase: Math.random() * Math.PI * 2,
        speed: 0.4 + Math.random() * 1.4
      });
    }
    return stars;
  }

  // Snapshot input --------------------------------------------------------

  function configure(snap) {
    if (typeof snap.width !== "number" || typeof snap.height !== "number") {
      return;
    }
    if (snap.width !== state.width || snap.height !== state.height) {
      state.width = snap.width;
      state.height = snap.height;
      canvas.width = state.width * CELL;
      canvas.height = state.height * CELL;
      canvas.style.aspectRatio = state.width + " / " + state.height;
      state.stars = makeStars(state.width, state.height);
    }
  }

  function pushSnapshot(snap) {
    if (!snap || typeof snap !== "object") {
      return;
    }
    var now = performance.now();

    if (!state.curr) {
      state.prev = snap;
      state.curr = snap;
      state.prevTime = now;
      state.currTime = now;
    } else {
      detectEvents(state.curr, snap);
      state.prev = state.curr;
      state.prevTime = state.currTime;
      state.curr = snap;
      state.currTime = now;
    }

    state.last = snap;
    configure(snap);
    updateHud(snap);
    updateOverlay(snap);
  }

  function reset() {
    state.prev = null;
    state.curr = null;
    state.last = null;
    state.explosions = [];
    state.particles = [];
    state.popups = [];
    state.shakeUntil = 0;
    state.shakeMagnitude = 0;
    state.overlayOver = false;
    if (overlay) {
      overlay.innerHTML = "";
    }
  }

  function updateHud(snap) {
    if (!hud) {
      return;
    }
    var text = "Score: " + snap.score + " · Lives: " + snap.lives +
      " · Wave: " + snap.wave;
    if (snap.rapidFireMs > 0) {
      text += " · RAPID FIRE";
    }
    hud.textContent = text;
    hud.setAttribute("data-score", String(snap.score));
    hud.setAttribute("data-lives", String(snap.lives));
    hud.setAttribute("data-wave", String(snap.wave));
  }

  // Effects ---------------------------------------------------------------

  function nowSeconds() {
    return performance.now() / 1000;
  }

  function spawnParticles(x, y, color, count, speed) {
    for (var i = 0; i < count; i++) {
      var angle = Math.random() * Math.PI * 2;
      var magnitude = speed * (0.35 + Math.random() * 0.65);
      state.particles.push({
        x: x,
        y: y,
        vx: Math.cos(angle) * magnitude,
        vy: Math.sin(angle) * magnitude,
        age: 0,
        life: 0.35 + Math.random() * 0.4,
        color: color,
        size: 1 + Math.random() * 2
      });
    }
  }

  function spawnExplosion(x, y, color, big) {
    state.explosions.push({
      x: x,
      y: y,
      age: 0,
      life: big ? 0.6 : 0.42,
      color: color,
      radius: big ? 2.4 : 1.5
    });
    spawnParticles(x, y, color, big ? 16 : 8, big ? 11 : 7);
  }

  function spawnPopup(x, y, text) {
    state.popups.push({ x: x, y: y, age: 0, life: 0.95, text: text });
  }

  function shake(magnitude) {
    state.shakeUntil = nowSeconds() + 0.4;
    state.shakeMagnitude = magnitude;
  }

  function detectEvents(oldSnap, newSnap) {
    var newAliens = indexBy(newSnap.aliens, alienKey);
    var lastExplosion = null;

    (oldSnap.aliens || []).forEach(function (a) {
      if (!newAliens[alienKey(a)]) {
        spawnExplosion(a.x, a.y, "#9dff7a", false);
        lastExplosion = a;
      }
    });

    var scoreDelta = (newSnap.score || 0) - (oldSnap.score || 0);

    if (oldSnap.ufo && !newSnap.ufo) {
      spawnExplosion(oldSnap.ufo.x, oldSnap.ufo.y, "#ffd84d", true);
      lastExplosion = oldSnap.ufo;
    }

    if (scoreDelta > 0) {
      var origin = lastExplosion || { x: newSnap.player.x, y: newSnap.player.y - 6 };
      spawnPopup(origin.x, origin.y, "+" + scoreDelta);
    }

    // Bunker damage: spawn particles for every block that just crumbled.
    (oldSnap.bunkers || []).forEach(function (bunker, bi) {
      var next = (newSnap.bunkers || [])[bi];
      if (!next || !Array.isArray(next.cells)) {
        return;
      }
      for (var i = 0; i < bunker.cells.length; i++) {
        if (bunker.cells[i] && !next.cells[i]) {
          var row = Math.floor(i / bunker.width);
          var col = i % bunker.width;
          spawnParticles(bunker.x + col, bunker.y + row, "#63d97a", 4, 5);
        }
      }
    });

    if ((newSnap.lives || 0) < (oldSnap.lives || 0)) {
      spawnExplosion(oldSnap.player.x, oldSnap.player.y, "#6ff7ff", true);
      shake(0.55);
    }

    updateOverlay(newSnap);
  }

  function updateOverlay(snap) {
    if (!overlay) {
      return;
    }
    if (snap.gameOver) {
      overlay.innerHTML = '<div class="overlay-card"><h2>GAME OVER</h2>' +
        '<p>Score: ' + snap.score + '</p></div>';
      state.overlayOver = true;
    } else if (state.overlayOver) {
      overlay.innerHTML = "";
      state.overlayOver = false;
    }
  }

  function updateEffects(dt) {
    var i;
    for (i = state.explosions.length - 1; i >= 0; i--) {
      state.explosions[i].age += dt;
      if (state.explosions[i].age >= state.explosions[i].life) {
        state.explosions.splice(i, 1);
      }
    }
    for (i = state.particles.length - 1; i >= 0; i--) {
      var p = state.particles[i];
      p.age += dt;
      p.vy += 12 * dt;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      if (p.age >= p.life) {
        state.particles.splice(i, 1);
      }
    }
    for (i = state.popups.length - 1; i >= 0; i--) {
      state.popups[i].age += dt;
      if (state.popups[i].age >= state.popups[i].life) {
        state.popups.splice(i, 1);
      }
    }
  }

  // View model ------------------------------------------------------------

  function buildView(alpha) {
    var prev = state.prev || state.curr;
    var curr = state.curr;
    if (!curr) {
      return null;
    }

    var prevAliens = indexBy(prev.aliens, alienKey);
    var aliens = (curr.aliens || []).map(function (a) {
      var p = prevAliens[alienKey(a)];
      return {
        row: a.row,
        col: a.col,
        x: p ? lerp(p.x, a.x, alpha) : a.x,
        y: p ? lerp(p.y, a.y, alpha) : a.y
      };
    });

    var prevBullets = indexBy(prev.playerBullets, function (b) { return b.id; });
    var bullets = (curr.playerBullets || []).map(function (b) {
      var p = prevBullets[b.id];
      return { id: b.id, x: p ? lerp(p.x, b.x, alpha) : b.x, y: p ? lerp(p.y, b.y, alpha) : b.y };
    });

    var prevBombs = indexBy(prev.alienBombs, function (b) { return b.id; });
    var bombs = (curr.alienBombs || []).map(function (b) {
      var p = prevBombs[b.id];
      return { id: b.id, x: p ? lerp(p.x, b.x, alpha) : b.x, y: p ? lerp(p.y, b.y, alpha) : b.y };
    });

    var ufo = null;
    if (curr.ufo) {
      var pu = prev.ufo && prev.ufo.id === curr.ufo.id ? prev.ufo : curr.ufo;
      ufo = {
        x: lerp(pu.x, curr.ufo.x, alpha),
        y: lerp(pu.y, curr.ufo.y, alpha)
      };
    }

    var prevDrops = indexBy(prev.powerUps, function (p) { return p.id; });
    var drops = (curr.powerUps || []).map(function (p) {
      var pp = prevDrops[p.id];
      return { id: p.id, x: pp ? lerp(pp.x, p.x, alpha) : p.x, y: pp ? lerp(pp.y, p.y, alpha) : p.y };
    });

    var player;
    if (prev.player && curr.player) {
      player = {
        x: lerp(prev.player.x, curr.player.x, alpha),
        y: lerp(prev.player.y, curr.player.y, alpha)
      };
    } else {
      player = curr.player;
    }

    return {
      player: player,
      aliens: aliens,
      bullets: bullets,
      bombs: bombs,
      ufo: ufo,
      drops: drops,
      bunkers: curr.bunkers || [],
      phase: curr.formationPhase || 0
    };
  }

  // Drawing ---------------------------------------------------------------

  function drawStars(time) {
    for (var i = 0; i < state.stars.length; i++) {
      var s = state.stars[i];
      var alpha = 0.18 + 0.5 * Math.abs(Math.sin(time * s.speed + s.phase));
      ctx.fillStyle = "rgba(180, 255, 220, " + alpha.toFixed(3) + ")";
      ctx.fillRect(s.x * canvas.width, s.y * canvas.height, s.size, s.size);
    }
  }

  function drawBunkers(bunkers) {
    ctx.shadowBlur = 0;
    for (var bi = 0; bi < bunkers.length; bi++) {
      var b = bunkers[bi];
      for (var row = 0; row < b.height; row++) {
        for (var col = 0; col < b.width; col++) {
          if (!b.cells[row * b.width + col]) {
            continue;
          }
          var x = (b.x + col) * CELL;
          var y = (b.y + row) * CELL;
          var shade = row === 0 ? "#7dff9b" : "#3fdd68";
          ctx.fillStyle = shade;
          ctx.fillRect(x + 1, y + 1, CELL - 2, CELL - 2);
          ctx.fillStyle = "rgba(0, 20, 8, 0.35)";
          ctx.fillRect(x + 3, y + 3, CELL - 6, CELL - 6);
        }
      }
    }
  }

  function drawAliens(aliens, phase) {
    var frame = Math.abs(phase) % 2;
    for (var i = 0; i < aliens.length; i++) {
      var a = aliens[i];
      var kind = alienKind(a.row);
      var sprite = ALIEN_SPRITES[kind][frame];
      var scale = spriteScale(2.2, sprite[0].length);
      drawSprite(
        sprite,
        (a.x + 0.5) * CELL,
        (a.y + 0.5) * CELL,
        scale,
        alienColor(a.row),
        5
      );
    }
  }

  function drawPlayer(player) {
    var scale = spriteScale(2.8, SHIP_SPRITE[0].length);
    drawSprite(
      SHIP_SPRITE,
      (player.x + 0.5) * CELL,
      (player.y + 0.5) * CELL,
      scale,
      "#6ff7ff",
      12
    );
  }

  function drawBullets(bullets) {
    for (var i = 0; i < bullets.length; i++) {
      var b = bullets[i];
      var x = (b.x + 0.5) * CELL;
      var y = (b.y + 0.5) * CELL;
      ctx.shadowColor = "#ffffff";
      ctx.shadowBlur = 14;
      ctx.fillStyle = "#eaffff";
      ctx.fillRect(x - 2, y - 8, 4, 16);
      ctx.shadowBlur = 0;
    }
  }

  function drawBombs(bombs) {
    for (var i = 0; i < bombs.length; i++) {
      var b = bombs[i];
      var x = (b.x + 0.5) * CELL;
      var y = (b.y + 0.5) * CELL;
      ctx.shadowColor = "#ff5a5a";
      ctx.shadowBlur = 12;
      ctx.fillStyle = "#ff8a8a";
      ctx.fillRect(x - 2.5, y - 7, 5, 14);
      ctx.fillStyle = "#ff2e2e";
      ctx.fillRect(x - 1, y - 5, 2, 10);
      ctx.shadowBlur = 0;
    }
  }

  function drawUFO(ufo) {
    if (!ufo) {
      return;
    }
    var scale = spriteScale(3.2, UFO_SPRITE[0].length);
    drawSprite(
      UFO_SPRITE,
      (ufo.x + 0.5) * CELL,
      (ufo.y + 0.5) * CELL,
      scale,
      "#ffd84d",
      16
    );
  }

  function drawPowerUps(drops) {
    for (var i = 0; i < drops.length; i++) {
      var d = drops[i];
      var x = (d.x + 0.5) * CELL;
      var y = (d.y + 0.5) * CELL;
      ctx.shadowColor = "#ffe27a";
      ctx.shadowBlur = 16;
      ctx.fillStyle = "#fff2b0";
      ctx.beginPath();
      ctx.moveTo(x, y - 12);
      ctx.lineTo(x + 11, y);
      ctx.lineTo(x, y + 12);
      ctx.lineTo(x - 11, y);
      ctx.closePath();
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.fillStyle = "#7a5a00";
      ctx.font = "bold " + Math.round(CELL * 0.8) + "px monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("R", x, y + 1);
    }
  }

  function drawEffects() {
    var i;
    for (i = 0; i < state.explosions.length; i++) {
      var e = state.explosions[i];
      var t = e.age / e.life;
      var alpha = 1 - t;
      var radius = (0.4 + t * e.radius) * CELL;
      ctx.strokeStyle = e.color;
      ctx.globalAlpha = Math.max(0, alpha);
      ctx.lineWidth = Math.max(1, (1 - t) * 4);
      ctx.beginPath();
      ctx.arc((e.x + 0.5) * CELL, (e.y + 0.5) * CELL, radius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }
    for (i = 0; i < state.particles.length; i++) {
      var p = state.particles[i];
      var pt = p.age / p.life;
      ctx.globalAlpha = Math.max(0, 1 - pt);
      ctx.fillStyle = p.color;
      ctx.fillRect((p.x + 0.5) * CELL, (p.y + 0.5) * CELL, p.size, p.size);
      ctx.globalAlpha = 1;
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = "bold " + Math.round(CELL * 0.9) + "px monospace";
    for (i = 0; i < state.popups.length; i++) {
      var pop = state.popups[i];
      var t2 = pop.age / pop.life;
      ctx.globalAlpha = Math.max(0, 1 - t2);
      ctx.fillStyle = "#ffe27a";
      ctx.fillText(pop.text, (pop.x + 0.5) * CELL, (pop.y + 0.5 - t2 * 2) * CELL);
      ctx.globalAlpha = 1;
    }
  }

  function draw(time) {
    var shakeX = 0;
    var shakeY = 0;
    if (time < state.shakeUntil) {
      var remain = (state.shakeUntil - time) / 0.4;
      var magnitude = state.shakeMagnitude * remain * CELL;
      shakeX = (Math.random() * 2 - 1) * magnitude;
      shakeY = (Math.random() * 2 - 1) * magnitude;
    }

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    var gradient = ctx.createLinearGradient(0, 0, 0, canvas.height);
    gradient.addColorStop(0, "#020a06");
    gradient.addColorStop(1, "#000000");
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    ctx.save();
    ctx.translate(shakeX, shakeY);

    drawStars(time);

    var view = buildView(currentAlpha());
    if (view) {
      drawBunkers(view.bunkers);
      drawAliens(view.aliens, view.phase);
      drawPlayer(view.player);
      drawBullets(view.bullets);
      drawBombs(view.bombs);
      drawUFO(view.ufo);
      drawPowerUps(view.drops);
      drawEffects();
    }

    ctx.restore();
  }

  function currentAlpha() {
    if (!state.curr || state.curr === state.prev) {
      return 1;
    }
    var tick = state.curr.tickMs || 50;
    return clamp((performance.now() - state.currTime) / tick, 0, 1);
  }

  // Main loop -------------------------------------------------------------

  var lastFrame = performance.now();
  function loop(now) {
    var dt = Math.min(0.1, (now - lastFrame) / 1000);
    lastFrame = now;
    updateEffects(dt);
    draw(now / 1000);
    window.requestAnimationFrame(loop);
  }

  window.SpaceRender = {
    pushSnapshot: pushSnapshot,
    reset: reset
  };

  window.requestAnimationFrame(loop);
})();
