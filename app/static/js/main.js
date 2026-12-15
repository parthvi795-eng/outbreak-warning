(function () {
  const $ = window.jQuery;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = document.documentElement;

  /* ---------- BLUR TEXT: words fade from blurred to sharp ---------- */
  const SEL = ".bname, .lbl, .page-head p, .panel-title h2, .stat-l, .hero-k, .hero-state, .hero-msg, " +
              ".res-kicker, .dh, .prose p, .prose li, .err-page p, .empty-state, .mh-txt";
  const SKIP = ["SCRIPT", "STYLE", "SVG", "CANVAS", "SELECT", "OPTION", "INPUT", "TEXTAREA", "BUTTON"];
  const io = new IntersectionObserver((entries) => {
    entries.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
  }, { rootMargin: "0px 0px -4% 0px" });

  function split(el) {
    if (!el || el.dataset.bt) return;
    el.dataset.bt = "1";
    let i = 0;
    (function walk(node) {
      [...node.childNodes].forEach((n) => {
        if (n.nodeType === 3) {
          if (!n.textContent.trim()) return;
          const frag = document.createDocumentFragment();
          n.textContent.split(/(\s+)/).forEach((p) => {
            if (!p) return;
            if (/^\s+$/.test(p)) { frag.appendChild(document.createTextNode(p)); return; }
            const s = document.createElement("span");
            s.className = "bw";
            s.textContent = p;
            s.style.setProperty("--d", Math.min(i++ * 55, 900) + "ms");
            frag.appendChild(s);
          });
          n.replaceWith(frag);
        } else if (n.nodeType === 1 && !SKIP.includes(n.tagName.toUpperCase()) && !n.classList.contains("bw")) {
          walk(n);
        }
      });
    })(el);
    el.classList.add("bt");
    io.unobserve(el);
    io.observe(el);
  }
  const blurAll = (scope) => scope.querySelectorAll(SEL).forEach(split);

  /* ---------- Masked Heading (video if present, otherwise animated mesh) ---------- */
  function mask(el) {
    const tn = [...el.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
    if (!tn) return;
    const wrap = document.createElement("span");
    wrap.className = "mh";
    const bg = document.createElement("span");
    bg.className = "mh-bg";
    bg.innerHTML = '<i class="mesh"></i>';
    const v = document.createElement("video");
    if (root.dataset.video) v.src = "/static/video/bg.mp4";
    v.muted = true; v.loop = true; v.autoplay = true; v.playsInline = true;
    v.setAttribute("aria-hidden", "true");
    v.addEventListener("error", () => v.remove());
    v.addEventListener("canplay", () => v.classList.add("on"));
    bg.appendChild(v);
    const t = document.createElement("span");
    t.className = "mh-txt";
    t.textContent = tn.textContent.trim();
    wrap.append(bg, t);
    el.replaceChild(wrap, tn);
    v.play().catch(() => {});
  }
  document.querySelectorAll(".page-head h1, .err-page h1, .err-code").forEach(mask);

  /* ---------- Select2 + Flatpickr ---------- */
  $("select.sel").each(function () { $(this).select2({ width: "100%", minimumResultsForSearch: 6 }); });
  $(document).on("select2:select", "select", (e) => e.target.dispatchEvent(new Event("change", { bubbles: true })));
  if (window.flatpickr) {
    flatpickr("input[type=date]", { dateFormat: "Y-m-d", altInput: true, altFormat: "d M Y", altInputClass: "inp",
      disableMobile: true, animate: true, allowInput: false });
  }

  window.ui = {
    sync(id) { $("#" + id).trigger("change.select2"); },
    setDate(id, v) {
      const el = document.getElementById(id);
      if (!el) return;
      if (el._flatpickr) el._flatpickr.setDate(v || null, false); else el.value = v || "";
    },
    blur(el) { if (!el) return; delete el.dataset.bt; el.classList.remove("in", "bt"); split(el); },
  };

  /* ---------- count-up + tile stagger ---------- */
  function countUp(el) {
    if (el.dataset.cu) return;
    el.dataset.cu = "1";
    if (reduce) return;
    const m = el.textContent.trim().match(/^([+-]?)([\d,]*\.?\d+)(%?)$/);
    if (!m) return;
    const end = parseFloat(m[2].replace(/,/g, ""));
    const dec = (m[2].split(".")[1] || "").length, comma = m[2].includes(",");
    const t0 = performance.now(), dur = 900;
    (function step(t) {
      const k = Math.min(1, (t - t0) / dur), val = end * (1 - Math.pow(1 - k, 3));
      const s = comma ? val.toLocaleString(undefined, { minimumFractionDigits: dec, maximumFractionDigits: dec }) : val.toFixed(dec);
      el.textContent = m[1] + s + m[3];
      if (k < 1) requestAnimationFrame(step);
    })(t0);
  }
  const page = document.querySelector(".page");
  const run = () => {
    if (!page) return;
    blurAll(page);
    page.querySelectorAll(".stat-v").forEach(countUp);
    page.querySelectorAll(".tile").forEach((t, i) => { if (!t.dataset.i) { t.dataset.i = "1"; t.style.setProperty("--i", i); } });
  };
  blurAll(document);
  if (page) { new MutationObserver(run).observe(page, { childList: true, subtree: true }); run(); }

  /* ---------- cursor spotlight ---------- */
  document.addEventListener("pointermove", (e) => {
    const p = e.target.closest && e.target.closest(".panel, .stat");
    if (!p) return;
    const r = p.getBoundingClientRect();
    p.style.setProperty("--mx", e.clientX - r.left + "px");
    p.style.setProperty("--my", e.clientY - r.top + "px");
  });

  /* ---------- sidebar open / close ---------- */
  const mq = window.matchMedia("(max-width:991px)");
  const burger = document.getElementById("sbToggle");
  const scrim = document.getElementById("sideScrim");
  const nav = document.getElementById("sideNav");
  const ind = document.getElementById("navInd");

  function aria() {
    const open = mq.matches ? root.classList.contains("sb-open") : !root.classList.contains("sb-collapsed");
    if (burger) burger.setAttribute("aria-expanded", String(open));
  }
  function toggle() {
    if (mq.matches) root.classList.toggle("sb-open");
    else {
      const c = root.classList.toggle("sb-collapsed");
      try { localStorage.setItem("sb", c ? "1" : "0"); } catch (e) {}
    }
    aria();
    setTimeout(() => place(active()), 400);
  }
  [burger, document.getElementById("sbCollapse")].forEach((b) => b && b.addEventListener("click", toggle));
  if (scrim) scrim.addEventListener("click", () => { root.classList.remove("sb-open"); aria(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { root.classList.remove("sb-open"); aria(); } });
  mq.addEventListener("change", () => { root.classList.remove("sb-open"); aria(); place(active()); });
  aria();

  /* ---------- gliding highlight in the sidebar ---------- */
  const active = () => nav && nav.querySelector("a.on");
  function place(a) {
    if (!ind) return;
    if (!a) { ind.style.opacity = 0; return; }
    ind.style.opacity = 1;
    ind.style.top = a.offsetTop + "px";
    ind.style.height = a.offsetHeight + "px";
  }
  if (nav) {
    nav.querySelectorAll("a").forEach((a) => {
      a.addEventListener("mouseenter", () => place(a));
      a.addEventListener("click", () => { if (mq.matches) root.classList.remove("sb-open"); });
    });
    nav.addEventListener("mouseleave", () => place(active()));
    place(active());
    requestAnimationFrame(() => requestAnimationFrame(() => ind && ind.classList.add("ready")));
    window.addEventListener("resize", () => place(active()));
    if (document.fonts) document.fonts.ready.then(() => place(active()));
  }
    /* ---------- navbar sky: mosquitoes + rain ---------- */
  const bar = document.querySelector(".topbar");
  if (bar && !reduce) {
    const MQ = '<svg viewBox="0 0 32 24"><g class="w"><ellipse cx="14" cy="7" rx="9" ry="3.2" fill="currentColor" opacity=".4"/></g>' +
      '<ellipse cx="15" cy="13" rx="8" ry="2.6" fill="currentColor"/><circle cx="24.5" cy="12.5" r="2.4" fill="currentColor"/>' +
      '<path d="M26.5 13.2 31 15.5" stroke="currentColor" stroke-width="1.1" stroke-linecap="round"/>' +
      '<path d="M11 15 8 21M14 15.5 12.5 22M17 15.5 18 22" stroke="currentColor" stroke-width="1" stroke-linecap="round"/></svg>';
    const sky = document.createElement("div");
    sky.className = "tb-sky";
    let html = "";
    [[8, 17, -4, 1], [30, 24, -13, 0.8], [42, 31, -22, 0.65]].forEach(([y, t, d, s], i) => {
      html += `<span class="mq mq${i}" style="--y:${y}px;--t:${t}s;--dl:${d}s;--s:${s}"><span class="mq-i">${MQ}</span></span>`;
    });
    for (let i = 0; i < 9; i++) {
      html += `<i class="drop" style="left:${6 + i * 11}%;--dl:${-(i * 0.45).toFixed(2)}s;--t:${(1.6 + (i % 3) * 0.5).toFixed(1)}s"></i>`;
    }
    sky.innerHTML = html;
    bar.prepend(sky);

    bar.addEventListener("pointermove", (e) => {
      sky.querySelectorAll(".mq").forEach((m) => {
        const r = m.getBoundingClientRect();
        const dx = r.left + r.width / 2 - e.clientX, dy = r.top + r.height / 2 - e.clientY;
        const dist = Math.hypot(dx, dy);
        const i = m.firstElementChild;
        if (dist < 90) {
          const k = (90 - dist) / dist;
          i.style.setProperty("--fx", dx * k * 0.9 + "px");
          i.style.setProperty("--fy", dy * k * 0.9 + "px");
        } else { i.style.setProperty("--fx", "0px"); i.style.setProperty("--fy", "0px"); }
      });
    });
    bar.addEventListener("pointerleave", () =>
      sky.querySelectorAll(".mq-i").forEach((i) => { i.style.setProperty("--fx", "0px"); i.style.setProperty("--fy", "0px"); }));
  }
})();