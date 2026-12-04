(() => {
  "use strict";

  const STORAGE_SNOW = "gini_frontend_snow_v1";
  const REDUCE_MOTION = Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);

  const canvas = document.createElement("canvas");
  canvas.id = "snowDropCanvas";
  canvas.className = "snow-canvas";
  canvas.setAttribute("aria-hidden", "true");
  document.body.prepend(canvas);

  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  let width = 0;
  let height = 0;
  let dpr = 1;
  let particles = [];
  let settledDrops = [];
  let rafId = 0;
  let enabled = false;

  const pointer = {
    x: -9999,
    y: -9999,
    vx: 0,
    vy: 0,
    active: false,
    timer: 0,
  };

  function isEnabledByPref() {
    const saved = localStorage.getItem(STORAGE_SNOW);
    if (saved === "off") return false;
    if (saved === "on") return true;
    return !REDUCE_MOTION;
  }

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const targetCount = width <= 768 ? 38 : 68;
    while (particles.length < targetCount) {
      particles.push(createFlake(true));
    }
    if (particles.length > targetCount) {
      particles.length = targetCount;
    }
  }

  let edgeSpawnTimer = 0;

  function createShoulderDrop(cRect, side, startAngle = 0) {
    // side: -1 = slips off left edge, +1 = slips off right edge
    const radius = Math.min(28, cRect.height * 0.5);
    const cornerCx = side < 0 ? cRect.left + radius : cRect.right - radius;
    const cornerCy = cRect.top + radius;
    return {
      state: startAngle > 0 ? "corner" : "slide",
      side,
      x: cornerCx + side * (startAngle > 0 ? Math.sin(startAngle) * radius : -(6 + Math.random() * Math.min(48, cRect.width * 0.14))),
      y: cRect.top - 0.5,
      r: 1.45 + Math.random() * 1.45,
      vx: side * (0.25 + Math.random() * 0.45),
      vy: 0,
      angle: startAngle,
      angVel: 0.032 + Math.random() * 0.025,
      alpha: 0.55 + Math.random() * 0.35,
      cornerOffset: (Math.random() - 0.3) * 2.2,
    };
  }

  function createFlake(randomY = false) {
    const depth = 0.4 + Math.random() * 0.9;
    return {
      x: Math.random() * (width || 1200),
      y: randomY ? Math.random() * (height || 800) : -12 - Math.random() * 40,
      r: (1.1 + Math.random() * 2.3) * (0.75 + depth * 0.35),
      vy: 0.38 + depth * 0.72,
      vx: (Math.random() - 0.5) * 0.25,
      baseAlpha: 0.24 + Math.random() * 0.46,
      phase: Math.random() * Math.PI * 2,
      swayAmp: 0.18 + Math.random() * 0.45,
      swaySpeed: 0.008 + Math.random() * 0.015,
      softTint: Math.random() < 0.22,
      liftVy: 0,
      liftVx: 0,
    };
  }

  function step() {
    if (!enabled || document.hidden) {
      rafId = 0;
      return;
    }

    ctx.clearRect(0, 0, width, height);
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const radiusSq = 135 * 135;
    const composer = document.getElementById("composerBox");
    const cRect = composer && composer.offsetParent !== null ? composer.getBoundingClientRect() : null;

    for (let i = 0; i < particles.length; i++) {
      const f = particles[i];
      f.phase += f.swaySpeed;

      // Antigravity cursor field: nearby flakes catch upward buoyancy + soft drift
      if (pointer.active) {
        const dx = f.x - pointer.x;
        const dy = f.y - pointer.y;
        const d2 = dx * dx + dy * dy;
        if (d2 < radiusSq && d2 > 1) {
          const dist = Math.sqrt(d2);
          const force = (1 - dist / 135) * 0.55;
          f.liftVy -= force * 0.65;
          f.liftVx += ((dx / dist) * force * 0.55) + (pointer.vx * force * 0.035);
        }
      }

      f.liftVx *= 0.94;
      f.liftVy *= 0.93;

      f.x += f.vx + Math.sin(f.phase) * f.swayAmp + f.liftVx;
      f.y += f.vy + f.liftVy;

      // Flakes landing on the top rim of the composer slide gently toward the nearest side and spill off
      if (
        cRect &&
        f.vy + f.liftVy > 0.1 &&
        f.x >= cRect.left + 8 &&
        f.x <= cRect.right - 8 &&
        f.y >= cRect.top - 4 &&
        f.y <= cRect.top + 6
      ) {
        if (settledDrops.length < 32) {
          const midX = (cRect.left + cRect.right) * 0.5;
          const side = f.x < midX ? -1 : 1;
          const drop = createShoulderDrop(cRect, side, 0);
          drop.x = f.x;
          drop.r = Math.min(2.6, Math.max(1.25, f.r));
          settledDrops.push(drop);
        }
        particles[i] = createFlake(false);
        continue;
      }

      if (f.y > height + 16) {
        particles[i] = createFlake(false);
        continue;
      }
      if (f.y < -60) {
        f.y = -12;
        f.liftVy = 0;
      }
      if (f.x < -16) f.x = width + 14;
      else if (f.x > width + 16) f.x = -14;

      const twinkle = 0.8 + 0.2 * Math.sin(f.phase * 1.7);
      const a = Math.min(0.9, f.baseAlpha * twinkle);

      let fill;
      if (isDark) {
        fill = f.softTint
          ? `rgba(212, 212, 212, ${(a * 0.6).toFixed(3)})`
          : `rgba(255, 255, 255, ${(a * 0.85).toFixed(3)})`;
      } else {
        fill = f.softTint
          ? `rgba(10, 10, 10, ${(a * 0.28).toFixed(3)})`
          : `rgba(82, 82, 82, ${(a * 0.48).toFixed(3)})`;
      }

      if (f.r >= 2.2) {
        const g = ctx.createRadialGradient(f.x, f.y, 0, f.x, f.y, f.r * 2.1);
        g.addColorStop(0, fill);
        g.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r * 2.1, 0, Math.PI * 2);
        ctx.fill();
      } else {
        ctx.fillStyle = fill;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // Periodically shed subtle snow droplets symmetrically from both left & right shoulders of composerBox
    if (cRect && cRect.width > 80) {
      edgeSpawnTimer += 1;
      if (edgeSpawnTimer >= 24 && settledDrops.length < 24) {
        edgeSpawnTimer = 0;
        const side = Math.random() < 0.5 ? -1 : 1;
        settledDrops.push(createShoulderDrop(cRect, side, 0.04));
        if (Math.random() < 0.45 && settledDrops.length < 24) {
          settledDrops.push(createShoulderDrop(cRect, -side, 0.04));
        }
      }
    }

    // Animate snow droplets sliding along top -> curving down both rounded edges -> falling off the sides
    const cornerR = cRect ? Math.min(28, cRect.height * 0.5) : 28;
    for (let j = settledDrops.length - 1; j >= 0; j--) {
      const s = settledDrops[j];
      if (!cRect) {
        settledDrops.splice(j, 1);
        continue;
      }

      const cornerCx = s.side < 0 ? cRect.left + cornerR : cRect.right - cornerR;
      const cornerCy = cRect.top + cornerR;

      if (s.state === "slide") {
        s.vx += s.side * 0.032;
        s.x += s.vx;
        s.y = cRect.top - 0.6 + s.cornerOffset * 0.35;
        if ((s.side < 0 && s.x <= cornerCx) || (s.side > 0 && s.x >= cornerCx)) {
          s.state = "corner";
          s.angle = 0.02;
        }
      } else if (s.state === "corner") {
        s.angle += s.angVel * (1 + Math.sin(s.angle) * 0.9);
        const effR = cornerR + 1.2 + s.cornerOffset * 0.45;
        s.x = cornerCx + s.side * Math.sin(s.angle) * effR;
        s.y = cornerCy - Math.cos(s.angle) * effR;
        if (s.angle >= Math.PI * 0.52) {
          s.state = "fall";
          s.vx = s.side * (0.35 + Math.random() * 0.35);
          s.vy = 0.7 + Math.random() * 0.45;
        }
      } else {
        s.vy = Math.min(2.6, s.vy + 0.045);
        s.vx *= 0.985;
        s.x += s.vx + Math.sin(s.y * 0.06) * 0.12;
        s.y += s.vy;
        if (s.y > cRect.bottom + 14) {
          s.alpha -= 0.025;
        }
        if (s.y > height + 18 || s.alpha <= 0) {
          settledDrops.splice(j, 1);
          continue;
        }
      }

      const a = Math.max(0, Math.min(0.92, s.alpha));
      if (isDark) {
        ctx.fillStyle = `rgba(255, 255, 255, ${a.toFixed(3)})`;
      } else {
        ctx.fillStyle = `rgba(38, 38, 38, ${(a * 0.48).toFixed(3)})`;
      }
      ctx.beginPath();
      if (s.state === "fall") {
        // Slightly elongated teardrop feel while slipping off the side
        ctx.ellipse(s.x, s.y, s.r * 0.85, s.r * 1.35, 0, 0, Math.PI * 2);
      } else {
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
      }
      ctx.fill();
    }

    rafId = window.requestAnimationFrame(step);
  }

  function syncToggleUi() {
    document.documentElement.classList.toggle("snow-active", enabled);
    const btn = document.getElementById("snowToggleBtn");
    if (!btn) return;
    btn.classList.toggle("is-active", enabled);
    btn.setAttribute("aria-pressed", enabled ? "true" : "false");
    btn.title = enabled ? "Turn snow drops off" : "Turn snow drops on";
  }

  function startSnow() {
    enabled = true;
    canvas.hidden = false;
    syncToggleUi();
    if (!rafId && !document.hidden) {
      rafId = window.requestAnimationFrame(step);
    }
  }

  function stopSnow() {
    enabled = false;
    settledDrops = [];
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
    ctx.clearRect(0, 0, width, height);
    canvas.hidden = true;
    syncToggleUi();
  }

  function toggleSnow() {
    if (enabled) {
      localStorage.setItem(STORAGE_SNOW, "off");
      stopSnow();
    } else {
      localStorage.setItem(STORAGE_SNOW, "on");
      startSnow();
    }
  }

  window.addEventListener("resize", resize, { passive: true });
  window.addEventListener("pointermove", (e) => {
    pointer.vx = e.clientX - (pointer.active ? pointer.x : e.clientX);
    pointer.vy = e.clientY - (pointer.active ? pointer.y : e.clientY);
    pointer.x = e.clientX;
    pointer.y = e.clientY;
    pointer.active = true;
    window.clearTimeout(pointer.timer);
    pointer.timer = window.setTimeout(() => {
      pointer.active = false;
      pointer.vx = 0;
      pointer.vy = 0;
    }, 600);
  }, { passive: true });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && enabled && !rafId) {
      rafId = window.requestAnimationFrame(step);
    }
  });

  document.getElementById("snowToggleBtn")?.addEventListener("click", toggleSnow);

  resize();
  if (isEnabledByPref()) startSnow();
  else stopSnow();
})();
