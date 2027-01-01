/* ==========================================================================
   OmniAI Hub v2.26.23 — Theme Engine, Brand Logo, Beginner Quick-Start Guide,
   1-Click Setup Troubleshooter & Command Palette (Ctrl+K)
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
  let openTroubleshooterFn = null;

  /* --- Beginner-Friendly 1-Click Setup Troubleshooter & Plain-English Help --- */
  const BEGINNER_FAQS = [
    {
      q: "Why isn't the AI replying to customer messages?",
      a: "Check 3 quick things: (1) Master AI Auto-Reply switch is ON in Overview, (2) your AI API key & model are saved in AI Studio, and (3) WhatsApp or Messenger is enabled in Channels.",
      cta: "Check AI Studio",
      tab: "ai-studio",
    },
    {
      q: "How do I pause AI and reply to a customer myself?",
      a: "Open Live Inbox, select the customer's chat, and click the Pause AI / Human Takeover toggle. You can resume AI anytime with one click.",
      cta: "Open Live Inbox",
      tab: "inbox",
    },
    {
      q: "How do I teach the AI my prices, address & services?",
      a: "Go to Knowledge Base and add simple Question & Answer entries (or upload a CSV). The AI automatically reads those facts before replying.",
      cta: "Open Knowledge Base",
      tab: "kb",
    },
    {
      q: "How do I back up my chats and settings safely?",
      a: "Open Team & Backups to download a fresh database backup straight to your computer — no server commands required.",
      cta: "Open Team & Backups",
      tab: "team-backups",
    },
  ];

  function mapCheckToTab(check) {
    const haystack = [
      check && check.id,
      check && check.category,
      check && check.title,
      check && check.detail,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();

    if (/(llm|model|gemini|openai|groq|api_key|prompt|circuit)/.test(haystack)) {
      return { tab: "ai-studio", label: "Fix in AI Studio" };
    }
    if (/(kb|knowledge|faq|catalog)/.test(haystack)) {
      return { tab: "kb", label: "Fix in Knowledge Base" };
    }
    if (/(whatsapp|messenger|channel|webhook|bridge|meta|facebook|fb_)/.test(haystack)) {
      return { tab: "channels", label: "Fix in Channels" };
    }
    if (/(handoff|paused|dlq|delivery|inbox|reply)/.test(haystack)) {
      return { tab: "inbox", label: "Check Live Inbox" };
    }
    if (/(lead|order|sla|booking)/.test(haystack)) {
      return { tab: "leads", label: "Check Leads" };
    }
    if (/(backup|auth|staff|password|security|session|database|db)/.test(haystack)) {
      return { tab: "team-backups", label: "Open Team & Backups" };
    }
    return { tab: "overview", label: "Go to Overview" };
  }

  function initBeginnerTroubleshooter() {
    if (document.getElementById("beginner-troubleshooter-modal")) return;

    const backdrop = document.createElement("div");
    backdrop.id = "beginner-troubleshooter-modal";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-label", "1-Click Setup Troubleshooter");
    backdrop.style.position = "fixed";
    backdrop.style.inset = "0";
    backdrop.style.zIndex = "1200";
    backdrop.style.display = "none";
    backdrop.style.alignItems = "center";
    backdrop.style.justifyContent = "center";
    backdrop.style.padding = "16px";
    backdrop.style.background = "rgba(15, 23, 42, 0.62)";

    const dialog = document.createElement("div");
    dialog.className = "card";
    dialog.style.width = "100%";
    dialog.style.maxWidth = "680px";
    dialog.style.maxHeight = "86vh";
    dialog.style.overflowY = "auto";
    dialog.style.padding = "20px 22px";
    dialog.style.borderRadius = "16px";
    dialog.style.background = "var(--surface, #ffffff)";
    dialog.style.color = "var(--text, #0f172a)";
    dialog.style.border = "1px solid var(--border, rgba(148,163,184,0.3))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.alignItems = "flex-start";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "12px";
    topRow.style.marginBottom = "14px";

    const headText = document.createElement("div");
    const h3 = document.createElement("h3");
    h3.textContent = "1-Click Setup Troubleshooter & Help";
    h3.style.margin = "0";
    h3.style.fontSize = "1.1rem";
    h3.style.fontWeight = "700";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.textContent =
      "Automatically checks your AI, Knowledge Base, Channels & Inbox — and shows 1-click fixes in plain language.";
    sub.style.margin = "4px 0 0 0";
    headText.appendChild(h3);
    headText.appendChild(sub);

    const topActions = document.createElement("div");
    topActions.style.display = "flex";
    topActions.style.gap = "8px";

    const rerunBtn = document.createElement("button");
    rerunBtn.type = "button";
    rerunBtn.className = "btn btn-secondary btn-sm";
    rerunBtn.textContent = "Re-Check";

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.id = "troubleshooter-close-btn";
    closeBtn.className = "btn btn-secondary btn-sm";
    closeBtn.textContent = "Close";

    topActions.appendChild(rerunBtn);
    topActions.appendChild(closeBtn);
    topRow.appendChild(headText);
    topRow.appendChild(topActions);

    const summaryBar = document.createElement("div");
    summaryBar.id = "troubleshooter-summary";
    summaryBar.style.padding = "12px 14px";
    summaryBar.style.borderRadius = "12px";
    summaryBar.style.marginBottom = "14px";
    summaryBar.style.fontWeight = "600";
    summaryBar.style.fontSize = "0.92rem";
    summaryBar.style.background = "rgba(16, 185, 129, 0.12)";
    summaryBar.textContent = "Click Re-Check to scan your setup.";

    const issuesContainer = document.createElement("div");
    issuesContainer.id = "troubleshooter-issues";
    issuesContainer.style.display = "flex";
    issuesContainer.style.flexDirection = "column";
    issuesContainer.style.gap = "10px";
    issuesContainer.style.marginBottom = "16px";

    const faqHeader = document.createElement("div");
    faqHeader.textContent = "Quick Answers for Beginners";
    faqHeader.style.fontWeight = "700";
    faqHeader.style.fontSize = "0.95rem";
    faqHeader.style.margin = "8px 0 10px 0";

    const faqList = document.createElement("div");
    faqList.style.display = "flex";
    faqList.style.flexDirection = "column";
    faqList.style.gap = "8px";

    function closeModal() {
      backdrop.style.display = "none";
    }

    BEGINNER_FAQS.forEach((item) => {
      const details = document.createElement("details");
      details.style.padding = "10px 12px";
      details.style.borderRadius = "10px";
      details.style.border = "1px solid var(--border, rgba(148,163,184,0.28))";
      details.style.background = "var(--surface-2, rgba(148,163,184,0.06))";

      const sum = document.createElement("summary");
      sum.textContent = item.q;
      sum.style.cursor = "pointer";
      sum.style.fontWeight = "600";
      sum.style.fontSize = "0.9rem";

      const ans = document.createElement("p");
      ans.className = "muted small";
      ans.textContent = item.a;
      ans.style.margin = "8px 0 10px 0";
      ans.style.lineHeight = "1.45";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm";
      btn.textContent = item.cta;
      btn.addEventListener("click", () => {
        closeModal();
        navigateToTab(item.tab);
      });

      details.appendChild(sum);
      details.appendChild(ans);
      details.appendChild(btn);
      faqList.appendChild(details);
    });

    dialog.appendChild(topRow);
    dialog.appendChild(summaryBar);
    dialog.appendChild(issuesContainer);
    dialog.appendChild(faqHeader);
    dialog.appendChild(faqList);
    backdrop.appendChild(dialog);
    document.body.appendChild(backdrop);

    async function runTroubleshooter() {
      summaryBar.textContent = "Checking your setup...";
      summaryBar.style.background = "rgba(148, 163, 184, 0.16)";
      issuesContainer.textContent = "";

      const report = await safeFetchJson("/api/intelligence/doctor?probe_bridge=false");
      if (!report || !Array.isArray(report.checks)) {
        summaryBar.textContent = "Sign in to your dashboard first to run the automatic setup check.";
        summaryBar.style.background = "rgba(245, 158, 11, 0.16)";
        return;
      }

      const checks = report.checks;
      const score = typeof report.score === "number" ? report.score : 0;
      const attention = checks.filter((c) => c.status === "fail" || c.status === "warn");
      const okCount = checks.filter((c) => c.status === "ok").length;

      if (attention.length === 0) {
        summaryBar.textContent = `Everything looks great! Readiness Score: ${score}% (${okCount} checks passed).`;
        summaryBar.style.background = "rgba(16, 185, 129, 0.16)";
      } else {
        summaryBar.textContent = `Readiness Score: ${score}% — ${attention.length} item(s) could use your attention (${okCount} already OK).`;
        summaryBar.style.background = "rgba(245, 158, 11, 0.16)";
      }

      attention.forEach((chk) => {
        const row = document.createElement("div");
        row.style.padding = "12px 14px";
        row.style.borderRadius = "12px";
        row.style.border =
          chk.status === "fail"
            ? "1px solid rgba(239, 68, 68, 0.45)"
            : "1px solid rgba(245, 158, 11, 0.45)";
        row.style.background = "var(--surface-2, rgba(148,163,184,0.06))";
        row.style.display = "flex";
        row.style.flexWrap = "wrap";
        row.style.alignItems = "center";
        row.style.justifyContent = "space-between";
        row.style.gap = "10px";

        const info = document.createElement("div");
        info.style.flex = "1 1 320px";

        const badge = document.createElement("span");
        badge.textContent = chk.status === "fail" ? "Needs Fix" : "Tip";
        badge.style.display = "inline-block";
        badge.style.fontSize = "0.7rem";
        badge.style.fontWeight = "700";
        badge.style.padding = "2px 8px";
        badge.style.borderRadius = "999px";
        badge.style.marginRight = "8px";
        badge.style.background =
          chk.status === "fail" ? "rgba(239, 68, 68, 0.16)" : "rgba(245, 158, 11, 0.18)";

        const titleEl = document.createElement("span");
        titleEl.textContent = chk.title || chk.id || "Setup Check";
        titleEl.style.fontWeight = "700";
        titleEl.style.fontSize = "0.92rem";

        const headLine = document.createElement("div");
        headLine.appendChild(badge);
        headLine.appendChild(titleEl);

        const detailEl = document.createElement("div");
        detailEl.className = "muted small";
        detailEl.textContent = chk.remediation || chk.detail || "";
        detailEl.style.marginTop = "4px";
        detailEl.style.lineHeight = "1.4";

        info.appendChild(headLine);
        info.appendChild(detailEl);

        const target = mapCheckToTab(chk);
        const fixBtn = document.createElement("button");
        fixBtn.type = "button";
        fixBtn.className = "btn btn-secondary btn-sm";
        fixBtn.textContent = target.label;
        fixBtn.addEventListener("click", () => {
          closeModal();
          navigateToTab(target.tab);
        });

        row.appendChild(info);
        row.appendChild(fixBtn);
        issuesContainer.appendChild(row);
      });
    }

    function openModal() {
      backdrop.style.display = "flex";
      runTroubleshooter();
    }

    openTroubleshooterFn = openModal;
    rerunBtn.addEventListener("click", runTroubleshooter);
    closeBtn.addEventListener("click", closeModal);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && backdrop.style.display === "flex") {
        closeModal();
      }
    });
  }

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
    actions.style.flexWrap = "wrap";
    actions.style.alignItems = "center";
    actions.style.gap = "8px";

    const helpBtn = document.createElement("button");
    helpBtn.type = "button";
    helpBtn.id = "troubleshooter-open-btn";
    helpBtn.className = "btn btn-primary btn-sm";
    helpBtn.textContent = "Fix-It Troubleshooter";
    helpBtn.addEventListener("click", () => {
      if (openTroubleshooterFn) openTroubleshooterFn();
    });

    const checkBtn = document.createElement("button");
    checkBtn.type = "button";
    checkBtn.className = "btn btn-secondary btn-sm";
    checkBtn.textContent = "Refresh Status";

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.id = "quickstart-toggle-btn";
    toggleBtn.className = "btn btn-secondary btn-sm";

    actions.appendChild(helpBtn);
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
        id: "action:troubleshooter",
        label: "Run 1-Click Setup Troubleshooter (Fix Issues)",
        group: "Help",
        run: () => {
          if (openTroubleshooterFn) openTroubleshooterFn();
        },
      },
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
    initBeginnerTroubleshooter();
    initBeginnerQuickStart();
    initCommandPalette();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
