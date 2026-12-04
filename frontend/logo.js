(() => {
  "use strict";

  const REDUCE_MOTION = Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  const TAU = Math.PI * 2;

  function makePrng(seed) {
    let s = seed >>> 0;
    return () => {
      s = (s + 0x6d2b79f5) | 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  // Modified Bernoulli lemniscate matching GINI's tilted 3D dotted infinity silhouette
  function curvePoint(t) {
    const s = Math.sin(t);
    const c = Math.cos(t);
    const denom = 1 + s * s;
    const x = c / denom;
    const lobeScale = 1.24 * (1 + 0.085 * c);
    const y = ((s * c) / denom) * lobeScale - 0.025 * Math.sin(t * 2 + 0.5);
    return { x, y };
  }

  function curveFrame(t) {
    const eps = 0.002;
    const p1 = curvePoint(t - eps);
    const p2 = curvePoint(t + eps);
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const len = Math.hypot(dx, dy) || 1;
    const tx = dx / len;
    const ty = dy / len;
    // Perpendicular unit normal
    return { p: curvePoint(t), nx: -ty, ny: tx };
  }

  function ribbonSignedWidth(t) {
    // Twists between crisp condensed ridge (bottom-left diagonal / outer rim) and misty wide band (right lobe / crossover)
    const twist = Math.sin(1.5 * t + 0.45);
    const flare = 0.032 + 0.118 * Math.pow(Math.abs(twist), 0.9);
    return twist >= 0 ? flare : -flare * 0.72;
  }

  function ridgeOffset(t) {
    // Subtle crisp leading ridge bias inside the ribbon
    return -0.018 * Math.cos(t + 0.4);
  }

  function buildDotCloud(count, seed) {
    const rng = makePrng(seed);
    const dots = [];
    for (let i = 0; i < count; i++) {
      const t = rng() * TAU;
      const { p, nx, ny } = curveFrame(t);
      const rw = ribbonSignedWidth(t);
      const ridge = ridgeOffset(t);
      const roll = rng();

      let offset;
      let rFactor;
      let alpha;

      if (roll < 0.46) {
        // High-density crisp glowing ridge spine
        const gauss = (rng() + rng() - 1) * 0.016;
        offset = ridge + gauss;
        rFactor = 0.85 + rng() * 0.45;
        alpha = 0.58 + rng() * 0.36;
      } else if (roll < 0.88) {
        // 3D twisted ribbon stipple sheet
        const band = Math.pow(rng(), 1.45);
        const jitter = (rng() - 0.5) * 0.018;
        offset = ridge + band * rw + jitter;
        rFactor = 0.65 + rng() * 0.55;
        alpha = (0.2 + rng() * 0.48) * (1 - band * 0.52);
      } else {
        // Soft stardust outer halo scatter
        const spread = (rng() - 0.5) * 0.24;
        offset = ridge + spread;
        rFactor = 0.5 + rng() * 0.45;
        alpha = 0.09 + rng() * 0.2;
      }

      dots.push({
        t,
        x: p.x + nx * offset,
        y: p.y + ny * offset,
        rFactor,
        alpha,
        phase: rng() * TAU,
      });
    }
    return dots;
  }

  const VARIANT_CONFIG = {
    hero: { width: 148, height: 68, dots: 920, dotSize: 1.08, speed: 0.22, tailFrac: 0.26, lineWidth: 1.55, seed: 4109 },
    brand: { width: 34, height: 18, dots: 150, dotSize: 0.72, speed: 0.2, tailFrac: 0.28, lineWidth: 1.1, seed: 2041 },
    avatar: { width: 32, height: 18, dots: 145, dotSize: 0.7, speed: 0.16, tailFrac: 0.25, lineWidth: 1.05, seed: 7317 },
    thinking: { width: 36, height: 18, dots: 180, dotSize: 0.76, speed: 0.62, tailFrac: 0.34, lineWidth: 1.35, seed: 8821 },
  };

  // Pre-build shared dot clouds per variant
  const CLOUDS = {};
  for (const [key, cfg] of Object.entries(VARIANT_CONFIG)) {
    CLOUDS[key] = buildDotCloud(cfg.dots, cfg.seed);
  }

  // Cyclic distance behind leading beam head (0 at head, +tailLen at back of beam)
  function behindDistance(t, headT) {
    let d = headT - t;
    while (d < 0) d += TAU;
    while (d >= TAU) d -= TAU;
    return d;
  }

  const instances = new Set();
  let rafId = 0;

  function renderInstance(inst, nowSec) {
    const { canvas, ctx, cfg, dots } = inst;
    const rectW = cfg.width;
    const rectH = cfg.height;
    const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
    const targetW = Math.round(rectW * dpr);
    const targetH = Math.round(rectH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
      canvas.style.width = `${rectW}px`;
      canvas.style.height = `${rectH}px`;
    }

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rectW, rectH);

    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const mode = inst.mode; // "idle" | "alive" | "thinking" | "streaming"

    const scaleX = rectW * 0.415;
    const scaleY = rectH * 0.74;
    const cx = rectW * 0.5;
    const cy = rectH * 0.5;

    let speedMult = 1;
    let glowBoost = 1;
    let tailFrac = cfg.tailFrac;
    if (mode === "thinking") {
      speedMult = inst.variant === "thinking" ? 1 : 2.9;
      glowBoost = 1.45;
      tailFrac = 0.35;
    } else if (mode === "streaming") {
      speedMult = 2.0;
      glowBoost = 1.25;
      tailFrac = 0.3;
    } else if (mode === "idle") {
      speedMult = 0;
      glowBoost = 0.65;
    }

    const animate = !REDUCE_MOTION && mode !== "idle";
    const headT = animate
      ? (((nowSec * cfg.speed * speedMult + inst.phaseOffset) % 1) + 1) % 1 * TAU
      : 4.18; // Resting highlight along lower-left diagonal like reference image
    const tailAngle = TAU * tailFrac;

    const baseRgb = isDark ? "255, 255, 255" : "10, 10, 10";

    // Layer 1: Stippled Infinity Dots + Traveling Illumination
    for (let i = 0; i < dots.length; i++) {
      const d = dots[i];
      const px = cx + d.x * scaleX;
      const py = cy + d.y * scaleY;

      const dist = behindDistance(d.t, headT);
      const beamProx = dist < tailAngle ? Math.pow(1 - dist / tailAngle, 1.8) : 0;
      const headHalo = dist < 0.24 ? 1 - dist / 0.24 : 0;
      const breathe = animate ? 0.88 + 0.12 * Math.sin(nowSec * 2.1 + d.phase) : 1;

      const alpha = Math.min(0.98, (d.alpha * breathe + beamProx * 0.45 * glowBoost + headHalo * 0.22));
      const r = cfg.dotSize * d.rFactor * (1 + beamProx * 0.32);

      ctx.fillStyle = `rgba(${baseRgb}, ${alpha.toFixed(3)})`;
      ctx.beginPath();
      ctx.arc(px, py, r, 0, TAU);
      ctx.fill();
    }

    // Layer 2: Thin Glowing Light Line Traveling Around the Infinity Curve
    const segments = mode === "thinking" || mode === "streaming" ? 30 : 24;
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    for (let s = 0; s < segments; s++) {
      const frac0 = s / segments;
      const frac1 = (s + 1) / segments;
      // frac = 0 is tail end, 1 is bright head
      const t0 = headT - (1 - frac0) * tailAngle;
      const t1 = headT - (1 - frac1) * tailAngle;
      const f0 = curveFrame(t0);
      const f1 = curveFrame(t1);
      const r0 = ridgeOffset(t0);
      const r1 = ridgeOffset(t1);

      const x0 = cx + (f0.p.x + f0.nx * r0) * scaleX;
      const y0 = cy + (f0.p.y + f0.ny * r0) * scaleY;
      const x1 = cx + (f1.p.x + f1.nx * r1) * scaleX;
      const y1 = cy + (f1.p.y + f1.ny * r1) * scaleY;

      const intensity = Math.pow(frac1, 1.9);

      // Razor-thin luminous beam filament with soft aura
      ctx.strokeStyle = isDark
        ? `rgba(255, 255, 255, ${(intensity * 0.22 * glowBoost).toFixed(3)})`
        : `rgba(10, 10, 10, ${(intensity * 0.2 * glowBoost).toFixed(3)})`;
      ctx.lineWidth = cfg.lineWidth * (2.2 + intensity * 0.9);
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.stroke();

      ctx.strokeStyle = isDark
        ? `rgba(255, 255, 255, ${Math.min(0.95, intensity * 0.92 * glowBoost).toFixed(3)})`
        : `rgba(255, 255, 255, ${Math.min(0.92, intensity * 0.88 * glowBoost).toFixed(3)})`;
      ctx.lineWidth = Math.max(0.55, cfg.lineWidth * (0.42 + intensity * 0.32));
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.stroke();
    }

    // Soft feathered leading light bloom on the beam head (no hard circle edge)
    const hf = curveFrame(headT);
    const hr = ridgeOffset(headT);
    const hx = cx + (hf.p.x + hf.nx * hr) * scaleX;
    const hy = cy + (hf.p.y + hf.ny * hr) * scaleY;
    const haloRadius = cfg.lineWidth * (mode === "idle" ? 2.6 : 4.8);

    const grad = ctx.createRadialGradient(hx, hy, 0, hx, hy, haloRadius);
    if (isDark) {
      grad.addColorStop(0, "rgba(255, 255, 255, 0.9)");
      grad.addColorStop(0.28, "rgba(255, 255, 255, 0.32)");
      grad.addColorStop(0.65, "rgba(255, 255, 255, 0.08)");
      grad.addColorStop(1, "rgba(255, 255, 255, 0)");
    } else {
      grad.addColorStop(0, "rgba(255, 255, 255, 0.88)");
      grad.addColorStop(0.26, "rgba(10, 10, 10, 0.36)");
      grad.addColorStop(0.65, "rgba(10, 10, 10, 0.08)");
      grad.addColorStop(1, "rgba(10, 10, 10, 0)");
    }
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(hx, hy, haloRadius, 0, TAU);
    ctx.fill();

    ctx.restore();
  }

  function hasLiveAnimations() {
    if (REDUCE_MOTION || document.hidden) return false;
    for (const inst of instances) {
      if (inst.el.isConnected && inst.mode !== "idle") return true;
    }
    return false;
  }

  function tick(ts) {
    const nowSec = ts * 0.001;
    let anyActive = false;

    for (const inst of Array.from(instances)) {
      if (!inst.el.isConnected) {
        instances.delete(inst);
        continue;
      }
      const hiddenEl = inst.el.closest("[hidden]") !== null;
      if (hiddenEl) continue;
      if (inst.mode !== "idle" || !inst.drawnOnce) {
        renderInstance(inst, nowSec);
        inst.drawnOnce = true;
      }
      if (inst.mode !== "idle") {
        anyActive = true;
      }
    }

    if (anyActive && !REDUCE_MOTION && !document.hidden) {
      rafId = window.requestAnimationFrame(tick);
    } else {
      rafId = 0;
    }
  }

  function ensureLoop() {
    if (!rafId && hasLiveAnimations()) {
      rafId = window.requestAnimationFrame(tick);
    }
  }

  function mountElement(el) {
    if (!el || el.__giniLogoInst) {
      if (el?.__giniLogoInst) {
        const nextMode = el.getAttribute("data-logo-mode");
        if (nextMode && el.__giniLogoInst.mode !== nextMode) {
          setMode(el, nextMode);
        }
      }
      return el?.__giniLogoInst || null;
    }

    const variant = VARIANT_CONFIG[el.getAttribute("data-gini-logo")] ? el.getAttribute("data-gini-logo") : "brand";
    const defaultMode = variant === "avatar" ? "idle" : "alive";
    const mode = el.getAttribute("data-logo-mode") || defaultMode;

    const canvas = document.createElement("canvas");
    canvas.className = "gini-logo-canvas";
    canvas.setAttribute("aria-hidden", "true");
    el.replaceChildren(canvas);

    const inst = {
      el,
      canvas,
      ctx: canvas.getContext("2d"),
      variant,
      mode,
      cfg: VARIANT_CONFIG[variant],
      dots: CLOUDS[variant],
      phaseOffset: variant === "hero" ? 0.65 : (instances.size * 0.17) % 1,
      drawnOnce: false,
    };

    if (!inst.ctx) return null;

    el.__giniLogoInst = inst;
    instances.add(inst);
    if (variant === "avatar") {
      el.addEventListener("mouseenter", () => {
        if (inst.mode === "idle") setMode(el, "alive");
      });
      el.addEventListener("mouseleave", () => {
        const msgEl = el.closest(".msg-ai");
        if (inst.mode === "alive" && !msgEl?.classList.contains("is-thinking") && !msgEl?.classList.contains("is-streaming")) {
          setMode(el, "idle");
        }
      });
    }
    renderInstance(inst, performance.now() * 0.001);
    inst.drawnOnce = true;
    ensureLoop();
    return inst;
  }

  function setMode(el, mode) {
    if (!el) return;
    el.setAttribute("data-logo-mode", mode);
    const inst = el.__giniLogoInst || mountElement(el);
    if (!inst) return;
    inst.mode = mode;
    renderInstance(inst, performance.now() * 0.001);
    inst.drawnOnce = true;
    ensureLoop();
  }

  function mountAll(root = document) {
    if (!root) return;
    root.querySelectorAll("[data-gini-logo]").forEach((el) => mountElement(el));
    ensureLoop();
  }

  function redrawAll() {
    const nowSec = performance.now() * 0.001;
    for (const inst of Array.from(instances)) {
      if (!inst.el.isConnected) {
        instances.delete(inst);
        continue;
      }
      renderInstance(inst, nowSec);
      inst.drawnOnce = true;
    }
    ensureLoop();
  }

  // Redraw whenever theme toggles between light and dark
  const themeObserver = new MutationObserver(() => redrawAll());
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden && rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    } else {
      redrawAll();
    }
  });

  window.GINILogo = {
    mountAll,
    mountElement,
    setMode,
    redrawAll,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => mountAll());
  } else {
    mountAll();
  }
})();
