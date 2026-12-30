/* ==========================================================================
   OmniAI Hub v2.11.0 — Theme Engine & Instant Command Palette (Ctrl+K / Cmd+K)
   Zero External Dependencies, Strict CSP 'self' Compatible
   ========================================================================== */
(function () {
  "use strict";

  const THEME_KEY = "omni_ui_theme";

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
    const themeBtn = document.getElementById("theme-toggle-btn");
    if (themeBtn) themeBtn.addEventListener("click", toggleTheme);
    initCommandPalette();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
