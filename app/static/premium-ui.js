/* ==========================================================================
   OmniAI Hub v2.11.0 — Theme Engine & Instant Command Palette (Ctrl+K / Cmd+K)
   Zero External Dependencies, Strict CSP 'self' Compatible
   ========================================================================== */
(function () {
  "use strict";

  const THEME_KEY = "omni_ui_theme";
  const ACCENT_KEY = "omni_ui_accent";
  const VALID_ACCENTS = ["emerald", "ocean", "indigo", "graphite"];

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
    applyTheme(resolveInitialTheme());
    applyAccent(resolveInitialAccent());
    const themeBtn = document.getElementById("theme-toggle-btn");
    if (themeBtn) themeBtn.addEventListener("click", toggleTheme);
    document.querySelectorAll("#accent-picker .accent-swatch").forEach((sw) => {
      sw.addEventListener("click", () => applyAccent(sw.getAttribute("data-accent")));
    });
    initMobileBottomNav();
    initCommandPalette();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
