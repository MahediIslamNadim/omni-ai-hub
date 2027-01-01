/* ==========================================================================
   OmniAI Hub v2.26.35 — Theme Engine, Brand Logo, Bilingual Beginner Guide
   (EN / বাংলা), 1-Click Setup Troubleshooter, KB Starter Templates,
   AI Studio Persona Presets, Channel Setup Chooser, Inbox Starter Replies
   & Command Palette (Ctrl+K)
   Zero External Dependencies, Strict CSP 'self' Compatible
   ========================================================================== */
(function () {
  "use strict";

  const THEME_KEY = "omni_ui_theme";
  const ACCENT_KEY = "omni_ui_accent";
  const QUICKSTART_COLLAPSED_KEY = "omni_quickstart_collapsed";
  const UI_LANG_KEY = "omni_ui_lang";
  const AI_SIMPLE_MODE_KEY = "omni_ai_simple_mode";
  const INBOX_TIP_DISMISSED_KEY = "omni_inbox_tip_dismissed";
  const VALID_ACCENTS = ["emerald", "ocean", "indigo", "graphite"];

  function resolveInitialLang() {
    try {
      const saved = window.localStorage.getItem(UI_LANG_KEY);
      if (saved === "bn" || saved === "en") return saved;
    } catch (_) {
      /* ignore */
    }
    return "en";
  }

  let currentLang = resolveInitialLang();

  const UI_COPY = {
    en: {
      qsTitle: "Quick Start Guide (4 Easy Steps)",
      qsSubtitle:
        "New here? Follow these 4 simple steps to launch automatic AI replies — no coding or terminal needed.",
      qsTroubleshoot: "Fix-It Troubleshooter",
      qsRefresh: "Refresh Status",
      qsShow: "Show Guide",
      qsHide: "Hide Guide",
      qsLangBtn: "বাংলা",
      qsChecking: "Checking setup...",
      qsSignIn: "Sign in to track progress",
      qsAllReady: "All 4 Steps Ready!",
      qsDoneLabel: "Done",
      qsStepPrefix: "Step ",
      steps: [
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
      ],
      kbStarterTitle: "Quick-Add Starter Templates (1-Click Fill)",
      kbStarterSub:
        "Not sure what to write? Pick a template below to pre-fill the form, edit your real details, and click Save Entry.",
      kbFilledNotice: "Template filled! Edit your real details below and click Save Entry.",
      aiPresetTitle: "1-Click AI Personality Presets (No Prompt Writing Needed)",
      aiPresetSub:
        "Pick a ready-made reply style for your business below, review the prompt, and click Save AI Settings.",
      aiPresetNotice: "AI personality applied! Review the System Prompt below and click Save AI Settings.",
      aiSimpleOn: "Show Advanced Routing",
      aiSimpleOff: "Switch to Simple View",
      aiTestBtn: "Test Reply Simulator",
      chGuideTitle: "Choose How You Want to Connect (Beginner Guide)",
      chGuideSub:
        "Not sure where to start? Pick a channel below to jump straight to its settings with simple 3-step instructions.",
      chCopyWebhook: "Copy Webhook URL",
      chCopied: "Webhook URL copied!",
      inboxTipTitle: "Live Inbox Tip:",
      inboxTipText:
        "Pick any customer on the left to read their chat. Click Pause AI (Take Over) anytime to reply yourself, or use the 1-Click Starter Replies below.",
      inboxTipHide: "Got it",
      inboxStarterLabel: "1-Click Starter Replies:",
      mcTitle: "Safe AI Test Lab (No Real Customers Messaged)",
      mcSub:
        "Test how your AI answers using your real Knowledge Base & System Prompt. Click any sample question below to try it out.",
      mcCheckBtn: "Run Model Health Check",
      mcSampleLabel: "1-Click Test Questions:",
      leadsTitle: "Orders & Leads Quick Guide",
      leadsSub:
        "AI automatically saves customer names, phone numbers, and booking details from chats here. Use the 1-click filters below to see who needs a call.",
      leadsExportBtn: "Download Excel / CSV",
      welcomeTitle: "Auto Welcome Message (First SMS)",
      welcomeSub:
        "When enabled, every brand-new customer immediately gets this exact message on their first SMS (before normal AI replies).",
      welcomeStatusLabel: "Auto Welcome Message (On / Off)",
      welcomeOffOpt: "Disabled (AI replies normally)",
      welcomeOnOpt: "Enabled (Send exact welcome message on 1st SMS)",
      welcomeTextLabel: "Exact Welcome Message Text",
      welcomeSampleBtn: "Fill Sample Bengali Welcome",
      autoResumeTitle: "Auto-Resume AI after Human Takeover",
      autoResumeSub: "When you reply from mobile WhatsApp or pause AI, automatically turn AI back ON after the chat is idle for this many minutes.",
      autoResumeStatusLabel: "Auto-Resume AI (On / Off)",
      autoResumeOnOpt: "Enabled (Auto turn AI back ON)",
      autoResumeOffOpt: "Disabled (Stay paused until manual Resume)",
      autoResumeMinsLabel: "Auto-Resume Delay (Minutes, e.g. 30)",
      replyLangTitle: "AI Reply Language Lock",
      replyLangSub: "Force the AI to always reply in Bengali or English — even if a customer messages in Banglish or another language.",
      replyLangLabel: "Reply Language Mode",
      replyLangAutoOpt: "Auto (Match customer's language)",
      replyLangBnOpt: "Always Bengali (সব সময় বাংলা)",
      replyLangEnOpt: "Always English",
      priceRedirectTitle: "Price / Fee Inquiry Direct-Call Redirect",
      priceRedirectSub: "When a customer asks about price, fee, or cost, never guess in chat — politely direct them to call your hotline.",
      priceRedirectStatusLabel: "Direct-Call Redirect on Price Questions (On / Off)",
      priceRedirectOffOpt: "Disabled (AI answers price from Knowledge Base)",
      priceRedirectOnOpt: "Enabled (Direct price/fee questions to phone call)",
      priceRedirectPhoneLabel: "Hotline / Call Number(s) (e.g. 01743-945926)",
      priceRedirectMsgLabel: "Custom Direct-Call Message (optional, use {phone})",
      priceRedirectSampleBtn: "Fill Sample Bengali Reply",
      simFirstSmsLabel: "Simulate as New Customer (1st SMS — tests Auto Welcome Message)",
      simQuickLabel: "1-Click Quick Scenarios:",
      resumeAllPausedBtn: "▶ Resume All Paused ({n})",
      resumeAllPausedDone: "AI auto-reply resumed for {n} paused conversation(s).",
      tgCmdTitle: "Telegram Remote Admin Commands",
      tgCmdSub: "Control OmniAI Hub right from your phone via Telegram Bot (only your saved Chat ID is authorized):",
      tsTitle: "1-Click Setup Troubleshooter & Help",
      tsSub:
        "Automatically checks your AI, Knowledge Base, Channels & Inbox — and shows 1-click fixes in plain language.",
      tsFaqHead: "Quick Answers for Beginners",
    },
    bn: {
      qsTitle: "কুইক স্টার্ট গাইড (সহজ ৪ ধাপ)",
      qsSubtitle:
        "নতুন ইউজার? কোনো কোডিং বা টার্মিনাল ছাড়াই এই ৪টি সহজ ধাপ অনুসরণ করে অটো AI রিপ্লাই চালু করুন।",
      qsTroubleshoot: "১-ক্লিক সমস্যা চেক",
      qsRefresh: "স্ট্যাটাস রিফ্রেশ",
      qsShow: "গাইড দেখুন",
      qsHide: "গাইড লুকান",
      qsLangBtn: "English",
      qsChecking: "সেটআপ চেক হচ্ছে...",
      qsSignIn: "প্রগ্রেস দেখতে লগইন করুন",
      qsAllReady: "৪টি ধাপই রেডি!",
      qsDoneLabel: "সম্পন্ন",
      qsStepPrefix: "ধাপ ",
      steps: [
        {
          id: "ai",
          num: 1,
          title: "AI মডেল কানেক্ট করুন",
          desc: "আপনার AI API Key ও মডেল সেট করুন যেন অ্যাসিস্ট্যান্ট অটো রিপ্লাই লিখতে পারে।",
          cta: "AI Studio খুলুন",
          tab: "ai-studio",
        },
        {
          id: "kb",
          num: 2,
          title: "ব্যবসার তথ্য যোগ করুন",
          desc: "Knowledge Base-এ আপনার সার্ভিস, দাম, ঠিকানা ও সাধারণ প্রশ্নোত্তর সেভ করুন।",
          cta: "Knowledge Base খুলুন",
          tab: "kb",
        },
        {
          id: "channels",
          num: 3,
          title: "WhatsApp / Messenger যুক্ত করুন",
          desc: "কাস্টমারের মেসেজ পেতে WhatsApp অথবা Facebook Messenger কানেক্ট করুন।",
          cta: "Channels খুলুন",
          tab: "channels",
        },
        {
          id: "inbox",
          num: 4,
          title: "চালু করুন ও লাইভ দেখুন",
          desc: "Master AI Auto-Reply অন করুন এবং Live Inbox-এ কাস্টমারদের চ্যাট দেখুন।",
          cta: "Live Inbox খুলুন",
          tab: "inbox",
        },
      ],
      kbStarterTitle: "১-ক্লিক স্টার্টার টেমপ্লেট (সহজে শুরু করুন)",
      kbStarterSub:
        "কী লিখবেন বুঝতে পারছেন না? নিচের যেকোনো বাটনে ক্লিক করে ফর্ম অটো-ফিল করুন, তারপর নিজের তথ্য বসিয়ে Save Entry দিন।",
      kbFilledNotice: "টেমপ্লেট লোড হয়েছে! নিচে আপনার আসল তথ্য বসিয়ে Save Entry বাটনে ক্লিক করুন।",
      aiPresetTitle: "১-ক্লিক AI পার্সোনালিটি প্রিসেট (প্রম্পট লেখার ঝামেলা নেই)",
      aiPresetSub:
        "আপনার ব্যবসার ধরন অনুযায়ী নিচের যেকোনো প্রিসেটে ক্লিক করুন, তারপর Save AI Settings বাটনে ক্লিক করলেই কাজ শেষ।",
      aiPresetNotice: "AI পার্সোনালিটি সেট হয়েছে! নিচে প্রম্পট দেখে Save AI Settings বাটনে ক্লিক করুন।",
      aiSimpleOn: "অ্যাডভান্সড রাউটিং দেখুন",
      aiSimpleOff: "সহজ ভিউ (Simple Mode)",
      aiTestBtn: "রিপ্লাই টেস্ট করুন",
      chGuideTitle: "সহজে চ্যানেল কানেক্ট করুন (বিগিনার গাইড)",
      chGuideSub:
        "কোথা থেকে শুরু করবেন বুঝতে পারছেন না? নিচের যেকোনো চ্যানেলে ক্লিক করলে সহজ ৩-ধাপের গাইড ও সরাসরি সেটিংস খুলে যাবে।",
      chCopyWebhook: "Webhook URL কপি করুন",
      chCopied: "Webhook URL কপি হয়েছে!",
      inboxTipTitle: "ইনবক্স টিপস:",
      inboxTipText:
        "বাম পাশ থেকে যেকোনো কাস্টমার সিলেক্ট করে চ্যাট দেখুন। নিজে রিপ্লাই দিতে Pause AI বাটনে ক্লিক করুন অথবা নিচের ১-ক্লিক স্টার্টার রিপ্লাই ব্যবহার করুন।",
      inboxTipHide: "বুঝেছি",
      inboxStarterLabel: "১-ক্লিক স্টার্টার রিপ্লাই:",
      mcTitle: "নিরাপদ AI টেস্ট ল্যাব (আসল কাস্টমারের কাছে মেসেজ যাবে না)",
      mcSub:
        "আপনার আসল Knowledge Base ও System Prompt দিয়ে AI কেমন উত্তর দেয় তা নিরাপদে পরীক্ষা করুন। নিচের যেকোনো নমুনা প্রশ্নে ক্লিক করুন।",
      mcCheckBtn: "সব মডেল চেক করুন",
      mcSampleLabel: "১-ক্লিক টেস্ট প্রশ্ন:",
      leadsTitle: "অর্ডার ও লিডস কুইক গাইড",
      leadsSub:
        "WhatsApp বা Messenger চ্যাট থেকে কাস্টমারের নাম, ফোন ও সিরিয়াল/অর্ডার তথ্য AI এখানে অটো সেভ করে। নিচের ১-ক্লিক ফিল্টার দিয়ে দ্রুত তালিকা দেখুন।",
      leadsExportBtn: "Excel / CSV ডাউনলোড",
      welcomeTitle: "নতুন কাস্টমারের অটো স্বাগতম মেসেজ (First SMS)",
      welcomeSub:
        "এটি অন থাকলে কোনো নতুন কাস্টমার প্রথমবার মেসেজ দিলেই হুবহু নিচের বিস্তারিত মেসেজটি সাথে সাথে চলে যাবে (পরের মেসেজ থেকে AI স্বাভাবিক উত্তর দেবে)।",
      welcomeStatusLabel: "অটো স্বাগতম মেসেজ (অন / অফ)",
      welcomeOffOpt: "বন্ধ (স্বাভাবিক AI রিপ্লাই চলবে)",
      welcomeOnOpt: "চালু (নতুন কাস্টমারের প্রথম মেসেজে হুবহু পাঠাবে)",
      welcomeTextLabel: "বিস্তারিত স্বাগতম মেসেজ (হুবহু যা যাবে)",
      welcomeSampleBtn: "নমুনা বাংলা মেসেজ বসান",
      autoResumeTitle: "হিউম্যান টেকওভারের পর AI অটো-অন (Auto-Resume)",
      autoResumeSub: "আপনি মোবাইল WhatsApp থেকে রিপ্লাই দিলে বা AI পজ করলে, নিচের নির্দিষ্ট মিনিট পর চ্যাট নিরব থাকলে AI নিজেই আবার অটো চালু হয়ে যাবে।",
      autoResumeStatusLabel: "AI অটো-অন (অন / অফ)",
      autoResumeOnOpt: "চালু (নির্দিষ্ট মিনিট পর AI নিজেই চালু হবে)",
      autoResumeOffOpt: "বন্ধ (ম্যানুয়ালি Resume না করা পর্যন্ত বন্ধ থাকবে)",
      autoResumeMinsLabel: "কত মিনিট পর অটো চালু হবে (যেমন: 30)",
      replyLangTitle: "AI রিপ্লাই ভাষা লক (Reply Language)",
      replyLangSub: "কাস্টমার ইংরেজি বা বাংলিশ যেভাবেই মেসেজ দিক না কেন, AI যেন সব সময় আপনার পছন্দের ভাষায় (যেমন: সব সময় বাংলা) উত্তর দেয় তা এখান থেকে ঠিক করুন।",
      replyLangLabel: "উত্তরের ভাষা নির্বাচন করুন",
      replyLangAutoOpt: "অটো (কাস্টমারের ভাষা অনুযায়ী)",
      replyLangBnOpt: "সব সময় বাংলা (Always Bengali)",
      replyLangEnOpt: "সব সময় ইংরেজি (Always English)",
      priceRedirectTitle: "দাম বা ফি জানতে চাইলে সরাসরি কল নির্দেশনা",
      priceRedirectSub: "কাস্টমার দাম, ফি বা কত টাকা লাগবে জানতে চাইলে চ্যাটে আন্দাজে দাম না বলে সরাসরি আপনার হটলাইনে কল করার অনুরোধ পাঠাবে।",
      priceRedirectStatusLabel: "দাম জিজ্ঞেস করলে সরাসরি কল নির্দেশনা (অন / অফ)",
      priceRedirectOffOpt: "বন্ধ (Knowledge Base থেকে স্বাভাবিক উত্তর দেবে)",
      priceRedirectOnOpt: "চালু (দাম/খরচ জানতে চাইলে সরাসরি কল করতে বলবে)",
      priceRedirectPhoneLabel: "সরাসরি কল / হটলাইন নম্বর (যেমন: 01743-945926)",
      priceRedirectMsgLabel: "কাস্টম মেসেজ (ঐচ্ছিক, নম্বরের জায়গায় {phone} লিখুন)",
      priceRedirectSampleBtn: "নমুনা বাংলা মেসেজ বসান",
      simFirstSmsLabel: "নতুন কাস্টমারের ১ম মেসেজ হিসেবে টেস্ট করুন (Auto Welcome টেস্ট)",
      simQuickLabel: "১-ক্লিক টেস্ট সিনারিও:",
      resumeAllPausedBtn: "▶ সব পজড AI চালু করুন ({n})",
      resumeAllPausedDone: "মোট {n}টি পজড চ্যাটে AI অটো-রিপ্লাই চালু করা হয়েছে।",
      tgCmdTitle: "টেলিগ্রাম রিমোট অ্যাডমিন কমান্ড তালিকা",
      tgCmdSub: "ড্যাশবোর্ডে লগইন না করেই সরাসরি আপনার টেলিগ্রাম বট থেকে AI কন্ট্রোল করুন (শুধু আপনার সেভ করা Chat ID কাজ করবে):",
      tsTitle: "১-ক্লিক সেটআপ ট্রাবলশুটার ও হেল্প",
      tsSub:
        "আপনার AI, Knowledge Base, Channels ও Inbox অটো চেক করে সহজ ভাষায় সমাধান দেখায়।",
      tsFaqHead: "নতুনদের জন্য সাধারণ প্রশ্নোত্তর",
    },
  };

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
  const langListeners = [];

  function setGuideLanguage(lang) {
    currentLang = lang === "bn" ? "bn" : "en";
    try {
      window.localStorage.setItem(UI_LANG_KEY, currentLang);
    } catch (_) {
      /* ignore */
    }
    langListeners.forEach((fn) => {
      try {
        fn(currentLang);
      } catch (_) {
        /* ignore */
      }
    });
  }

  function toggleGuideLanguage() {
    setGuideLanguage(currentLang === "bn" ? "en" : "bn");
  }

  /* --- Auto Welcome Message (First SMS) Controls inside AI Studio (#ai-settings-form) --- */
  const SAMPLE_BN_WELCOME_TEXT =
    "আসসালামু আলাইকুম ওয়া রহমাতুল্লাহ!\nআমাদের প্রতিষ্ঠানে আপনাকে স্বাগতম।\n\n• আমাদের সার্ভিস ও সুবিধাসমূহ এখানে লিখুন\n• ঠিকানা: [আপনার ঠিকানা লিখুন]\n• সরাসরি কল / ফি জানতে: [আপনার মোবাইল নম্বর লিখুন]\n\nসিরিয়াল বা বিস্তারিত জানতে আপনার নাম ও মোবাইল নম্বর লিখে পাঠান।";

  function initWelcomeMessageSection() {
    const aiForm = document.getElementById("ai-settings-form");
    if (!aiForm || document.getElementById("welcome-message-section")) return;

    const wrap = document.createElement("div");
    wrap.id = "welcome-message-section";
    wrap.style.margin = "14px 0";
    wrap.style.padding = "14px 16px";
    wrap.style.borderRadius = "12px";
    wrap.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";
    wrap.style.background = "var(--surface-2, rgba(16,185,129,0.05))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.flexWrap = "wrap";
    topRow.style.alignItems = "center";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "8px";
    topRow.style.marginBottom = "10px";

    const titleWrap = document.createElement("div");
    const h4 = document.createElement("div");
    h4.style.fontWeight = "700";
    h4.style.fontSize = "0.95rem";
    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 0 0";
    titleWrap.appendChild(h4);
    titleWrap.appendChild(sub);

    const sampleBtn = document.createElement("button");
    sampleBtn.type = "button";
    sampleBtn.id = "welcome-sample-fill-btn";
    sampleBtn.className = "btn btn-secondary btn-sm";

    topRow.appendChild(titleWrap);
    topRow.appendChild(sampleBtn);

    const statusLabel = document.createElement("label");
    statusLabel.className = "field";
    const statusSpan = document.createElement("span");
    const statusSelect = document.createElement("select");
    statusSelect.name = "welcome_message_enabled";
    statusSelect.id = "welcome-message-enabled";
    const optOff = document.createElement("option");
    optOff.value = "false";
    const optOn = document.createElement("option");
    optOn.value = "true";
    statusSelect.appendChild(optOff);
    statusSelect.appendChild(optOn);
    statusLabel.appendChild(statusSpan);
    statusLabel.appendChild(statusSelect);

    const textLabel = document.createElement("label");
    textLabel.className = "field";
    const textSpan = document.createElement("span");
    const textarea = document.createElement("textarea");
    textarea.name = "welcome_message_text";
    textarea.id = "welcome-message-text";
    textarea.rows = 6;
    textLabel.appendChild(textSpan);
    textLabel.appendChild(textarea);

    sampleBtn.addEventListener("click", () => {
      if (!textarea.value.trim()) {
        textarea.value = SAMPLE_BN_WELCOME_TEXT;
      }
      statusSelect.value = "true";
      textarea.focus();
    });

    wrap.appendChild(topRow);
    wrap.appendChild(statusLabel);
    wrap.appendChild(textLabel);

    const promptField = aiForm.querySelector('textarea[name="system_prompt"]');
    const promptWrapper = promptField ? promptField.closest("label.field") : null;
    if (promptWrapper && promptWrapper.parentNode === aiForm) {
      aiForm.insertBefore(wrap, promptWrapper);
    } else {
      aiForm.appendChild(wrap);
    }

    function renderWelcomeCopy() {
      const copy = UI_COPY[currentLang];
      h4.textContent = copy.welcomeTitle;
      sub.textContent = copy.welcomeSub;
      sampleBtn.textContent = copy.welcomeSampleBtn;
      statusSpan.textContent = copy.welcomeStatusLabel;
      optOff.textContent = copy.welcomeOffOpt;
      optOn.textContent = copy.welcomeOnOpt;
      textSpan.textContent = copy.welcomeTextLabel;
    }

    renderWelcomeCopy();
    langListeners.push(renderWelcomeCopy);

    safeFetchJson("/api/settings").then((s) => {
      if (!s) return;
      if (typeof s.welcome_message_enabled === "string") {
        statusSelect.value = s.welcome_message_enabled === "true" ? "true" : "false";
      }
      if (typeof s.welcome_message_text === "string" && !textarea.value) {
        textarea.value = s.welcome_message_text;
      }
    });
  }


  /* --- Auto-Resume AI after Human Takeover Controls (#ai-settings-form) --- */
  function initAutoResumeSection() {
    const aiForm = document.getElementById("ai-settings-form");
    if (!aiForm || document.getElementById("auto-resume-section")) return;

    const wrap = document.createElement("div");
    wrap.id = "auto-resume-section";
    wrap.style.margin = "14px 0";
    wrap.style.padding = "14px 16px";
    wrap.style.borderRadius = "12px";
    wrap.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";
    wrap.style.background = "var(--surface-2, rgba(16,185,129,0.05))";

    const h4 = document.createElement("div");
    h4.style.fontWeight = "700";
    h4.style.fontSize = "0.95rem";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 10px 0";

    const grid = document.createElement("div");
    grid.className = "grid-2";

    const statusLabel = document.createElement("label");
    statusLabel.className = "field";
    const statusSpan = document.createElement("span");
    const statusSelect = document.createElement("select");
    statusSelect.name = "auto_resume_enabled";
    statusSelect.id = "auto-resume-enabled";
    const optOn = document.createElement("option");
    optOn.value = "true";
    const optOff = document.createElement("option");
    optOff.value = "false";
    statusSelect.appendChild(optOn);
    statusSelect.appendChild(optOff);
    statusLabel.appendChild(statusSpan);
    statusLabel.appendChild(statusSelect);

    const minsLabel = document.createElement("label");
    minsLabel.className = "field";
    const minsSpan = document.createElement("span");
    const minsInput = document.createElement("input");
    minsInput.type = "number";
    minsInput.name = "auto_resume_minutes";
    minsInput.id = "auto-resume-minutes";
    minsInput.min = "5";
    minsInput.max = "1440";
    minsInput.value = "30";
    minsLabel.appendChild(minsSpan);
    minsLabel.appendChild(minsInput);

    grid.appendChild(statusLabel);
    grid.appendChild(minsLabel);
    wrap.appendChild(h4);
    wrap.appendChild(sub);
    wrap.appendChild(grid);

    const welcomeSec = document.getElementById("welcome-message-section");
    if (welcomeSec && welcomeSec.parentNode === aiForm) {
      aiForm.insertBefore(wrap, welcomeSec.nextSibling);
    } else {
      const promptField = aiForm.querySelector('textarea[name="system_prompt"]');
      const promptWrapper = promptField ? promptField.closest("label.field") : null;
      if (promptWrapper && promptWrapper.parentNode === aiForm) {
        aiForm.insertBefore(wrap, promptWrapper);
      } else {
        aiForm.appendChild(wrap);
      }
    }

    function renderAutoResumeCopy() {
      const copy = UI_COPY[currentLang];
      h4.textContent = copy.autoResumeTitle;
      sub.textContent = copy.autoResumeSub;
      statusSpan.textContent = copy.autoResumeStatusLabel;
      optOn.textContent = copy.autoResumeOnOpt;
      optOff.textContent = copy.autoResumeOffOpt;
      minsSpan.textContent = copy.autoResumeMinsLabel;
    }

    renderAutoResumeCopy();
    langListeners.push(renderAutoResumeCopy);

    safeFetchJson("/api/settings").then((s) => {
      if (!s) return;
      if (typeof s.auto_resume_enabled === "string") {
        statusSelect.value = s.auto_resume_enabled === "false" ? "false" : "true";
      }
      if (typeof s.auto_resume_minutes === "string" && s.auto_resume_minutes.trim()) {
        minsInput.value = s.auto_resume_minutes.trim();
      }
    });
  }

  /* --- AI Reply Language Lock Controls (#ai-settings-form) --- */
  function initReplyLanguageSection() {
    const aiForm = document.getElementById("ai-settings-form");
    if (!aiForm || document.getElementById("reply-language-section")) return;

    const wrap = document.createElement("div");
    wrap.id = "reply-language-section";
    wrap.style.margin = "14px 0";
    wrap.style.padding = "14px 16px";
    wrap.style.borderRadius = "12px";
    wrap.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";
    wrap.style.background = "var(--surface-2, rgba(16,185,129,0.05))";

    const h4 = document.createElement("div");
    h4.style.fontWeight = "700";
    h4.style.fontSize = "0.95rem";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 10px 0";

    const fieldLabel = document.createElement("label");
    fieldLabel.className = "field";
    const fieldSpan = document.createElement("span");
    const langSelect = document.createElement("select");
    langSelect.name = "reply_language";
    langSelect.id = "reply-language-select";

    const optAuto = document.createElement("option");
    optAuto.value = "auto";
    const optBn = document.createElement("option");
    optBn.value = "bn";
    const optEn = document.createElement("option");
    optEn.value = "en";

    langSelect.appendChild(optAuto);
    langSelect.appendChild(optBn);
    langSelect.appendChild(optEn);
    fieldLabel.appendChild(fieldSpan);
    fieldLabel.appendChild(langSelect);

    wrap.appendChild(h4);
    wrap.appendChild(sub);
    wrap.appendChild(fieldLabel);

    const autoResumeSec = document.getElementById("auto-resume-section");
    if (autoResumeSec && autoResumeSec.parentNode === aiForm) {
      aiForm.insertBefore(wrap, autoResumeSec.nextSibling);
    } else {
      const promptField = aiForm.querySelector('textarea[name="system_prompt"]');
      const promptWrapper = promptField ? promptField.closest("label.field") : null;
      if (promptWrapper && promptWrapper.parentNode === aiForm) {
        aiForm.insertBefore(wrap, promptWrapper);
      } else {
        aiForm.appendChild(wrap);
      }
    }

    function renderReplyLangCopy() {
      const copy = UI_COPY[currentLang];
      h4.textContent = copy.replyLangTitle;
      sub.textContent = copy.replyLangSub;
      fieldSpan.textContent = copy.replyLangLabel;
      optAuto.textContent = copy.replyLangAutoOpt;
      optBn.textContent = copy.replyLangBnOpt;
      optEn.textContent = copy.replyLangEnOpt;
    }

    renderReplyLangCopy();
    langListeners.push(renderReplyLangCopy);

    safeFetchJson("/api/settings").then((s) => {
      if (!s || typeof s.reply_language !== "string") return;
      const val = s.reply_language.trim().toLowerCase();
      if (val === "bn" || val === "en" || val === "auto") {
        langSelect.value = val;
      }
    });
  }

  /* --- Price / Fee Inquiry Direct-Call Redirect Controls (#ai-settings-form) --- */
  const SAMPLE_BN_PRICE_CALL_TEXT =
    "আসসালামু আলাইকুম! সঠিক ফি/খরচ ও বিস্তারিত জানতে অনুগ্রহ করে সরাসরি আমাদের হটলাইনে কল করুন: {phone}। আমাদের প্রতিনিধি ইনশাআল্লাহ আপনাকে বিস্তারিত জানিয়ে দেবেন।";

  function initPriceCallRedirectSection() {
    const aiForm = document.getElementById("ai-settings-form");
    if (!aiForm || document.getElementById("price-call-redirect-section")) return;

    const wrap = document.createElement("div");
    wrap.id = "price-call-redirect-section";
    wrap.style.margin = "14px 0";
    wrap.style.padding = "14px 16px";
    wrap.style.borderRadius = "12px";
    wrap.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";
    wrap.style.background = "var(--surface-2, rgba(16,185,129,0.05))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.flexWrap = "wrap";
    topRow.style.alignItems = "center";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "8px";
    topRow.style.marginBottom = "10px";

    const titleWrap = document.createElement("div");
    const h4 = document.createElement("div");
    h4.style.fontWeight = "700";
    h4.style.fontSize = "0.95rem";
    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 0 0";
    titleWrap.appendChild(h4);
    titleWrap.appendChild(sub);

    const sampleBtn = document.createElement("button");
    sampleBtn.type = "button";
    sampleBtn.id = "price-redirect-sample-btn";
    sampleBtn.className = "btn btn-secondary btn-sm";

    topRow.appendChild(titleWrap);
    topRow.appendChild(sampleBtn);

    const grid = document.createElement("div");
    grid.className = "grid-2";

    const statusLabel = document.createElement("label");
    statusLabel.className = "field";
    const statusSpan = document.createElement("span");
    const statusSelect = document.createElement("select");
    statusSelect.name = "price_call_redirect_enabled";
    statusSelect.id = "price-call-redirect-enabled";
    const optOff = document.createElement("option");
    optOff.value = "false";
    const optOn = document.createElement("option");
    optOn.value = "true";
    statusSelect.appendChild(optOff);
    statusSelect.appendChild(optOn);
    statusLabel.appendChild(statusSpan);
    statusLabel.appendChild(statusSelect);

    const phoneLabel = document.createElement("label");
    phoneLabel.className = "field";
    const phoneSpan = document.createElement("span");
    const phoneInput = document.createElement("input");
    phoneInput.type = "text";
    phoneInput.name = "price_call_redirect_phone";
    phoneInput.id = "price-call-redirect-phone";
    phoneInput.placeholder = "01743-945926, 01600-709450";
    phoneLabel.appendChild(phoneSpan);
    phoneLabel.appendChild(phoneInput);

    grid.appendChild(statusLabel);
    grid.appendChild(phoneLabel);

    const msgLabel = document.createElement("label");
    msgLabel.className = "field";
    const msgSpan = document.createElement("span");
    const msgArea = document.createElement("textarea");
    msgArea.name = "price_call_redirect_message";
    msgArea.id = "price-call-redirect-message";
    msgArea.rows = 3;
    msgLabel.appendChild(msgSpan);
    msgLabel.appendChild(msgArea);

    sampleBtn.addEventListener("click", () => {
      if (!msgArea.value.trim()) {
        msgArea.value = SAMPLE_BN_PRICE_CALL_TEXT;
      }
      statusSelect.value = "true";
      phoneInput.focus();
    });

    wrap.appendChild(topRow);
    wrap.appendChild(grid);
    wrap.appendChild(msgLabel);

    const replyLangSec = document.getElementById("reply-language-section");
    if (replyLangSec && replyLangSec.parentNode === aiForm) {
      aiForm.insertBefore(wrap, replyLangSec.nextSibling);
    } else {
      const promptField = aiForm.querySelector('textarea[name="system_prompt"]');
      const promptWrapper = promptField ? promptField.closest("label.field") : null;
      if (promptWrapper && promptWrapper.parentNode === aiForm) {
        aiForm.insertBefore(wrap, promptWrapper);
      } else {
        aiForm.appendChild(wrap);
      }
    }

    function renderPriceRedirectCopy() {
      const copy = UI_COPY[currentLang];
      h4.textContent = copy.priceRedirectTitle;
      sub.textContent = copy.priceRedirectSub;
      sampleBtn.textContent = copy.priceRedirectSampleBtn;
      statusSpan.textContent = copy.priceRedirectStatusLabel;
      optOff.textContent = copy.priceRedirectOffOpt;
      optOn.textContent = copy.priceRedirectOnOpt;
      phoneSpan.textContent = copy.priceRedirectPhoneLabel;
      msgSpan.textContent = copy.priceRedirectMsgLabel;
    }

    renderPriceRedirectCopy();
    langListeners.push(renderPriceRedirectCopy);

    safeFetchJson("/api/settings").then((s) => {
      if (!s) return;
      if (typeof s.price_call_redirect_enabled === "string") {
        statusSelect.value = s.price_call_redirect_enabled === "true" ? "true" : "false";
      }
      if (typeof s.price_call_redirect_phone === "string" && !phoneInput.value) {
        phoneInput.value = s.price_call_redirect_phone;
      }
      if (typeof s.price_call_redirect_message === "string" && !msgArea.value) {
        msgArea.value = s.price_call_redirect_message;
      }
    });
  }


  /* --- 1-Click Message Simulator Quick Scenarios & First-SMS Toggle (#test-llm-form) --- */
  const SIM_QUICK_SCENARIOS = [
    {
      id: "price",
      labelEn: "Ask Price (Direct Call)",
      labelBn: "দাম কত? (সরাসরি কল)",
      textEn: "How much is the fee?",
      textBn: "ভাই টাকা কত লাগবে?",
      firstSms: false,
    },
    {
      id: "mixed",
      labelEn: "Address + Price",
      labelBn: "ঠিকানা ও খরচ কত?",
      textEn: "Where is your address and what is the cost?",
      textBn: "আপনাদের ঠিকানা কোথায় আর খরচ কত?",
      firstSms: false,
    },
    {
      id: "welcome",
      labelEn: "New Customer (1st SMS)",
      labelBn: "নতুন কাস্টমার (১ম SMS)",
      textEn: "Hello, I want details.",
      textBn: "আসসালামু আলাইকুম, বিস্তারিত জানতে চাই।",
      firstSms: true,
    },
    {
      id: "handoff",
      labelEn: "Human Handoff",
      labelBn: "মানুষের সাথে কথা",
      textEn: "I want to talk to a real human agent now.",
      textBn: "আমি সরাসরি আপনাদের অফিসের মানুষের সাথে কথা বলতে চাই।",
      firstSms: false,
    },
  ];

  function initSimulatorQuickTests() {
    const simForm = document.getElementById("test-llm-form");
    const simInput = document.getElementById("test-llm-input");
    if (!simForm || !simInput || document.getElementById("simulator-quick-tests")) return;

    const wrap = document.createElement("div");
    wrap.id = "simulator-quick-tests";
    wrap.style.margin = "8px 0 12px 0";
    wrap.style.display = "flex";
    wrap.style.flexDirection = "column";
    wrap.style.gap = "8px";

    const checkRow = document.createElement("label");
    checkRow.style.display = "flex";
    checkRow.style.alignItems = "center";
    checkRow.style.gap = "8px";
    checkRow.style.fontSize = "0.85rem";
    checkRow.style.cursor = "pointer";

    const firstCheck = document.createElement("input");
    firstCheck.type = "checkbox";
    firstCheck.id = "simulate-first-sms-checkbox";
    firstCheck.style.width = "auto";
    firstCheck.style.margin = "0";

    const checkSpan = document.createElement("span");
    checkSpan.className = "muted";
    checkRow.appendChild(firstCheck);
    checkRow.appendChild(checkSpan);

    const chipRow = document.createElement("div");
    chipRow.style.display = "flex";
    chipRow.style.flexWrap = "wrap";
    chipRow.style.alignItems = "center";
    chipRow.style.gap = "6px";

    const chipLabel = document.createElement("span");
    chipLabel.className = "muted small";
    chipLabel.style.fontWeight = "600";
    chipRow.appendChild(chipLabel);

    const chipBtns = [];
    SIM_QUICK_SCENARIOS.forEach((sc) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm";
      btn.setAttribute("data-sim-scenario", sc.id);
      btn.style.fontSize = "0.76rem";
      btn.style.padding = "3px 9px";
      btn.addEventListener("click", () => {
        simInput.value = currentLang === "bn" ? sc.textBn : sc.textEn;
        firstCheck.checked = Boolean(sc.firstSms);
        simInput.focus();
      });
      chipRow.appendChild(btn);
      chipBtns.push({ btn, sc });
    });

    wrap.appendChild(checkRow);
    wrap.appendChild(chipRow);

    const actionsRow = simForm.querySelector(".sim-actions");
    if (actionsRow && actionsRow.parentNode === simForm) {
      simForm.insertBefore(wrap, actionsRow);
    } else {
      simForm.appendChild(wrap);
    }

    function renderSimQuickCopy() {
      const copy = UI_COPY[currentLang];
      checkSpan.textContent = copy.simFirstSmsLabel;
      chipLabel.textContent = copy.simQuickLabel;
      chipBtns.forEach(({ btn, sc }) => {
        btn.textContent = currentLang === "bn" ? sc.labelBn : sc.labelEn;
      });
    }

    renderSimQuickCopy();
    langListeners.push(renderSimQuickCopy);
  }

  /* --- Beginner-Friendly Orders & Leads Quick-Guide & 1-Click Filters (#tab-leads) --- */
  const LEADS_QUICK_FILTERS = [
    { id: "all", labelEn: "All", labelBn: "সবগুলো", type: "", status: "" },
    { id: "new", labelEn: "New (Needs Call)", labelBn: "নতুন (কল বাকি)", type: "", status: "new" },
    { id: "appointment", labelEn: "Appointments / Serials", labelBn: "সিরিয়াল / বুকিং", type: "appointment", status: "" },
    { id: "order", labelEn: "Orders", labelBn: "অর্ডার", type: "order", status: "" },
  ];

  function initLeadsBeginnerHelpers() {
    const leadsTab = document.getElementById("tab-leads");
    if (!leadsTab || document.getElementById("leads-beginner-bar")) return;

    const bar = document.createElement("div");
    bar.id = "leads-beginner-bar";
    bar.className = "card";
    bar.style.marginBottom = "12px";
    bar.style.padding = "12px 16px";
    bar.style.borderRadius = "12px";
    bar.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.flexWrap = "wrap";
    topRow.style.alignItems = "center";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "10px";

    const textWrap = document.createElement("div");
    textWrap.style.flex = "1 1 320px";

    const headingEl = document.createElement("div");
    headingEl.style.fontWeight = "700";
    headingEl.style.fontSize = "0.95rem";

    const subEl = document.createElement("p");
    subEl.className = "muted small";
    subEl.style.margin = "4px 0 0 0";

    textWrap.appendChild(headingEl);
    textWrap.appendChild(subEl);

    const exportBtn = document.createElement("button");
    exportBtn.type = "button";
    exportBtn.id = "leads-quick-export-btn";
    exportBtn.className = "btn btn-secondary btn-sm";
    exportBtn.addEventListener("click", () => {
      const origExport = document.getElementById("export-leads-csv-btn");
      if (origExport) origExport.click();
    });

    topRow.appendChild(textWrap);
    topRow.appendChild(exportBtn);

    const chipRow = document.createElement("div");
    chipRow.style.display = "flex";
    chipRow.style.flexWrap = "wrap";
    chipRow.style.gap = "8px";
    chipRow.style.marginTop = "10px";

    const filterBtns = [];
    LEADS_QUICK_FILTERS.forEach((flt) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm";
      btn.setAttribute("data-leads-quick-filter", flt.id);
      btn.addEventListener("click", () => {
        const typeEl = document.getElementById("leads-type-filter");
        const statusEl = document.getElementById("leads-status-filter");
        if (typeEl) {
          typeEl.value = flt.type;
          typeEl.dispatchEvent(new Event("change", { bubbles: true }));
        }
        if (statusEl) {
          statusEl.value = flt.status;
          statusEl.dispatchEvent(new Event("change", { bubbles: true }));
        }
      });
      chipRow.appendChild(btn);
      filterBtns.push({ btn, flt });
    });

    function renderLeadsHelperCopy() {
      const copy = UI_COPY[currentLang];
      headingEl.textContent = copy.leadsTitle;
      subEl.textContent = copy.leadsSub;
      exportBtn.textContent = copy.leadsExportBtn;
      filterBtns.forEach(({ btn, flt }) => {
        btn.textContent = currentLang === "bn" ? flt.labelBn : flt.labelEn;
      });
    }

    bar.appendChild(topRow);
    bar.appendChild(chipRow);
    leadsTab.insertBefore(bar, leadsTab.firstChild);

    renderLeadsHelperCopy();
    langListeners.push(renderLeadsHelperCopy);
  }

  /* --- Beginner-Friendly AI Test Lab Helper & 1-Click Sample Prompts (#tab-model-chat) --- */
  const MODEL_CHAT_SAMPLE_PROMPTS = [
    {
      id: "price",
      labelEn: "Ask Price",
      labelBn: "দাম জিজ্ঞেস করুন",
      textEn: "What are your services and prices?",
      textBn: "আপনাদের সার্ভিস ও ফি/দাম কত?",
    },
    {
      id: "location",
      labelEn: "Ask Location & Hours",
      labelBn: "ঠিকানা ও সময়",
      textEn: "Where is your location and what are your opening hours?",
      textBn: "আপনাদের ঠিকানা কোথায় এবং কয়টা থেকে কয়টা খোলা থাকে?",
    },
    {
      id: "booking",
      labelEn: "Test Booking / Order",
      labelBn: "সিরিয়াল বা অর্ডার টেস্ট",
      textEn: "I want to book an appointment for tomorrow. My name is Rahim, phone 01700000000.",
      textBn: "আমি আগামীকালের জন্য একটি সিরিয়াল বুক করতে চাই। আমার নাম রহিম, মোবাইল ০১৭০০০০০০০০।",
    },
    {
      id: "handoff",
      labelEn: "Test Human Handoff",
      labelBn: "মানুষের সাহায্য টেস্ট",
      textEn: "I have an urgent question and want to talk to a real staff member directly.",
      textBn: "আমার জরুরি কিছু জানার আছে, আমি সরাসরি আপনাদের অফিসের কারো সাথে কথা বলতে চাই।",
    },
  ];

  function initModelChatBeginnerPrompts() {
    const mcTab = document.getElementById("tab-model-chat");
    if (!mcTab) return;

    let headingEl = null;
    let subEl = null;
    let healthShortcutBtn = null;

    if (!document.getElementById("model-chat-beginner-bar")) {
      const bar = document.createElement("div");
      bar.id = "model-chat-beginner-bar";
      bar.className = "card";
      bar.style.display = "flex";
      bar.style.flexWrap = "wrap";
      bar.style.alignItems = "center";
      bar.style.justifyContent = "space-between";
      bar.style.gap = "10px";
      bar.style.marginBottom = "12px";
      bar.style.padding = "12px 16px";
      bar.style.borderRadius = "12px";
      bar.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

      const textWrap = document.createElement("div");
      textWrap.style.flex = "1 1 320px";

      headingEl = document.createElement("div");
      headingEl.style.fontWeight = "700";
      headingEl.style.fontSize = "0.95rem";

      subEl = document.createElement("p");
      subEl.className = "muted small";
      subEl.style.margin = "4px 0 0 0";

      textWrap.appendChild(headingEl);
      textWrap.appendChild(subEl);

      healthShortcutBtn = document.createElement("button");
      healthShortcutBtn.type = "button";
      healthShortcutBtn.id = "model-chat-quick-health-btn";
      healthShortcutBtn.className = "btn btn-secondary btn-sm";
      healthShortcutBtn.addEventListener("click", () => {
        const origBtn = document.getElementById("model-chat-health-btn");
        if (origBtn) origBtn.click();
      });

      bar.appendChild(textWrap);
      bar.appendChild(healthShortcutBtn);
      mcTab.insertBefore(bar, mcTab.firstChild);
    }

    const mcForm = document.getElementById("model-chat-form");
    const mcInput = document.getElementById("model-chat-input");
    let sampleLabelEl = null;
    const sampleBtns = [];

    if (mcForm && mcForm.parentNode && !document.getElementById("model-chat-sample-prompts")) {
      const strip = document.createElement("div");
      strip.id = "model-chat-sample-prompts";
      strip.style.display = "flex";
      strip.style.flexWrap = "wrap";
      strip.style.alignItems = "center";
      strip.style.gap = "6px";
      strip.style.padding = "8px 12px 2px 12px";

      sampleLabelEl = document.createElement("span");
      sampleLabelEl.className = "muted small";
      sampleLabelEl.style.fontWeight = "600";
      strip.appendChild(sampleLabelEl);

      MODEL_CHAT_SAMPLE_PROMPTS.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-secondary btn-sm";
        btn.setAttribute("data-model-sample", item.id);
        btn.style.fontSize = "0.76rem";
        btn.style.padding = "3px 9px";
        btn.addEventListener("click", () => {
          if (mcInput) {
            mcInput.value = currentLang === "bn" ? item.textBn : item.textEn;
            mcInput.focus();
          }
        });
        strip.appendChild(btn);
        sampleBtns.push({ btn, item });
      });

      mcForm.parentNode.insertBefore(strip, mcForm);
    }

    function renderModelChatHelperCopy() {
      const copy = UI_COPY[currentLang];
      if (headingEl) headingEl.textContent = copy.mcTitle;
      if (subEl) subEl.textContent = copy.mcSub;
      if (healthShortcutBtn) healthShortcutBtn.textContent = copy.mcCheckBtn;
      if (sampleLabelEl) sampleLabelEl.textContent = copy.mcSampleLabel;
      sampleBtns.forEach(({ btn, item }) => {
        btn.textContent = currentLang === "bn" ? item.labelBn : item.labelEn;
      });
    }

    renderModelChatHelperCopy();
    langListeners.push(renderModelChatHelperCopy);
  }

  /* --- Beginner-Friendly Live Inbox Banner & 1-Click Starter Replies --- */
  const INBOX_STARTER_REPLIES = [
    {
      id: "greet",
      labelEn: "Greeting",
      labelBn: "সালাম / স্বাগতম",
      textEn: "Hello! Thank you for messaging us. How can we help you today?",
      textBn: "আসসালামু আলাইকুম! মেসেজ করার জন্য ধন্যবাদ। কীভাবে আপনাকে সাহায্য করতে পারি?",
    },
    {
      id: "ask-booking",
      labelEn: "Ask Booking Details",
      labelBn: "সিরিয়ালের তথ্য নিন",
      textEn: "To confirm your appointment/booking, please share your name, phone number, and preferred date.",
      textBn: "সিরিয়াল বা বুকিং কনফার্ম করতে অনুগ্রহ করে আপনার নাম, মোবাইল নম্বর ও পছন্দের তারিখ জানান।",
    },
    {
      id: "confirm",
      labelEn: "Confirm Received",
      labelBn: "কনফার্ম মেসেজ",
      textEn: "Thank you! We received your details and our team will confirm shortly.",
      textBn: "ধন্যবাদ! আপনার তথ্য পেয়েছি। আমাদের টিম দ্রুত আপনার বুকিং কনফার্ম করে জানাবে।",
    },
    {
      id: "call-us",
      labelEn: "Invite Direct Call",
      labelBn: "সরাসরি কল",
      textEn: "For urgent assistance or detailed guidance, please call our office number directly.",
      textBn: "জরুরি প্রয়োজনে বা বিস্তারিত জানতে অনুগ্রহ করে আমাদের অফিস নম্বরে সরাসরি কল করুন।",
    },
  ];

  function readInboxTipDismissed() {
    try {
      return window.localStorage.getItem(INBOX_TIP_DISMISSED_KEY) === "true";
    } catch (_) {
      return false;
    }
  }

  function initInboxBeginnerHelpers() {
    const inboxTab = document.getElementById("tab-inbox");
    if (!inboxTab) return;

    let tipTitleEl = null;
    let tipBodyEl = null;
    let tipHideBtn = null;

    if (!document.getElementById("inbox-beginner-banner") && !readInboxTipDismissed()) {
      const banner = document.createElement("div");
      banner.id = "inbox-beginner-banner";
      banner.className = "card";
      banner.style.display = "flex";
      banner.style.flexWrap = "wrap";
      banner.style.alignItems = "center";
      banner.style.justifyContent = "space-between";
      banner.style.gap = "10px";
      banner.style.marginBottom = "12px";
      banner.style.padding = "10px 14px";
      banner.style.borderRadius = "12px";
      banner.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

      const textWrap = document.createElement("div");
      textWrap.className = "small";
      textWrap.style.flex = "1 1 320px";

      tipTitleEl = document.createElement("strong");
      tipTitleEl.style.marginRight = "6px";
      tipBodyEl = document.createElement("span");
      tipBodyEl.className = "muted";

      textWrap.appendChild(tipTitleEl);
      textWrap.appendChild(tipBodyEl);

      tipHideBtn = document.createElement("button");
      tipHideBtn.type = "button";
      tipHideBtn.id = "inbox-tip-dismiss-btn";
      tipHideBtn.className = "btn btn-secondary btn-sm";
      tipHideBtn.addEventListener("click", () => {
        banner.style.display = "none";
        try {
          window.localStorage.setItem(INBOX_TIP_DISMISSED_KEY, "true");
        } catch (_) {
          /* ignore */
        }
      });

      banner.appendChild(textWrap);
      banner.appendChild(tipHideBtn);
      inboxTab.insertBefore(banner, inboxTab.firstChild);
    }

    const replyForm = document.getElementById("manual-reply-form");
    const replyInput = document.getElementById("manual-reply-input");
    let starterLabelEl = null;
    const starterBtns = [];

    if (replyForm && replyForm.parentNode && !document.getElementById("inbox-starter-replies")) {
      const strip = document.createElement("div");
      strip.id = "inbox-starter-replies";
      strip.style.display = "flex";
      strip.style.flexWrap = "wrap";
      strip.style.alignItems = "center";
      strip.style.gap = "6px";
      strip.style.padding = "8px 12px 2px 12px";

      starterLabelEl = document.createElement("span");
      starterLabelEl.className = "muted small";
      starterLabelEl.style.fontWeight = "600";
      strip.appendChild(starterLabelEl);

      INBOX_STARTER_REPLIES.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-secondary btn-sm";
        btn.setAttribute("data-inbox-starter", item.id);
        btn.style.fontSize = "0.76rem";
        btn.style.padding = "3px 9px";
        btn.addEventListener("click", () => {
          if (replyInput) {
            replyInput.value = currentLang === "bn" ? item.textBn : item.textEn;
            replyInput.focus();
          }
        });
        strip.appendChild(btn);
        starterBtns.push({ btn, item });
      });

      replyForm.parentNode.insertBefore(strip, replyForm);
    }

    function renderInboxHelperCopy() {
      const copy = UI_COPY[currentLang];
      if (tipTitleEl) tipTitleEl.textContent = copy.inboxTipTitle;
      if (tipBodyEl) tipBodyEl.textContent = copy.inboxTipText;
      if (tipHideBtn) tipHideBtn.textContent = copy.inboxTipHide;
      if (starterLabelEl) starterLabelEl.textContent = copy.inboxStarterLabel;
      starterBtns.forEach(({ btn, item }) => {
        btn.textContent = currentLang === "bn" ? item.labelBn : item.labelEn;
      });
    }

    renderInboxHelperCopy();
    langListeners.push(renderInboxHelperCopy);
  }

  /* --- Beginner-Friendly Channel Setup Chooser (#tab-channels) --- */
  const CHANNEL_GUIDES = [
    {
      id: "wa-qr",
      badgeEn: "Easiest",
      badgeBn: "সবচেয়ে সহজ",
      titleEn: "WhatsApp via Phone QR",
      titleBn: "WhatsApp QR স্ক্যান",
      descEn: "Scan a QR code with your WhatsApp app just like WhatsApp Web — no Meta API needed.",
      descBn: "WhatsApp Web-এর মতো ফোন দিয়ে QR কোড স্ক্যান করেই চালু করুন — কোনো Meta API লাগবে না।",
      ctaEn: "Go to QR Scanner",
      ctaBn: "QR স্ক্যানারে যান",
      tipEn:
        "3 Steps: (1) Click Refresh QR below -> (2) Open WhatsApp on your phone -> Linked Devices -> Link a Device -> (3) Scan the QR code.",
      tipBn:
        "৩ ধাপ: (১) নিচে Refresh QR বাটনে ক্লিক করুন -> (২) ফোনে WhatsApp খুলে Linked Devices-এ যান -> (৩) QR কোড স্ক্যান করুন।",
      targetSelector: "#wa-qr-box",
    },
    {
      id: "messenger",
      badgeEn: "Facebook Page",
      badgeBn: "ফেসবুক পেজ",
      titleEn: "Facebook Page Messenger",
      titleBn: "Facebook পেজ মেসেঞ্জার",
      descEn: "Connect your Facebook Page so AI replies to Messenger chats and post comments.",
      descBn: "আপনার ফেসবুক পেজ যুক্ত করুন যেন AI মেসেঞ্জার চ্যাট ও পোস্ট কমেন্টে অটো রিপ্লাই দেয়।",
      ctaEn: "Go to Messenger Setup",
      ctaBn: "মেসেঞ্জার সেটআপে যান",
      tipEn:
        "3 Steps: (1) Copy the Webhook URL above into Meta Developer App -> (2) Paste your Page Access Token below -> (3) Click Save Channel Credentials.",
      tipBn:
        "৩ ধাপ: (১) উপরের Webhook URL কপি করে Meta Developer App-এ দিন -> (২) নিচে Page Access Token পেস্ট করুন -> (৩) Save বাটনে ক্লিক করুন।",
      headingPattern: /Facebook Page Messenger/i,
    },
    {
      id: "telegram",
      badgeEn: "Alerts",
      badgeBn: "অ্যালার্ট",
      titleEn: "Telegram Instant Alerts",
      titleBn: "Telegram ইনস্ট্যান্ট অ্যালার্ট",
      descEn: "Get instant mobile alerts whenever a customer books an appointment or needs a human.",
      descBn: "কাস্টমার সিরিয়াল/অর্ডার দিলে বা মানুষের সাহায্য চাইলে সাথে সাথে ফোনে Telegram অ্যালার্ট পান।",
      ctaEn: "Go to Telegram Setup",
      ctaBn: "Telegram সেটআপে যান",
      tipEn:
        "3 Steps: (1) Create a bot via @BotFather in Telegram -> (2) Paste Bot Token & your Chat ID below -> (3) Click Save.",
      tipBn:
        "৩ ধাপ: (১) Telegram-এ @BotFather থেকে বট বানান -> (২) নিচে Bot Token ও Chat ID পেস্ট করুন -> (৩) Save বাটনে ক্লিক করুন।",
      headingPattern: /Telegram Bot Instant Alerts/i,
    },
  ];

  function initChannelsBeginnerGuide() {
    const chTab = document.getElementById("tab-channels");
    const metaForm = document.getElementById("meta-settings-form");
    if (!chTab || !metaForm || document.getElementById("channels-beginner-guide-bar")) return;

    const bar = document.createElement("div");
    bar.id = "channels-beginner-guide-bar";
    bar.className = "card";
    bar.style.marginBottom = "16px";
    bar.style.padding = "16px 18px";
    bar.style.borderRadius = "14px";
    bar.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.flexWrap = "wrap";
    topRow.style.alignItems = "center";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "10px";

    const titleWrap = document.createElement("div");
    const heading = document.createElement("div");
    heading.style.fontWeight = "700";
    heading.style.fontSize = "1rem";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 0 0";
    titleWrap.appendChild(heading);
    titleWrap.appendChild(sub);

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.id = "channels-quick-copy-webhook";
    copyBtn.className = "btn btn-secondary btn-sm";
    copyBtn.addEventListener("click", () => {
      const origCopy = document.getElementById("copy-webhook-btn");
      if (origCopy) origCopy.click();
      tipBox.textContent = UI_COPY[currentLang].chCopied;
      tipBox.style.display = "block";
    });

    topRow.appendChild(titleWrap);
    topRow.appendChild(copyBtn);

    const grid = document.createElement("div");
    grid.style.display = "grid";
    grid.style.gridTemplateColumns = "repeat(auto-fit, minmax(210px, 1fr))";
    grid.style.gap = "12px";
    grid.style.marginTop = "12px";

    const tipBox = document.createElement("div");
    tipBox.id = "channels-step-tip";
    tipBox.className = "small";
    tipBox.style.marginTop = "12px";
    tipBox.style.padding = "10px 12px";
    tipBox.style.borderRadius = "10px";
    tipBox.style.background = "rgba(16, 185, 129, 0.12)";
    tipBox.style.color = "var(--text, inherit)";
    tipBox.style.fontWeight = "600";
    tipBox.style.display = "none";

    let activeGuide = null;
    const cardNodes = [];

    CHANNEL_GUIDES.forEach((guide) => {
      const box = document.createElement("div");
      box.setAttribute("data-channel-guide", guide.id);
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
      pill.style.display = "inline-block";
      pill.style.fontSize = "0.7rem";
      pill.style.fontWeight = "700";
      pill.style.padding = "2px 8px";
      pill.style.borderRadius = "999px";
      pill.style.marginBottom = "8px";
      pill.style.background = "rgba(16, 185, 129, 0.16)";
      pill.style.color = "var(--accent, #10b981)";

      const h4 = document.createElement("div");
      h4.style.fontWeight = "700";
      h4.style.fontSize = "0.94rem";
      h4.style.marginBottom = "4px";

      const p = document.createElement("div");
      p.className = "muted small";
      p.style.lineHeight = "1.45";

      top.appendChild(pill);
      top.appendChild(h4);
      top.appendChild(p);

      const goBtn = document.createElement("button");
      goBtn.type = "button";
      goBtn.className = "btn btn-secondary btn-sm";
      goBtn.style.alignSelf = "flex-start";
      goBtn.addEventListener("click", () => {
        activeGuide = guide;
        tipBox.textContent = currentLang === "bn" ? guide.tipBn : guide.tipEn;
        tipBox.style.display = "block";
        let targetEl = null;
        if (guide.targetSelector) {
          targetEl = chTab.querySelector(guide.targetSelector);
        } else if (guide.headingPattern) {
          const headers = Array.from(metaForm.querySelectorAll("h4.section-sub"));
          targetEl = headers.find((h) => guide.headingPattern.test(h.textContent || "")) || null;
        }
        if (targetEl) {
          targetEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      });

      box.appendChild(top);
      box.appendChild(goBtn);
      grid.appendChild(box);
      cardNodes.push({ pill, h4, p, goBtn, guide });
    });

    function renderChannelsGuideCopy() {
      const copy = UI_COPY[currentLang];
      heading.textContent = copy.chGuideTitle;
      sub.textContent = copy.chGuideSub;
      copyBtn.textContent = copy.chCopyWebhook;
      cardNodes.forEach(({ pill, h4, p, goBtn, guide }) => {
        pill.textContent = currentLang === "bn" ? guide.badgeBn : guide.badgeEn;
        h4.textContent = currentLang === "bn" ? guide.titleBn : guide.titleEn;
        p.textContent = currentLang === "bn" ? guide.descBn : guide.descEn;
        goBtn.textContent = currentLang === "bn" ? guide.ctaBn : guide.ctaEn;
      });
      if (activeGuide && tipBox.style.display === "block") {
        tipBox.textContent = currentLang === "bn" ? activeGuide.tipBn : activeGuide.tipEn;
      }
    }

    bar.appendChild(topRow);
    bar.appendChild(grid);
    bar.appendChild(tipBox);
    chTab.insertBefore(bar, chTab.firstChild);

    renderChannelsGuideCopy();
    langListeners.push(renderChannelsGuideCopy);
  }

  /* --- 1-Click AI Studio Persona Presets & Simple View Toggle --- */
  const AI_PERSONA_PRESETS = [
    {
      id: "clinic",
      labelEn: "Clinic / Healthcare Receptionist",
      labelBn: "ক্লিনিক / হেলথকেয়ার রিসেপশনিস্ট",
      prompt:
        "You are a warm, polite, and trustworthy clinic receptionist. Reply in the customer's language (Bengali, Banglish, or English) in 2-4 clear sentences using only verified facts from the Knowledge Base. For appointments/serials, politely ask for patient/parent name, age, phone number, and preferred date. Never prescribe medicine or give clinical diagnoses; for medical symptoms or post-op emergencies, politely escalate to our doctor/staff.",
    },
    {
      id: "shop",
      labelEn: "Online Shop / E-Commerce Helper",
      labelBn: "অনলাইন শপ / ই-কমার্স অ্যাসিস্ট্যান্ট",
      prompt:
        "You are a friendly and helpful online shop assistant. Reply concisely in the customer's language (Bengali, Banglish, or English) using verified prices and delivery policies from the Knowledge Base. When a customer wants to order, politely collect their name, mobile number, full delivery address, and product choice. Never invent prices or discounts.",
    },
    {
      id: "service",
      labelEn: "Service & Booking Assistant",
      labelBn: "সার্ভিস ও বুকিং অ্যাসিস্ট্যান্ট",
      prompt:
        "You are a professional, courteous customer support assistant. Answer service, location, and pricing questions accurately from the Knowledge Base in a clear, concise tone. Help customers book a callback or appointment by collecting their name, phone number, and preferred time.",
    },
    {
      id: "concise",
      labelEn: "Short & Polite Bangla + English",
      labelBn: "সংক্ষিপ্ত ও ভদ্র বাংলা+ইংরেজি",
      prompt:
        "Reply politely in 2-3 short, natural sentences matching the customer's language (Bengali, Banglish, or English). Stick strictly to verified Knowledge Base information. If you are unsure or the customer asks for a human, politely let them know a team member will follow up shortly.",
    },
  ];

  function readAiSimpleMode() {
    try {
      return window.localStorage.getItem(AI_SIMPLE_MODE_KEY) === "true";
    } catch (_) {
      return false;
    }
  }

  function saveAiSimpleMode(enabled) {
    try {
      window.localStorage.setItem(AI_SIMPLE_MODE_KEY, enabled ? "true" : "false");
    } catch (_) {
      /* ignore */
    }
  }

  function initAiStudioPresets() {
    const aiTab = document.getElementById("tab-ai-studio");
    const aiForm = document.getElementById("ai-settings-form");
    if (!aiTab || !aiForm || document.getElementById("ai-persona-presets-bar")) return;

    const bar = document.createElement("div");
    bar.id = "ai-persona-presets-bar";
    bar.className = "card";
    bar.style.marginBottom = "16px";
    bar.style.padding = "14px 16px";
    bar.style.borderRadius = "12px";
    bar.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.flexWrap = "wrap";
    topRow.style.alignItems = "center";
    topRow.style.justifyContent = "space-between";
    topRow.style.gap = "10px";

    const titleWrap = document.createElement("div");
    const heading = document.createElement("div");
    heading.style.fontWeight = "700";
    heading.style.fontSize = "0.95rem";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 0 0";
    titleWrap.appendChild(heading);
    titleWrap.appendChild(sub);

    const utilBtns = document.createElement("div");
    utilBtns.style.display = "flex";
    utilBtns.style.flexWrap = "wrap";
    utilBtns.style.gap = "8px";

    const simpleBtn = document.createElement("button");
    simpleBtn.type = "button";
    simpleBtn.id = "ai-simple-mode-btn";
    simpleBtn.className = "btn btn-secondary btn-sm";

    const simBtn = document.createElement("button");
    simBtn.type = "button";
    simBtn.id = "ai-scroll-simulator-btn";
    simBtn.className = "btn btn-secondary btn-sm";
    simBtn.addEventListener("click", () => {
      const cards = aiTab.querySelectorAll(".card");
      const simCard = Array.from(cards).find((c) => /Message Simulator/i.test(c.textContent || ""));
      if (simCard) simCard.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    utilBtns.appendChild(simpleBtn);
    utilBtns.appendChild(simBtn);
    topRow.appendChild(titleWrap);
    topRow.appendChild(utilBtns);

    const btnRow = document.createElement("div");
    btnRow.style.display = "flex";
    btnRow.style.flexWrap = "wrap";
    btnRow.style.gap = "8px";
    btnRow.style.marginTop = "10px";

    const notice = document.createElement("div");
    notice.id = "ai-persona-notice";
    notice.className = "small";
    notice.style.marginTop = "8px";
    notice.style.color = "var(--accent, #10b981)";
    notice.style.fontWeight = "600";
    notice.style.display = "none";

    const presetBtns = [];
    AI_PERSONA_PRESETS.forEach((preset) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm";
      btn.setAttribute("data-ai-persona", preset.id);
      btn.addEventListener("click", () => {
        const promptEl = aiForm.querySelector('textarea[name="system_prompt"]');
        if (promptEl) {
          promptEl.value = preset.prompt;
          promptEl.focus();
          promptEl.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        notice.textContent = UI_COPY[currentLang].aiPresetNotice;
        notice.style.display = "block";
      });
      btnRow.appendChild(btn);
      presetBtns.push({ btn, preset });
    });

    const advancedNodes = [];
    const subHeaders = Array.from(aiForm.querySelectorAll("h4.section-sub"));
    const routingHeader = subHeaders.find((h) => /Smart Model Routing/i.test(h.textContent || ""));
    const hoursHeader = subHeaders.find((h) => /Business Hours/i.test(h.textContent || ""));
    if (routingHeader && hoursHeader) {
      let cur = routingHeader;
      while (cur && cur !== hoursHeader) {
        advancedNodes.push(cur);
        cur = cur.nextElementSibling;
      }
    }

    let simpleMode = readAiSimpleMode();
    function applySimpleMode(enabled) {
      simpleMode = Boolean(enabled);
      saveAiSimpleMode(simpleMode);
      advancedNodes.forEach((el) => {
        el.style.display = simpleMode ? "none" : "";
      });
      renderAiPresetCopy();
    }

    function renderAiPresetCopy() {
      const copy = UI_COPY[currentLang];
      heading.textContent = copy.aiPresetTitle;
      sub.textContent = copy.aiPresetSub;
      simpleBtn.textContent = simpleMode ? copy.aiSimpleOn : copy.aiSimpleOff;
      simBtn.textContent = copy.aiTestBtn;
      presetBtns.forEach(({ btn, preset }) => {
        btn.textContent = currentLang === "bn" ? preset.labelBn : preset.labelEn;
      });
      if (notice.style.display === "block") {
        notice.textContent = copy.aiPresetNotice;
      }
    }

    simpleBtn.addEventListener("click", () => applySimpleMode(!simpleMode));

    bar.appendChild(topRow);
    bar.appendChild(btnRow);
    bar.appendChild(notice);
    aiTab.insertBefore(bar, aiTab.firstChild);

    applySimpleMode(simpleMode);
    langListeners.push(renderAiPresetCopy);
  }

  /* --- 1-Click Knowledge Base Starter Templates for Beginners --- */
  const KB_STARTER_TEMPLATES = [
    {
      id: "pricing",
      labelEn: "Services & Pricing",
      labelBn: "সার্ভিস ও দাম / ফি",
      en: {
        title: "Services & Pricing List",
        category: "Pricing",
        keywords: "price, fee, cost, package, dam, koto, দাম, ফি, খরচ",
        content:
          "Main Service / Package 1: [Write exact price here]\nMain Service / Package 2: [Write exact price here]\nIncluded benefits: [Write what is included]\nNote: No hidden charges.",
      },
      bn: {
        title: "সার্ভিস ও ফি / দামের তালিকা",
        category: "Pricing",
        keywords: "দাম, ফি, খরচ, প্যাকেজ, price, fee, koto, dam",
        content:
          "সার্ভিস / প্যাকেজ ১: [এখানে সঠিক দাম লিখুন]\nসার্ভিস / প্যাকেজ ২: [এখানে সঠিক দাম লিখুন]\nপ্যাকেজের সাথে যা থাকছে: [বিস্তারিত লিখুন]\nনোট: কোনো গোপন চার্জ নেই।",
      },
    },
    {
      id: "location",
      labelEn: "Location & Hours",
      labelBn: "ঠিকানা ও সময়সূচি",
      en: {
        title: "Business Address & Opening Hours",
        category: "Location",
        keywords: "address, location, map, open, time, hours, ঠিকানা, কোথায়, কয়টায়",
        content:
          "Address: [Write full shop/clinic address & landmark]\nOpening Days: Saturday to Thursday\nOpening Hours: 9:00 AM – 8:00 PM\nWeekly Off: Friday (or edit as needed)",
      },
      bn: {
        title: "প্রতিষ্ঠানের ঠিকানা ও খোলা থাকার সময়",
        category: "Location",
        keywords: "ঠিকানা, কোথায়, লোকেশন, সময়, কয়টায় খোলা, address, location, time",
        content:
          "ঠিকানা: [এখানে আপনার সম্পূর্ণ ঠিকানা ও পরিচিত ল্যান্ডমার্ক লিখুন]\nখোলা থাকে: শনিবার থেকে বৃহস্পতিবার\nসময়: সকাল ৯টা – রাত ৮টা\nসাপ্তাহিক বন্ধ: শুক্রবার (প্রয়োজনমতো পরিবর্তন করুন)",
      },
    },
    {
      id: "booking",
      labelEn: "Booking / Order Steps",
      labelBn: "সিরিয়াল / অর্ডার নিয়ম",
      en: {
        title: "How to Book an Appointment or Order",
        category: "Booking",
        keywords: "book, serial, appointment, order, confirm, সিরিয়াল, বুকিং, অর্ডার",
        content:
          "To confirm your booking/order, please send:\n1. Full Name\n2. Mobile Number\n3. Preferred Date / Delivery Address\nOur team will confirm shortly.",
      },
      bn: {
        title: "সিরিয়াল বুকিং বা অর্ডার করার নিয়ম",
        category: "Booking",
        keywords: "সিরিয়াল, বুকিং, অর্ডার, কনফার্ম, serial, booking, order",
        content:
          "সিরিয়াল বা অর্ডার কনফার্ম করতে অনুগ্রহ করে নিচের তথ্যগুলো দিন:\n১. আপনার নাম\n২. মোবাইল নম্বর\n৩. পছন্দের তারিখ / ঠিকানা\nআমাদের টিম দ্রুত কনফার্ম করে জানাবে।",
      },
    },
    {
      id: "contact",
      labelEn: "Contact & Urgent Help",
      labelBn: "জরুরি যোগাযোগ",
      en: {
        title: "Phone Number & Direct Support",
        category: "Support",
        keywords: "phone, call, number, urgent, human, doctor, ফোন, নাম্বার, জরুরি",
        content:
          "Direct Phone / WhatsApp: [Write your phone number]\nFor urgent issues or speaking directly with our staff, call us during business hours or reply 'call me'.",
      },
      bn: {
        title: "সরাসরি ফোন নম্বর ও জরুরি সাপোর্ট",
        category: "Support",
        keywords: "ফোন, নাম্বার, কল, জরুরি, মানুষ, phone, call, number, urgent",
        content:
          "সরাসরি কল / হোয়াটসঅ্যাপ: [এখানে আপনার ফোন নম্বর লিখুন]\nজরুরি প্রয়োজনে বা সরাসরি আমাদের প্রতিনিধির সাথে কথা বলতে অফিস সময়ে কল করুন।",
      },
    },
  ];

  function initKbStarterTemplates() {
    const kbTab = document.getElementById("tab-kb");
    const kbForm = document.getElementById("kb-form");
    if (!kbTab || !kbForm || document.getElementById("kb-starter-templates-bar")) return;

    const bar = document.createElement("div");
    bar.id = "kb-starter-templates-bar";
    bar.className = "card";
    bar.style.marginBottom = "14px";
    bar.style.padding = "14px 16px";
    bar.style.borderRadius = "12px";
    bar.style.border = "1px solid var(--border, rgba(16,185,129,0.28))";

    const heading = document.createElement("div");
    heading.style.fontWeight = "700";
    heading.style.fontSize = "0.95rem";

    const sub = document.createElement("p");
    sub.className = "muted small";
    sub.style.margin = "4px 0 10px 0";

    const btnRow = document.createElement("div");
    btnRow.style.display = "flex";
    btnRow.style.flexWrap = "wrap";
    btnRow.style.gap = "8px";

    const notice = document.createElement("div");
    notice.id = "kb-starter-notice";
    notice.className = "small";
    notice.style.marginTop = "8px";
    notice.style.color = "var(--accent, #10b981)";
    notice.style.fontWeight = "600";
    notice.style.display = "none";

    const chips = [];
    KB_STARTER_TEMPLATES.forEach((tpl) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-secondary btn-sm";
      btn.setAttribute("data-kb-starter", tpl.id);
      btn.addEventListener("click", () => {
        const data = currentLang === "bn" ? tpl.bn : tpl.en;
        const idEl = document.getElementById("kb-id");
        const titleEl = document.getElementById("kb-title");
        const catEl = document.getElementById("kb-category");
        const kwEl = document.getElementById("kb-keywords");
        const contentEl = document.getElementById("kb-content");
        const enabledEl = document.getElementById("kb-enabled");
        if (idEl) idEl.value = "";
        if (titleEl) titleEl.value = data.title;
        if (catEl) catEl.value = data.category;
        if (kwEl) kwEl.value = data.keywords;
        if (contentEl) {
          contentEl.value = data.content;
          contentEl.focus();
        }
        if (enabledEl) enabledEl.checked = true;
        notice.textContent = UI_COPY[currentLang].kbFilledNotice;
        notice.style.display = "block";
      });
      btnRow.appendChild(btn);
      chips.push({ btn, tpl });
    });

    function renderKbStarterCopy() {
      const copy = UI_COPY[currentLang];
      heading.textContent = copy.kbStarterTitle;
      sub.textContent = copy.kbStarterSub;
      chips.forEach(({ btn, tpl }) => {
        btn.textContent = "+ " + (currentLang === "bn" ? tpl.labelBn : tpl.labelEn);
      });
      if (notice.style.display === "block") {
        notice.textContent = copy.kbFilledNotice;
      }
    }

    bar.appendChild(heading);
    bar.appendChild(sub);
    bar.appendChild(btnRow);
    bar.appendChild(notice);
    kbTab.insertBefore(bar, kbTab.firstChild);

    renderKbStarterCopy();
    langListeners.push(renderKbStarterCopy);
  }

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
      a: "Go to Knowledge Base and add simple Question & Answer entries (or use the 1-Click Starter Templates). The AI automatically reads those facts before replying.",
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
    h3.style.margin = "0";
    h3.style.fontSize = "1.1rem";
    h3.style.fontWeight = "700";

    const sub = document.createElement("p");
    sub.className = "muted small";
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
    faqHeader.style.fontWeight = "700";
    faqHeader.style.fontSize = "0.95rem";
    faqHeader.style.margin = "8px 0 10px 0";

    function renderTroubleshooterCopy() {
      const copy = UI_COPY[currentLang];
      h3.textContent = copy.tsTitle;
      sub.textContent = copy.tsSub;
      faqHeader.textContent = copy.tsFaqHead;
    }
    renderTroubleshooterCopy();
    langListeners.push(renderTroubleshooterCopy);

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
    title.style.margin = "0";
    title.style.fontSize = "1.05rem";
    title.style.fontWeight = "700";

    const progressBadge = document.createElement("span");
    progressBadge.id = "quickstart-progress-badge";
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
    subtitle.style.margin = "4px 0 0 0";

    titleWrap.appendChild(titleRow);
    titleWrap.appendChild(subtitle);

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.flexWrap = "wrap";
    actions.style.alignItems = "center";
    actions.style.gap = "8px";

    const langBtn = document.createElement("button");
    langBtn.type = "button";
    langBtn.id = "quickstart-lang-btn";
    langBtn.className = "btn btn-secondary btn-sm";
    langBtn.addEventListener("click", toggleGuideLanguage);

    const helpBtn = document.createElement("button");
    helpBtn.type = "button";
    helpBtn.id = "troubleshooter-open-btn";
    helpBtn.className = "btn btn-primary btn-sm";
    helpBtn.addEventListener("click", () => {
      if (openTroubleshooterFn) openTroubleshooterFn();
    });

    const checkBtn = document.createElement("button");
    checkBtn.type = "button";
    checkBtn.className = "btn btn-secondary btn-sm";

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.id = "quickstart-toggle-btn";
    toggleBtn.className = "btn btn-secondary btn-sm";

    actions.appendChild(langBtn);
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
    UI_COPY.en.steps.forEach((step) => {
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
      pill.style.display = "inline-block";
      pill.style.fontSize = "0.72rem";
      pill.style.fontWeight = "700";
      pill.style.padding = "2px 8px";
      pill.style.borderRadius = "999px";
      pill.style.marginBottom = "8px";
      pill.style.background = "rgba(148, 163, 184, 0.2)";

      const h4 = document.createElement("div");
      h4.style.fontWeight = "700";
      h4.style.fontSize = "0.95rem";
      h4.style.marginBottom = "4px";

      const p = document.createElement("div");
      p.className = "muted small";
      p.style.lineHeight = "1.45";

      top.appendChild(pill);
      top.appendChild(h4);
      top.appendChild(p);

      const goBtn = document.createElement("button");
      goBtn.type = "button";
      goBtn.className = "btn btn-secondary btn-sm";
      goBtn.style.alignSelf = "flex-start";
      goBtn.addEventListener("click", () => navigateToTab(step.tab));

      box.appendChild(top);
      box.appendChild(goBtn);
      grid.appendChild(box);
      stepNodes[step.id] = { box, pill, h4, p, goBtn, num: step.num, done: false };
    });

    body.appendChild(barTrack);
    body.appendChild(grid);
    card.appendChild(header);
    card.appendChild(body);
    overview.insertBefore(card, overview.firstChild);

    let lastStatusLoaded = false;
    let lastDoneCount = 0;

    function renderQuickStartCopy() {
      const copy = UI_COPY[currentLang];
      title.textContent = copy.qsTitle;
      subtitle.textContent = copy.qsSubtitle;
      langBtn.textContent = copy.qsLangBtn;
      helpBtn.textContent = copy.qsTroubleshoot;
      checkBtn.textContent = copy.qsRefresh;
      toggleBtn.textContent = body.style.display === "none" ? copy.qsShow : copy.qsHide;
      copy.steps.forEach((step) => {
        const node = stepNodes[step.id];
        if (!node) return;
        node.h4.textContent = step.title;
        node.p.textContent = step.desc;
        node.goBtn.textContent = step.cta;
        node.pill.textContent = node.done ? copy.qsDoneLabel : copy.qsStepPrefix + node.num;
      });
      if (!lastStatusLoaded) {
        progressBadge.textContent = copy.qsChecking;
      } else if (lastDoneCount === copy.steps.length) {
        progressBadge.textContent = copy.qsAllReady;
      } else {
        progressBadge.textContent =
          currentLang === "bn"
            ? `${lastDoneCount} / ${copy.steps.length} ধাপ সম্পন্ন`
            : `${lastDoneCount} / ${copy.steps.length} Steps Done`;
      }
    }

    function setCollapsed(collapsed) {
      body.style.display = collapsed ? "none" : "block";
      toggleBtn.textContent = collapsed ? UI_COPY[currentLang].qsShow : UI_COPY[currentLang].qsHide;
      saveQuickStartCollapsed(collapsed);
    }

    setCollapsed(readQuickStartCollapsed());
    renderQuickStartCopy();
    langListeners.push(renderQuickStartCopy);

    toggleBtn.addEventListener("click", () => {
      setCollapsed(body.style.display !== "none");
    });

    async function refreshStatus() {
      const copy = UI_COPY[currentLang];
      const [settings, kb, stats] = await Promise.all([
        safeFetchJson("/api/settings"),
        safeFetchJson("/api/kb"),
        safeFetchJson("/api/stats"),
      ]);
      if (!settings && !kb && !stats) {
        lastStatusLoaded = false;
        progressBadge.textContent = copy.qsSignIn;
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
        node.done = isDone;
        node.pill.textContent = isDone ? UI_COPY[currentLang].qsDoneLabel : UI_COPY[currentLang].qsStepPrefix + node.num;
        node.pill.style.background = isDone ? "rgba(16, 185, 129, 0.18)" : "rgba(148, 163, 184, 0.2)";
        node.pill.style.color = isDone ? "var(--accent, #10b981)" : "inherit";
        node.box.style.borderColor = isDone
          ? "rgba(16, 185, 129, 0.45)"
          : "var(--border, rgba(148,163,184,0.28))";
      });

      lastStatusLoaded = true;
      lastDoneCount = doneCount;
      const pct = Math.round((doneCount / UI_COPY.en.steps.length) * 100);
      barFill.style.width = pct + "%";
      renderQuickStartCopy();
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
        id: "action:lang",
        label: "Switch Guide Language (বাংলা / English)",
        group: "Help",
        run: toggleGuideLanguage,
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

  function initInboxAutoResumeControls() {
    const qfBar = document.getElementById("inbox-quick-filters");
    if (!qfBar || document.getElementById("inbox-resume-all-btn")) return;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "inbox-resume-all-btn";
    btn.className = "btn btn-primary btn-xs hidden";
    btn.style.marginLeft = "auto";
    btn.dataset.pausedCount = "0";
    qfBar.appendChild(btn);

    function syncLabel() {
      const copy = UI_COPY[currentLang] || UI_COPY.en;
      btn.dataset.labelTpl = copy.resumeAllPausedBtn;
      const n = btn.dataset.pausedCount || "0";
      btn.textContent = copy.resumeAllPausedBtn.replace("{n}", n);
    }

    btn.addEventListener("click", async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      try {
        const res = await fetch("/api/contacts/resume-all-paused", {
          method: "POST",
          credentials: "same-origin",
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.ok) {
          const copy = UI_COPY[currentLang] || UI_COPY.en;
          const msg = copy.resumeAllPausedDone.replace("{n}", String(data.resumed || 0));
          if (typeof window.showToast === "function") {
            window.showToast(msg);
          }
          if (typeof window.loadContacts === "function") {
            await window.loadContacts();
          }
          if (window.state && window.state.selectedContactId && typeof window.loadThread === "function") {
            await window.loadThread(window.state.selectedContactId);
          }
        }
      } catch (_err) {
        // Ignore network errors cleanly
      } finally {
        btn.disabled = false;
      }
    });

    syncLabel();
    langListeners.push(syncLabel);
  }

  function initTelegramCommandsCheatSheet() {
    const testBtn = document.getElementById("test-telegram-btn");
    if (!testBtn || document.getElementById("telegram-commands-cheatsheet")) return;
    const hostCard = testBtn.closest(".card") || testBtn.parentElement;
    if (!hostCard) return;

    const COMMANDS = [
      { cmd: "/status", en: "Live AI, guardrails & today's traffic", bn: "লাইভ সিস্টেম, গার্ডরেইল ও আজকের রিপোর্ট" },
      { cmd: "/paused", en: "Paused chats + Auto-Resume countdown", bn: "পজড চ্যাট ও Auto-Resume কাউন্টডাউন" },
      { cmd: "/resume_all", en: "Resume all paused AI chats at once", bn: "এক কমান্ডে সব পজড AI চালু করুন" },
      { cmd: "/auto_resume 30", en: "Set Auto-Resume minutes (or off)", bn: "Auto-Resume মিনিট (অথবা off) সেট করুন" },
      { cmd: "/lang bn", en: "Lock reply language (bn / en / auto)", bn: "AI রিপ্লাইয়ের ভাষা লক করুন (bn / en / auto)" },
      { cmd: "/price_call 01743-945926", en: "Toggle Price Call Redirect or set phone", bn: "দাম জানতে কল রিডাইরেক্ট চালু/বন্ধ বা নম্বর" },
      { cmd: "/ai_on · /ai_off", en: "Global AI master switch", bn: "গ্লোবাল AI চালু বা বন্ধ করুন" },
      { cmd: "/teach <id> <ans>", en: "Teach a Knowledge Gap directly to KB", bn: "Knowledge Gap সরাসরি KB-তে শেখান" },
    ];

    const box = document.createElement("div");
    box.id = "telegram-commands-cheatsheet";
    box.className = "guide-box";
    box.style.marginTop = "14px";

    const title = document.createElement("div");
    title.className = "guide-title";
    const sub = document.createElement("p");
    sub.className = "hint";
    sub.style.margin = "4px 0 8px 0";

    const list = document.createElement("div");
    list.className = "tg-cmd-grid";
    list.style.display = "grid";
    list.style.gridTemplateColumns = "repeat(auto-fit, minmax(230px, 1fr))";
    list.style.gap = "6px";

    box.appendChild(title);
    box.appendChild(sub);
    box.appendChild(list);
    hostCard.appendChild(box);

    function render() {
      const copy = UI_COPY[currentLang] || UI_COPY.en;
      const isBn = currentLang === "bn";
      title.textContent = copy.tgCmdTitle;
      sub.textContent = copy.tgCmdSub;
      list.textContent = "";
      COMMANDS.forEach((item) => {
        const row = document.createElement("div");
        row.className = "tg-cmd-item";
        row.style.fontSize = "12px";
        row.style.padding = "6px 8px";
        row.style.borderRadius = "6px";
        row.style.border = "1px solid var(--border, #2a3342)";

        const code = document.createElement("code");
        code.textContent = item.cmd;
        code.style.fontWeight = "600";

        const desc = document.createElement("div");
        desc.className = "hint";
        desc.style.marginTop = "2px";
        desc.textContent = isBn ? item.bn : item.en;

        row.appendChild(code);
        row.appendChild(desc);
        list.appendChild(row);
      });
    }

    render();
    langListeners.push(render);
  }


  // ── v2.26.37: Overview Live AI Guardrails & 1-Click Quick Controls ──
  function initOverviewGuardrailsCard() {
    const overviewTab = document.getElementById("tab-overview");
    if (!overviewTab || document.getElementById("overview-guardrails-card")) return;

    const card = document.createElement("div");
    card.id = "overview-guardrails-card";
    card.className = "card";
    card.setAttribute("data-admin-only", "true");
    card.style.marginTop = "16px";
    card.style.marginBottom = "16px";

    const header = document.createElement("div");
    header.className = "card-header";
    header.style.display = "flex";
    header.style.flexWrap = "wrap";
    header.style.alignItems = "center";
    header.style.justifyContent = "space-between";
    header.style.gap = "10px";

    const titleWrap = document.createElement("div");
    const titleEl = document.createElement("h3");
    titleEl.style.margin = "0";
    const subEl = document.createElement("div");
    subEl.className = "muted small";
    titleWrap.appendChild(titleEl);
    titleWrap.appendChild(subEl);

    const actionsWrap = document.createElement("div");
    actionsWrap.style.display = "flex";
    actionsWrap.style.alignItems = "center";
    actionsWrap.style.gap = "8px";
    actionsWrap.style.flexWrap = "wrap";

    const resumeAllBtn = document.createElement("button");
    resumeAllBtn.type = "button";
    resumeAllBtn.id = "overview-resume-paused-btn";
    resumeAllBtn.className = "btn btn-sm btn-primary hidden";

    const studioJumpBtn = document.createElement("button");
    studioJumpBtn.type = "button";
    studioJumpBtn.className = "btn btn-sm btn-secondary";
    studioJumpBtn.addEventListener("click", () => {
      const target = document.querySelector('.nav-item[data-tab="ai-studio"]');
      if (target) target.click();
    });

    actionsWrap.appendChild(resumeAllBtn);
    actionsWrap.appendChild(studioJumpBtn);
    header.appendChild(titleWrap);
    header.appendChild(actionsWrap);

    const grid = document.createElement("div");
    grid.id = "overview-guardrails-grid";
    grid.style.display = "grid";
    grid.style.gridTemplateColumns = "repeat(auto-fit, minmax(220px, 1fr))";
    grid.style.gap = "12px";
    grid.style.marginTop = "10px";

    card.appendChild(header);
    card.appendChild(grid);

    const analyticsCard = overviewTab.querySelector(".analytics-card");
    if (analyticsCard && analyticsCard.parentNode === overviewTab) {
      overviewTab.insertBefore(card, analyticsCard);
    } else {
      overviewTab.appendChild(card);
    }

    let latestState = null;

    function notify(msg) {
      if (typeof window.showToast === "function") {
        window.showToast(msg);
      } else {
        const toast = document.getElementById("toast");
        if (toast) {
          toast.textContent = msg;
          toast.classList.remove("hidden");
          window.setTimeout(() => toast.classList.add("hidden"), 3000);
        }
      }
    }

    async function sendToggle(key, value) {
      try {
        const resp = await fetch("/api/guardrails/toggle", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify({ key, value }),
        });
        const data = await resp.json();
        if (!resp.ok) {
          notify(data.detail || "Failed to update guardrail.");
          return;
        }
        latestState = data.guardrails;
        render();
        const isBn = currentLang === "bn";
        notify(isBn ? "গার্ডরেইল আপডেট হয়েছে" : "Guardrail updated");
      } catch (_err) {
        notify("Network error updating guardrail.");
      }
    }

    resumeAllBtn.addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/contacts/resume-all-paused", {
          method: "POST",
          credentials: "same-origin",
        });
        const data = await resp.json();
        if (resp.ok) {
          const isBn = currentLang === "bn";
          const n = data.resumed || 0;
          notify(isBn ? `${n} জন কাস্টমারের AI চালু হয়েছে` : `Resumed AI for ${n} contact(s)`);
          await fetchState();
        }
      } catch (_err) {
        notify("Failed to resume paused contacts.");
      }
    });

    function buildTile(title, badgeText, badgeOn, detailText, controlEl) {
      const tile = document.createElement("div");
      tile.style.padding = "12px";
      tile.style.borderRadius = "10px";
      tile.style.border = "1px solid var(--border, rgba(148,163,184,0.22))";
      tile.style.background = "var(--surface-2, rgba(15,23,42,0.03))";
      tile.style.display = "flex";
      tile.style.flexDirection = "column";
      tile.style.gap = "8px";

      const top = document.createElement("div");
      top.style.display = "flex";
      top.style.alignItems = "center";
      top.style.justifyContent = "space-between";
      top.style.gap = "8px";

      const name = document.createElement("strong");
      name.style.fontSize = "13px";
      name.textContent = title;

      const badge = document.createElement("span");
      badge.style.fontSize = "11px";
      badge.style.fontWeight = "600";
      badge.style.padding = "2px 8px";
      badge.style.borderRadius = "999px";
      badge.style.background = badgeOn ? "rgba(16,185,129,0.16)" : "rgba(148,163,184,0.18)";
      badge.style.color = badgeOn ? "#059669" : "var(--muted, #64748b)";
      badge.textContent = badgeText;

      top.appendChild(name);
      top.appendChild(badge);

      const det = document.createElement("div");
      det.className = "muted small";
      det.style.fontSize = "12px";
      det.style.minHeight = "18px";
      det.textContent = detailText;

      tile.appendChild(top);
      tile.appendChild(det);
      tile.appendChild(controlEl);
      return tile;
    }

    function render() {
      const isBn = currentLang === "bn";
      titleEl.textContent = isBn
        ? "🛡️ AI গার্ডরেইল ও কুইক কন্ট্রোল"
        : "🛡️ AI Guardrails & Quick Controls";
      subEl.textContent = isBn
        ? "এক ক্লিকে Welcome SMS, Auto-Resume (30m), Price Call ও রিপ্লাই ভাষা নিয়ন্ত্রণ করুন"
        : "1-click live controls for Welcome SMS, Auto-Resume (30m), Price Call Redirect & Reply Language";
      studioJumpBtn.textContent = isBn ? "বিস্তারিত সেটিংস ↗" : "Full Settings ↗";

      if (!latestState) return;
      const g = latestState;

      const pausedN = Number(g.paused_contacts_count || 0);
      if (pausedN > 0) {
        resumeAllBtn.classList.remove("hidden");
        resumeAllBtn.textContent = isBn
          ? `▶ সব পজড AI চালু করুন (${pausedN})`
          : `▶ Resume All Paused (${pausedN})`;
      } else {
        resumeAllBtn.classList.add("hidden");
      }

      grid.textContent = "";

      // 1. Welcome SMS tile
      const wmOn = !!(g.welcome_message && g.welcome_message.enabled);
      const wmConfigured = !!(g.welcome_message && g.welcome_message.configured);
      const wmBtn = document.createElement("button");
      wmBtn.type = "button";
      wmBtn.className = wmOn ? "btn btn-sm btn-secondary" : "btn btn-sm btn-primary";
      wmBtn.textContent = wmOn
        ? (isBn ? "বন্ধ করুন" : "Turn OFF")
        : (isBn ? "চালু করুন" : "Turn ON");
      wmBtn.addEventListener("click", () => sendToggle("welcome_message_enabled", !wmOn));
      const wmDetail = wmConfigured
        ? (g.welcome_message.preview || "")
        : (isBn ? "মেসেজ এখনো সেট করা হয়নি (AI Studio-তে লিখুন)" : "Message text not set yet (edit in AI Studio)");
      grid.appendChild(
        buildTile(
          isBn ? "ওয়েলকাম মেসেজ (First SMS)" : "Welcome SMS (First Message)",
          wmOn ? "ON" : "OFF",
          wmOn,
          wmDetail,
          wmBtn
        )
      );

      // 2. Auto-Resume AI tile
      const arOn = !!(g.auto_resume && g.auto_resume.enabled);
      const arMins = (g.auto_resume && g.auto_resume.minutes) || 30;
      const arControls = document.createElement("div");
      arControls.style.display = "flex";
      arControls.style.gap = "6px";
      arControls.style.flexWrap = "wrap";
      const arToggleBtn = document.createElement("button");
      arToggleBtn.type = "button";
      arToggleBtn.className = arOn ? "btn btn-sm btn-secondary" : "btn btn-sm btn-primary";
      arToggleBtn.textContent = arOn ? (isBn ? "অফ" : "OFF") : (isBn ? "অন" : "ON");
      arToggleBtn.addEventListener("click", () => sendToggle("auto_resume_enabled", !arOn));
      arControls.appendChild(arToggleBtn);
      [15, 30, 60].forEach((m) => {
        const mb = document.createElement("button");
        mb.type = "button";
        mb.className = arOn && arMins === m ? "btn btn-sm btn-primary" : "btn btn-sm btn-secondary";
        mb.textContent = `${m}m`;
        mb.addEventListener("click", () => sendToggle("auto_resume_minutes", m));
        arControls.appendChild(mb);
      });
      grid.appendChild(
        buildTile(
          isBn ? "হিউম্যান টেকওভার Auto-Resume" : "Human Takeover Auto-Resume",
          arOn ? `${arMins}m` : "OFF",
          arOn,
          isBn
            ? `আপনি রিপ্লাই দেওয়ার ${arMins} মিনিট পর AI নিজেই চালু হবে`
            : `AI auto-resumes ${arMins} min after manual human reply`,
          arControls
        )
      );

      // 3. Price Direct-Call Redirect tile
      const pcOn = !!(g.price_call_redirect && g.price_call_redirect.enabled);
      const pcPhone = (g.price_call_redirect && g.price_call_redirect.phone) || "";
      const pcBtn = document.createElement("button");
      pcBtn.type = "button";
      pcBtn.className = pcOn ? "btn btn-sm btn-secondary" : "btn btn-sm btn-primary";
      pcBtn.textContent = pcOn
        ? (isBn ? "বন্ধ করুন" : "Turn OFF")
        : (isBn ? "চালু করুন" : "Turn ON");
      pcBtn.addEventListener("click", () => sendToggle("price_call_redirect_enabled", !pcOn));
      grid.appendChild(
        buildTile(
          isBn ? "দাম জিজ্ঞেস করলে কল-রিডাইরেক্ট" : "Price → Direct Call Redirect",
          pcOn ? "ON" : "OFF",
          pcOn,
          pcPhone
            ? (isBn ? `কল নম্বর: ${pcPhone}` : `Phone: ${pcPhone}`)
            : (isBn ? "ফোন নম্বর সেট করুন (AI Studio)" : "Set phone in AI Studio"),
          pcBtn
        )
      );

      // 4. Reply Language Lock tile
      const langMode = (g.reply_language && g.reply_language.mode) || "bn";
      const langControls = document.createElement("div");
      langControls.style.display = "flex";
      langControls.style.gap = "6px";
      langControls.style.flexWrap = "wrap";
      [
        { code: "bn", label: "বাংলা" },
        { code: "en", label: "EN" },
        { code: "auto", label: "Auto" },
      ].forEach((opt) => {
        const lb = document.createElement("button");
        lb.type = "button";
        lb.className = langMode === opt.code ? "btn btn-sm btn-primary" : "btn btn-sm btn-secondary";
        lb.textContent = opt.label;
        lb.addEventListener("click", () => sendToggle("reply_language", opt.code));
        langControls.appendChild(lb);
      });
      grid.appendChild(
        buildTile(
          isBn ? "AI রিপ্লাই ভাষা (Language Lock)" : "AI Reply Language Lock",
          langMode.toUpperCase(),
          true,
          (g.reply_language && g.reply_language.label) || "বাংলা (bn)",
          langControls
        )
      );
    }

    async function fetchState() {
      try {
        const resp = await fetch("/api/guardrails/status", { credentials: "same-origin" });
        if (!resp.ok) return;
        latestState = await resp.json();
        render();
      } catch (_err) {
        // Silent when unauthenticated on login screen
      }
    }

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", fetchState);
    const overviewNav = document.querySelector('.nav-item[data-tab="overview"]');
    if (overviewNav) overviewNav.addEventListener("click", fetchState);

    render();
    fetchState();
    langListeners.push(render);
  }


  // ── v2.26.38: Overview Failed Outbound Messages Bulk Retry Recovery Card ──
  function initOverviewFailedMessagesCard() {
    const overviewTab = document.getElementById("tab-overview");
    if (!overviewTab || document.getElementById("overview-failed-messages-card")) return;

    const card = document.createElement("div");
    card.id = "overview-failed-messages-card";
    card.className = "card hidden";
    card.style.marginTop = "16px";
    card.style.marginBottom = "16px";

    const header = document.createElement("div");
    header.className = "card-header";
    header.style.display = "flex";
    header.style.flexWrap = "wrap";
    header.style.alignItems = "center";
    header.style.justifyContent = "space-between";
    header.style.gap = "10px";

    const titleWrap = document.createElement("div");
    const titleEl = document.createElement("h3");
    titleEl.style.margin = "0";
    const subEl = document.createElement("div");
    subEl.className = "muted small";
    titleWrap.appendChild(titleEl);
    titleWrap.appendChild(subEl);

    const actions = document.createElement("div");
    actions.style.display = "flex";
    actions.style.flexWrap = "wrap";
    actions.style.alignItems = "center";
    actions.style.gap = "8px";

    const retryWaBtn = document.createElement("button");
    retryWaBtn.type = "button";
    retryWaBtn.className = "btn btn-sm btn-secondary hidden";

    const retryFbBtn = document.createElement("button");
    retryFbBtn.type = "button";
    retryFbBtn.className = "btn btn-sm btn-secondary hidden";

    const retryAllBtn = document.createElement("button");
    retryAllBtn.type = "button";
    retryAllBtn.id = "overview-retry-all-btn";
    retryAllBtn.className = "btn btn-sm btn-primary";

    actions.appendChild(retryWaBtn);
    actions.appendChild(retryFbBtn);
    actions.appendChild(retryAllBtn);

    header.appendChild(titleWrap);
    header.appendChild(actions);

    const statusLine = document.createElement("div");
    statusLine.className = "muted small";
    statusLine.style.padding = "0 16px 12px 16px";
    statusLine.style.display = "none";

    card.appendChild(header);
    card.appendChild(statusLine);

    const guardrailsCard = document.getElementById("overview-guardrails-card");
    if (guardrailsCard && guardrailsCard.parentNode === overviewTab) {
      overviewTab.insertBefore(card, guardrailsCard);
    } else {
      overviewTab.insertBefore(card, overviewTab.firstChild);
    }

    let items = [];
    let busy = false;

    function isBn() {
      return currentLang === "bn";
    }

    function render() {
      const bn = isBn();
      const total = items.length;
      if (total === 0) {
        if (!statusLine.textContent) card.classList.add("hidden");
        return;
      }
      card.classList.remove("hidden");
      const waCount = items.filter((m) => (m.platform || "").toLowerCase() === "whatsapp").length;
      const fbCount = items.filter((m) => (m.platform || "").toLowerCase() === "messenger").length;

      titleEl.textContent = bn
        ? `ব্যর্থ মেসেজ রিকভারি (${total})`
        : `Failed Outbound Recovery (${total})`;
      subEl.textContent = bn
        ? `WhatsApp: ${waCount} • Messenger: ${fbCount} — এক ক্লিকে আবার পাঠান`
        : `WhatsApp: ${waCount} • Messenger: ${fbCount} — retry delivery in one click`;

      retryAllBtn.disabled = busy;
      retryAllBtn.textContent = busy
        ? bn
          ? "পাঠানো হচ্ছে..."
          : "Retrying..."
        : bn
        ? `সবগুলো রিট্রাই (${total})`
        : `Retry All (${total})`;

      if (waCount > 0 && fbCount > 0) {
        retryWaBtn.classList.remove("hidden");
        retryWaBtn.disabled = busy;
        retryWaBtn.textContent = bn ? `WhatsApp (${waCount})` : `Retry WA (${waCount})`;
        retryFbBtn.classList.remove("hidden");
        retryFbBtn.disabled = busy;
        retryFbBtn.textContent = bn ? `Messenger (${fbCount})` : `Retry FB (${fbCount})`;
      } else {
        retryWaBtn.classList.add("hidden");
        retryFbBtn.classList.add("hidden");
      }
    }

    async function fetchFailed() {
      try {
        const resp = await fetch("/api/messages/failed?limit=200", { credentials: "same-origin" });
        if (!resp.ok) return;
        const data = await resp.json();
        items = Array.isArray(data) ? data : [];
        if (items.length === 0) {
          card.classList.add("hidden");
          statusLine.style.display = "none";
          statusLine.textContent = "";
        } else {
          render();
        }
      } catch (_err) {
        // Silent when unauthenticated
      }
    }

    async function runBulkRetry(platform) {
      if (busy || items.length === 0) return;
      busy = true;
      render();
      try {
        const resp = await fetch("/api/messages/retry-all", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform: platform || null, limit: 20 }),
        });
        if (!resp.ok) {
          const err = await resp.json().catch(() => ({}));
          statusLine.style.display = "block";
          statusLine.textContent = err.detail || (isBn() ? "রিট্রাই ব্যর্থ হয়েছে।" : "Bulk retry failed.");
        } else {
          const res = await resp.json();
          statusLine.style.display = "block";
          statusLine.textContent = isBn()
            ? `সম্পন্ন: সফল ${res.succeeded}টি, ব্যর্থ ${res.failed}টি, বাকি ${res.remaining}টি।`
            : `Done: ${res.succeeded} sent, ${res.failed} failed, ${res.remaining} remaining.`;
          await fetchFailed();
          if (res.remaining === 0) {
            card.classList.remove("hidden");
            statusLine.style.display = "block";
          }
        }
      } catch (_err) {
        statusLine.style.display = "block";
        statusLine.textContent = isBn() ? "নেটওয়ার্ক ত্রুটি হয়েছে।" : "Network error while retrying.";
      } finally {
        busy = false;
        render();
      }
    }

    retryAllBtn.addEventListener("click", () => runBulkRetry(null));
    retryWaBtn.addEventListener("click", () => runBulkRetry("whatsapp"));
    retryFbBtn.addEventListener("click", () => runBulkRetry("messenger"));

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", fetchFailed);
    const overviewNav = document.querySelector('.nav-item[data-tab="overview"]');
    if (overviewNav) overviewNav.addEventListener("click", fetchFailed);

    fetchFailed();
    langListeners.push(render);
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
    initInboxBeginnerHelpers();
    initModelChatBeginnerPrompts();
    initLeadsBeginnerHelpers();
    initAiStudioPresets();
    initWelcomeMessageSection();
    initAutoResumeSection();
    initReplyLanguageSection();
    initPriceCallRedirectSection();
    initSimulatorQuickTests();
    initInboxAutoResumeControls();
    initTelegramCommandsCheatSheet();
    initOverviewGuardrailsCard();
    initOverviewFailedMessagesCard();
    initKbStarterTemplates();
    initChannelsBeginnerGuide();
    initCommandPalette();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
