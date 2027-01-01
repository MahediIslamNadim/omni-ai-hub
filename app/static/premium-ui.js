/* ==========================================================================
   OmniAI Hub v2.26.22 — Theme Engine, Brand Logo, Beginner Quick-Start Guide
   & Command Palette (Ctrl+K)
   Zero External Dependencies, Strict CSP 'self' Compatible
   ========================================================================== */
(function () {
  "use strict";

  const THEME_KEY = "omni_ui_theme";
  const ACCENT_KEY = "omni_ui_accent";
  const QUICKSTART_COLLAPSED_KEY = "omni_quickstart_collapsed";
  const VALID_ACCENTS = ["emerald", "ocean", "indigo", "graphite"];

  function initBrandLogo() {
    if (!document.querySelector('link[rel="icon"]')) {
      const fav = document.createElement("link");
      fav.rel = "icon";
      fav.type = "image/svg+xml";
      fav.href = "/static/favicon.svg";
      document.head.appendChild(fav);
    }
    if (!document.querySelector('link[rel="apple-touch-icon"]')) {
      const apple = document.createElement("link");
      apple.rel = "apple-touch-icon";
      apple.href = "/static/logo.svg";
      document.head.appendChild(apple);
    }
    document.querySelectorAll(".brand-badge").forEach((badge) => {
      if (badge.querySelector("img.brand-logo-img")) return;
      badge.textContent = "";
      badge.style.padding = "0";
      badge.style.overflow = "hidden";
      badge.style.background = "transparent";
      const img = document.createElement("img");
      img.src = "/static/logo.svg";
      img.alt = "OmniAI Hub Logo";
      img.className = "brand-logo-img";
      img.style.width = "100%";
      img.style.height = "100%";
      img.style.display = "block";
      img.style.objectFit = "cover";
      img.style.borderRadius = "inherit";
      badge.appendChild(img);
    });
  }

  function resolveInitialTheme() {
    try {
      const saved = window.localStorage.getItem(THEME_KEY);
      if (saved === "dark" || saved === "light") return saved;
    } catch (_) {
      /* ignore storage access errors */
    }
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      return "dark";
    }
    return "light";
  }

  function applyTheme(theme) {
    const mode = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", mode);
    try {
      window.localStorage.setItem(THEME_KEY, mode);
    } catch (_) {
      /* ignore */
    }
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      const label = btn.querySelector(".theme-label");
      const sunIcon = btn.querySelector(".icon-sun");
      const moonIcon = btn.querySelector(".icon-moon");
      if (label) label.textContent = mode === "dark" ? "Light" : "Dark";
      if (sunIcon) sunIcon.classList.toggle("hidden", mode !== "dark");
      if (moonIcon) moonIcon.classList.toggle("hidden", mode === "dark");
      btn.setAttribute("aria-label", mode === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode");
    }
  }

  function resolveInitialAccent() {
    try {
      const saved = window.localStorage.getItem(ACCENT_KEY);
      if (saved && VALID_ACCENTS.includes(saved)) return saved;
    } catch (_) {
      /* ignore */
    }
    return "emerald";
  }

  function applyAccent(accent) {
    const chosen = VALID_ACCENTS.includes(accent) ? accent : "emerald";
    document.documentElement.setAttribute("data-accent", chosen);
    try {
      window.localStorage.setItem(ACCENT_KEY, chosen);
    } catch (_) {
      /* ignore */
    }
    document.querySelectorAll("#accent-picker .accent-swatch").forEach((sw) => {
      sw.classList.toggle("active", sw.getAttribute("data-accent") === chosen);
    });
  }

  function initMobileBottomNav() {
    const mobileBtns = document.querySelectorAll("#mobile-bottom-nav .mobile-nav-btn[data-mobile-tab]");
    if (!mobileBtns.length) return;
    mobileBtns.forEach((mbtn) => {
      mbtn.addEventListener("click", () => {
        const tab = mbtn.getAttribute("data-mobile-tab");
        const target = document.querySelector(`.nav-item[data-tab="${tab}"]`);
        if (target) target.click();
      });
    });
    document.querySelectorAll(".nav-item[data-tab]").forEach((navBtn) => {
      navBtn.addEventListener("click", () => {
        const tab = navBtn.getAttribute("data-tab");
        mobileBtns.forEach((mbtn) => {
          mbtn.classList.toggle("active", mbtn.getAttribute("data-mobile-tab") === tab);
        });
      });
    });
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current === "dark" ? "light" : "dark");
  }

  /* --- Beginner-Friendly Navigation Tooltips & 4-Step Quick-Start Guide --- */
  const TAB_FRIENDLY_HINTS = {
    overview: "See today's summary, quick-start checklist, and master AI switch",
    inbox: "Read live customer messages and pause AI to reply yourself anytime",
    leads: "View saved customer bookings, phone numbers, and inquiries",
    comments: "Auto-reply to Facebook post comments and send private DMs",
    "ai-studio": "Connect your AI API key, choose a model, and customize reply style",
    "model-chat": "Test how your AI replies before customers see it",
    kb: "Add your business services, prices, address, and FAQs for accurate AI answers",
    channels: "Connect WhatsApp (Cloud API or QR) and Facebook Messenger",
    "team-backups": "Manage staff accounts and download safe database backups",
  };

  function applyBeginnerNavHints() {
    document.querySelectorAll(".nav-item[data-tab]").forEach((btn) => {
      const tab = btn.getAttribute("data-tab") || "";
      if (TAB_FRIENDLY_HINTS[tab] && !btn.getAttribute("title")) {
        btn.setAttribute("title", TAB_FRIENDLY_HINTS[tab]);
      }
    });
  }

  function navigateToTab(tabId) {
    const btn = document.querySelector(`.nav-item[data-tab="${tabId}"]`);
    if (btn) {
      btn.click();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  function readQuickStartCollapsed() {
    try {
      return window.localStorage.getItem(QUICKSTART_COLLAPSED_KEY) === "true";
    } catch (_) {
      return false;
    }
  }

  function saveQuickStartCollapsed(collapsed) {
    try {
      window.localStorage.setItem(QUICKSTART_COLLAPSED_KEY, collapsed ? "true" : "false");
    } catch (_) {
      /* ignore */
    }
  }

  async function safeFetchJson(url) {
    try {
      const res = await window.fetch(url, { credentials: "include" });
      if (!res.ok) return null;
      return await res.json();
    } catch (_) {
      return null;
    }
  }

  let quickStartRefreshFn = null;
  let quickStartExpandFn = null;

  function initBeginnerQuickStart() {
    applyBeginnerNavHints();
    const overview = document.getElementById("tab-overview");
    if (!overview || document.getElementById("beginner-quickstart-card")) return;

    const steps = [
      {
        id: "ai",
        num: 1,
        title: "Connect AI Brain",
        desc: "Add your AI API key & pick a model so your assistant can write replies.",
        cta: "Open AI Studio",
        tab: "ai-studio",
      },
      {
        id: "kb",
        num: 2,
        title: "Add Business Info",
        desc: "Save your services, prices, address & FAQs in the Knowledge Base.",
        cta: "Open Knowledge Base",
        tab: "kb",
      },
      {
        id: "channels",
        num: 3,
        title: "Connect Channels",
        desc: "Link WhatsApp or Facebook Messenger to receive customer messages.",
        cta: "Open Channels",
        tab: "channels",
      },
      {
        id: "inbox",
        num: 4,
        title: "Turn On & Watch Live",
        desc: "Enable Master AI Auto-Reply and test or monitor chats in Live Inbox.",
        cta: "Open Live Inbox",
        tab: "inbox",
      },
    ];

    const card = document.createElement("section");
    card.id = "beginner-quickstart-card";
    card.className = "card";
    card.setAttribute("aria-label", "Quick Start Setup Guide");
    card.style.marginBottom = "18px";
    card.style.padding = "18px 20px";
    card.style.borderRadius = "14px";
    card.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

    const header = document.createElement("div");
    header.style.display = "flex";
    header.style.flexWrap = "wrap";
    header.style.alignItems = "center";
    header.style.justifyContent = "space-between";
    header.style.gap = "12px";

    const titleWrap = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.style.display = "flex";
    titleRow.style.alignItems = "center";
    titleRow.style.flexWrap = "wrap";
    titleRow.style.gap = "10px";

    const title = document.createElement("h3");
    title.textContent = "Quick Start Guide (4 Easy Steps)";
    title.style.margin = "0";
    title.style.fontSize = "1.05rem";
    title.style.fontWeight = "700";

    const progressBadge = document.createElement("span");
    progressBadge.id = "quickstart-progress-badge";
    progressBadge.textContent = "Checking setup...";
    progressBadge.style.fontSize = "0.78rem";
    progressBadge.style.fontWeight = "600";
    progressBadge.style.padding = "3px 10px";
    progressBadge.style.borderRadius = "999px";
    progressBadge.style.background = "rgba(16, 185, 129, 0.14)";
    progressBadge.style.color = "var(--accent, #10b981)";

    titleRow.appendChild(title);
    titleRow.appendChild(progressBadge);

    const subtitle = document.createElement("p");
    subtitle.className = "muted small";
    subtitle.textContent =
      "New here? Follow these 4 simple steps to launch automatic AI replies — no coding or terminal needed.";
    subtitle.style.margin = "4px 0 0 0";

    titleWrap.appendChild(titleRow);
    titleWrap.appendChild(subtitle);

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.alignItems = "center";
    actions.style.gap = "8px";

    const checkBtn = document.createElement("button");
    checkBtn.type = "button";
    checkBtn.className = "btn btn-secondary btn-sm";
    checkBtn.textContent = "Refresh Status";

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.id = "quickstart-toggle-btn";
    toggleBtn.className = "btn btn-secondary btn-sm";

    actions.appendChild(checkBtn);
    actions.appendChild(toggleBtn);
    header.appendChild(titleWrap);
    header.appendChild(actions);

    const body = document.createElement("div");
    body.id = "quickstart-body";
    body.style.marginTop = "14px";

    const barTrack = document.createElement("div");
    barTrack.style.width = "100%";
    barTrack.style.height = "7px";
    barTrack.style.borderRadius = "999px";
    barTrack.style.background = "rgba(148, 163, 184, 0.22)";
    barTrack.style.overflow = "hidden";
    barTrack.style.marginBottom = "14px";

    const barFill = document.createElement("div");
    barFill.id = "quickstart-progress-fill";
    barFill.style.width = "0%";
    barFill.style.height = "100%";
    barFill.style.borderRadius = "999px";
    barFill.style.background = "var(--accent, #10b981)";
    barFill.style.transition = "width 0.3s ease";
    barTrack.appendChild(barFill);

    const grid = document.createElement("div");
    grid.style.display = "grid";
    grid.style.gridTemplateColumns = "repeat(auto-fit, minmax(210px, 1fr))";
    grid.style.gap = "12px";

    const stepNodes = {};
    steps.forEach((step) => {
      const box = document.createElement("div");
      box.setAttribute("data-quickstart-step", step.id);
      box.style.display = "flex";
      box.style.flexDirection = "column";
      box.style.justifyContent = "space-between";
      box.style.gap = "10px";
      box.style.padding = "14px";
      box.style.borderRadius = "12px";
      box.style.border = "1px solid var(--border, rgba(148,163,184,0.28))";
      box.style.background = "var(--surface-2, rgba(148,163,184,0.06))";

      const top = document.createElement("div");
      const pill = document.createElement("span");
      pill.textContent = "Step " + step.num;
      pill.style.display = "inline-block";
      pill.style.fontSize = "0.72rem";
      pill.style.fontWeight = "700";
      pill.style.padding = "2px 8px";
      pill.style.borderRadius = "999px";
      pill.style.marginBottom = "8px";
      pill.style.background = "rgba(148, 163, 184, 0.2)";

      const h4 = document.createElement("div");
      h4.textContent = step.title;
      h4.style.fontWeight = "700";
      h4.style.fontSize = "0.95rem";
      h4.style.marginBottom = "4px";

      const p = document.createElement("div");
      p.className = "muted small";
      p.textContent = step.desc;
      p.style.lineHeight = "1.45";

      top.appendChild(pill);
      top.appendChild(h4);
      top.appendChild(p);

      const goBtn = document.createElement("button");
      goBtn.type = "button";
      goBtn.className = "btn btn-secondary btn-sm";
      goBtn.textContent = step.cta;
      goBtn.style.alignSelf = "flex-start";
      goBtn.addEventListener("click", () => navigateToTab(step.tab));

      box.appendChild(top);
      box.appendChild(goBtn);
      grid.appendChild(box);
      stepNodes[step.id] = { box, pill, num: step.num };
    });

    body.appendChild(barTrack);
    body.appendChild(grid);
    card.appendChild(header);
    card.appendChild(body);
    overview.insertBefore(card, overview.firstChild);

    function setCollapsed(collapsed) {
      body.style.display = collapsed ? "none" : "block";
      toggleBtn.textContent = collapsed ? "Show Guide" : "Hide Guide";
      saveQuickStartCollapsed(collapsed);
    }

    setCollapsed(readQuickStartCollapsed());
    toggleBtn.addEventListener("click", () => {
      setCollapsed(body.style.display !== "none");
    });

    async function refreshStatus() {
      const [settings, kb, stats] = await Promise.all([
        safeFetchJson("/api/settings"),
        safeFetchJson("/api/kb"),
        safeFetchJson("/api/stats"),
      ]);
      if (!settings && !kb && !stats) {
        progressBadge.textContent = "Sign in to track progress";
        return;
      }
      const s = settings || {};
      const kbList = Array.isArray(kb) ? kb : kb && Array.isArray(kb.items) ? kb.items : [];
      const st = stats || {};
      const statusMap = {
        ai: Boolean((s.llm_api_key && String(s.llm_api_key).trim()) || (s.llm_model && String(s.llm_model).trim())),
        kb: kbList.length > 0,
        channels:
          s.whatsapp_enabled === "true" ||
          s.messenger_enabled === "true" ||
          s.wa_qr_enabled === "true" ||
          Boolean(s.whatsapp_access_token) ||
          Boolean(s.fb_page_access_token),
        inbox:
          s.ai_master_enabled === "true" ||
          Number(st.today_inbound || 0) > 0 ||
          Number(st.total_conversations || 0) > 0,
      };

      let doneCount = 0;
      Object.keys(stepNodes).forEach((key) => {
        const isDone = Boolean(statusMap[key]);
        if (isDone) doneCount += 1;
        const node = stepNodes[key];
        node.pill.textContent = isDone ? "Done" : "Step " + node.num;
        node.pill.style.background = isDone ? "rgba(16, 185, 129, 0.18)" : "rgba(148, 163, 184, 0.2)";
        node.pill.style.color = isDone ? "var(--accent, #10b981)" : "inherit";
        node.box.style.borderColor = isDone
          ? "rgba(16, 185, 129, 0.45)"
          : "var(--border, rgba(148,163,184,0.28))";
      });

      const pct = Math.round((doneCount / steps.length) * 100);
      barFill.style.width = pct + "%";
      progressBadge.textContent =
        doneCount === steps.length ? "All 4 Steps Ready!" : `${doneCount} / ${steps.length} Steps Done`;
    }

    quickStartRefreshFn = refreshStatus;
    quickStartExpandFn = () => {
      setCollapsed(false);
      navigateToTab("overview");
      refreshStatus();
    };

    checkBtn.addEventListener("click", refreshStatus);
    const globalRefresh = document.getElementById("refresh-btn");
    if (globalRefresh) globalRefresh.addEventListener("click", refreshStatus);
    const overviewBtn = document.querySelector('.nav-item[data-tab="overview"]');
    if (overviewBtn) overviewBtn.addEventListener("click", refreshStatus);
    const loginForm = document.getElementById("login-form");
    if (loginForm) {
      loginForm.addEventListener("submit", () => {
        window.setTimeout(refreshStatus, 900);
      });
    }

    refreshStatus();
  }

  /* --- Command Palette (Ctrl+K / Cmd+K) --- */
  function buildCommands() {
    const cmds = [];
    document.querySelectorAll(".nav-item[data-tab]").forEach((btn) => {
      if (btn.classList.contains("hidden") || btn.offsetParent === null) return;
      const tab = btn.getAttribute("data-tab") || "";
      const title = (btn.textContent || "").replace(/\s+/g, " ").trim();
      cmds.push({
        id: "tab:" + tab,
        label: title,
        group: "Navigate",
        run: () => btn.click(),
      });
    });

    document.querySelectorAll(".nav-link-external").forEach((link) => {
      if (link.classList.contains("hidden") || link.offsetParent === null) return;
      const href = link.getAttribute("href") || "";
      const title = (link.textContent || "").replace(/[↗\s]+/g, " ").trim();
      cmds.push({
        id: "ext:" + href,
        label: "Open " + title,
        group: "Suite",
        run: () => window.open(href, "_blank", "noopener"),
      });
    });

    cmds.push(
      {
        id: "action:quickstart",
        label: "Show Quick Start Guide (4 Easy Steps)",
        group: "Help",
        run: () => {
          if (quickStartExpandFn) quickStartExpandFn();
        },
      },
      {
        id: "action:theme",
        label: "Toggle Dark / Light Theme",
        group: "Appearance",
        run: toggleTheme,
      },
      {
        id: "accent:emerald",
        label: "Accent Colour: Clinical Emerald",
        group: "Appearance",
        run: () => applyAccent("emerald"),
      },
      {
        id: "accent:ocean",
        label: "Accent Colour: Ocean Blue",
        group: "Appearance",
        run: () => applyAccent("ocean"),
      },
      {
        id: "accent:indigo",
        label: "Accent Colour: Royal Indigo",
        group: "Appearance",
        run: () => applyAccent("indigo"),
      },
      {
        id: "accent:graphite",
        label: "Accent Colour: Warm Graphite",
        group: "Appearance",
        run: () => applyAccent("graphite"),
      },
      {
        id: "action:refresh",
        label: "Refresh Live Dashboard Data",
        group: "Action",
        run: () => {
          const r = document.getElementById("refresh-btn");
          if (r) r.click();
          if (quickStartRefreshFn) quickStartRefreshFn();
        },
      }
    );
    return cmds;
  }

  function initCommandPalette() {
    const backdrop = document.getElementById("cmdk-backdrop");
    const input = document.getElementById("cmdk-input");
    const list = document.getElementById("cmdk-list");
    const trigger = document.getElementById("cmdk-trigger-btn");
    if (!backdrop || !input || !list) return;

    let filtered = [];
    let activeIdx = 0;

    function renderList() {
      const q = (input.value || "").trim().toLowerCase();
      const all = buildCommands();
      filtered = q
        ? all.filter((c) => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q))
        : all;
      if (activeIdx >= filtered.length) activeIdx = Math.max(0, filtered.length - 1);

      list.innerHTML = "";
      if (!filtered.length) {
        const empty = document.createElement("div");
        empty.className = "muted small";
        empty.style.padding = "16px 12px";
        empty.textContent = "No matching commands found.";
        list.appendChild(empty);
        return;
      }

      filtered.forEach((cmd, idx) => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = "cmdk-item" + (idx === activeIdx ? " active" : "");
        const left = document.createElement("span");
        left.textContent = cmd.label;
        const right = document.createElement("span");
        right.className = "cmdk-item-meta";
        right.textContent = cmd.group;
        item.appendChild(left);
        item.appendChild(right);
        item.addEventListener("mouseenter", () => {
          activeIdx = idx;
          renderList();
        });
        item.addEventListener("click", () => {
          closePalette();
          cmd.run();
        });
        list.appendChild(item);
      });
    }

    function openPalette() {
      backdrop.classList.remove("hidden");
      input.value = "";
      activeIdx = 0;
      renderList();
      window.setTimeout(() => input.focus(), 10);
    }

    function closePalette() {
      backdrop.classList.add("hidden");
    }

    if (trigger) trigger.addEventListener("click", openPalette);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closePalette();
    });
    input.addEventListener("input", () => {
      activeIdx = 0;
      renderList();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (filtered.length) {
          activeIdx = (activeIdx + 1) % filtered.length;
          renderList();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (filtered.length) {
          activeIdx = (activeIdx - 1 + filtered.length) % filtered.length;
          renderList();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const chosen = filtered[activeIdx];
        if (chosen) {
          closePalette();
          chosen.run();
        }
      } else if (e.key === "Escape") {
        e.preventDefault();
        closePalette();
      }
    });

    document.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (backdrop.classList.contains("hidden")) openPalette();
        else closePalette();
      } else if (e.key === "Escape" && !backdrop.classList.contains("hidden")) {
        closePalette();
      }
    });
  }

  function boot() {
    initBrandLogo();
    applyTheme(resolveInitialTheme());
    applyAccent(resolveInitialAccent());
    const themeBtn = document.getElementById("theme-toggle-btn");
    if (themeBtn) themeBtn.addEventListener("click", toggleTheme);
    document.querySelectorAll("#accent-picker .accent-swatch").forEach((sw) => {
      sw.addEventListener("click", () => applyAccent(sw.getAttribute("data-accent")));
    });
    initMobileBottomNav();
    initBeginnerQuickStart();
    initCommandPalette();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
