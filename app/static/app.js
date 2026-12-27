(() => {
  const QUICK_WORKS = [
    ["T", "T0251", "般若波羅蜜多心經"],
    ["T", "T0235", "金剛般若波羅蜜經"],
    ["T", "T0262", "妙法蓮華經"],
    ["T", "T0279", "大方廣佛華嚴經"],
    ["T", "T0945", "大佛頂首楞嚴經"],
    ["T", "T2008", "六祖大師法寶壇經"],
    ["T", "T0475", "維摩詰所說經"],
    ["T", "T0366", "佛說阿彌陀經"],
  ];

  const LS_THEME = "cbeta_theme";
  const LS_SIZE = "cbeta_font_size";
  const LS_BOOKMARKS = "cbeta_bookmarks";
  const LS_LAST = "cbeta_last_read";

  const state = {
    catalog: null,
    canonFilter: "ALL",
    query: "",
    tab: "catalog",        // "catalog" | "toc" | "bookmarks"
    listLimit: 120,
    currentWork: null,
    currentJuan: "001",
    viewMode: "source",    // "source" | "translation"
    selectedTr: null,      // "lang/edition"
    currentToc: null,      // payload from /api/translation-toc/...
    currentChapterIdx: 0,
    fontSize: parseInt(localStorage.getItem(LS_SIZE) || "19", 10),
    bookmarks: loadJSON(LS_BOOKMARKS, []),
    lastRead: loadJSON(LS_LAST, null),
    scrollSaveTimer: null,
    activeReqId: 0,
    readerToken: null,
  };

  async function ensureReaderToken(force = false) {
    if (state.readerToken && !force) return state.readerToken;
    const res = await fetch("/api/reader-token", { credentials: "same-origin", cache: "no-store" });
    if (!res.ok) throw new Error("無法取得閱讀憑證");
    const data = await res.json();
    state.readerToken = data.token;
    return state.readerToken;
  }

  async function fetchTranslationApi(url) {
    let tok = await ensureReaderToken(false);
    let res = await fetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Reader-Token": tok },
    });
    if (res.status === 403) {
      tok = await ensureReaderToken(true);
      res = await fetch(url, {
        credentials: "same-origin",
        cache: "no-store",
        headers: { "X-Reader-Token": tok },
      });
    }
    return res;
  }

  function loadJSON(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key) || "null") ?? fallback; } catch { return fallback; }
  }
  function saveJSON(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch {}
  }

  const $ = (id) => document.getElementById(id);
  const appEl = $("app");
  const readerEl = $("reader");
  const homeView = $("homeView");
  const docView = $("docView");
  const workList = $("workList");
  const listMeta = $("listMeta");
  const searchInput = $("searchInput");
  const canonSelect = $("canonSelect");
  const juanSelect = $("juanSelect");
  const chapterSelect = $("chapterSelect");
  const viewModeWrap = $("viewModeWrap");
  const translationSelect = $("translationSelect");
  const textStage = $("textStage");
  const paneSource = $("paneSource");
  const paneTranslation = $("paneTranslation");
  const sutraBody = $("sutraBody");
  const trBody = $("trBody");
  const bookmarkBtn = $("bookmarkBtn");
  const downloadBtn = $("downloadBtn");
  const tabToc = $("tabToc");
  const srcNavRow = $("srcNavRow");
  const trNavRow = $("trNavRow");
  const inlineTocDetails = $("inlineTocDetails");

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(LS_THEME, theme);
    document.querySelectorAll(".theme-dot").forEach((b) => {
      b.classList.toggle("active", b.dataset.theme === theme);
    });
  }
  function applyFontSize(sz) {
    sz = Math.min(30, Math.max(14, sz));
    state.fontSize = sz;
    document.documentElement.style.setProperty("--reading-size", `${sz}px`);
    localStorage.setItem(LS_SIZE, String(sz));
  }
  applyTheme(localStorage.getItem(LS_THEME) || "paper");
  applyFontSize(state.fontSize);

  document.querySelectorAll(".theme-dot").forEach((b) => b.addEventListener("click", () => applyTheme(b.dataset.theme)));
  $("fontDecBtn").addEventListener("click", () => applyFontSize(state.fontSize - 1));
  $("fontIncBtn").addEventListener("click", () => applyFontSize(state.fontSize + 1));

  const isMobile = () => window.innerWidth <= 900;
  $("toggleSidebarBtn").addEventListener("click", () => {
    if (isMobile()) appEl.classList.toggle("mobile-sidebar-open");
    else appEl.classList.toggle("sidebar-collapsed");
  });
  $("closeSidebarBtn").addEventListener("click", () => appEl.classList.remove("mobile-sidebar-open"));
  $("backdrop").addEventListener("click", () => appEl.classList.remove("mobile-sidebar-open"));

  function setActiveTab(tabName) {
    state.tab = tabName;
    $("tabCatalog").classList.toggle("active", tabName === "catalog");
    tabToc.classList.toggle("active", tabName === "toc");
    $("tabBookmarks").classList.toggle("active", tabName === "bookmarks");
    $("searchBox").hidden = tabName === "toc";
    $("canonSelectWrap").hidden = tabName === "toc";
    renderList();
  }
  $("tabCatalog").addEventListener("click", () => setActiveTab("catalog"));
  tabToc.addEventListener("click", () => setActiveTab("toc"));
  $("tabBookmarks").addEventListener("click", () => setActiveTab("bookmarks"));

  canonSelect.addEventListener("change", () => {
    state.canonFilter = canonSelect.value;
    state.listLimit = 120;
    setActiveTab("catalog");
  });

  let searchTimer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = searchInput.value.trim();
      state.listLimit = 120;
      if (state.tab !== "catalog") setActiveTab("catalog");
      else renderList();
    }, 80);
  });

  // View mode switch
  viewModeWrap.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextMode = btn.dataset.mode;
      if (nextMode === state.viewMode || !state.currentWork) return;
      state.viewMode = nextMode;
      applyViewMode();
      if (state.viewMode === "translation") {
        await ensureAndRenderTranslation();
        if (state.currentToc && state.currentToc.chapters.length > 0) setActiveTab("toc");
      } else {
        await loadSourceText(state.currentWork.canon, state.currentWork.work_id, state.currentJuan);
        setActiveTab("catalog");
      }
      updateNavControls();
      updateDownloadBtn();
      updateBookmarkBtn();
    });
  });

  translationSelect.addEventListener("change", async () => {
    state.selectedTr = translationSelect.value;
    state.currentToc = null;
    state.currentChapterIdx = 0;
    if (state.viewMode === "translation" && state.currentWork) {
      await ensureAndRenderTranslation();
    }
    updateNavControls();
    updateDownloadBtn();
    updateBookmarkBtn();
  });

  function applyViewMode() {
    viewModeWrap.querySelectorAll(".seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === state.viewMode);
    });
    textStage.className = `text-stage mode-${state.viewMode}`;
    paneSource.hidden = state.viewMode === "translation";
    paneTranslation.hidden = state.viewMode !== "translation";

    const hasTrMode = state.viewMode === "translation" && !!state.selectedTr;
    srcNavRow.hidden = state.viewMode === "translation";
    trNavRow.hidden = !hasTrMode;
    inlineTocDetails.hidden = !(hasTrMode && state.currentToc && state.currentToc.total_chapters > 1);
    tabToc.hidden = !(hasTrMode && state.currentToc && state.currentToc.chapters.length > 0);
    if (tabToc.hidden && state.tab === "toc") setActiveTab("catalog");
  }

  // Bookmarks
  function currentBookmarkObj() {
    if (!state.currentWork) return null;
    const { canon, work_id, title } = state.currentWork;
    if (state.viewMode === "translation" && state.selectedTr) {
      const [lang, edition] = state.selectedTr.split("/");
      const chTitle = state.currentToc?.chapters[state.currentChapterIdx]?.title || `第 ${state.currentChapterIdx + 1} 章`;
      return {
        key: `tr/${canon}/${work_id}/${lang}/${edition}/${state.currentChapterIdx}`,
        href: `#/${canon}/${work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(edition)}/${state.currentChapterIdx}`,
        label: `譯 · ${work_id}`,
        sub: chTitle,
        title,
      };
    }
    return {
      key: `${canon}/${work_id}/${state.currentJuan}`,
      href: `#/${canon}/${work_id}/${state.currentJuan}`,
      label: work_id,
      sub: state.currentJuan === "merged" ? "整經" : `卷 ${state.currentJuan}`,
      title,
    };
  }
  function updateBookmarkBtn() {
    const obj = currentBookmarkObj();
    if (!obj) { bookmarkBtn.hidden = true; return; }
    bookmarkBtn.hidden = false;
    const on = state.bookmarks.some((b) => b.key === obj.key);
    bookmarkBtn.textContent = on ? "★" : "☆";
    bookmarkBtn.classList.toggle("bookmarked", on);
    bookmarkBtn.title = on ? "取消書籤" : "加入書籤";
  }
  bookmarkBtn.addEventListener("click", () => {
    const obj = currentBookmarkObj();
    if (!obj) return;
    if (state.bookmarks.some((b) => b.key === obj.key)) {
      state.bookmarks = state.bookmarks.filter((b) => b.key !== obj.key);
    } else {
      state.bookmarks.unshift({ ...obj, ts: Date.now() });
    }
    saveJSON(LS_BOOKMARKS, state.bookmarks);
    updateBookmarkBtn();
    if (state.tab === "bookmarks") renderList();
  });

  function updateDownloadBtn() {
    if (!state.currentWork || state.viewMode === "translation") {
      downloadBtn.hidden = true;
      downloadBtn.removeAttribute("href");
      return;
    }
    const { canon, work_id } = state.currentWork;
    downloadBtn.hidden = false;
    downloadBtn.href = `/api/download/${canon}/${work_id}/${state.currentJuan}`;
    downloadBtn.title = state.currentJuan === "merged" ? "下載整經 TXT" : `下載第 ${state.currentJuan} 卷 TXT`;
  }

  // Anti-copy / anti-save / anti-print guards for translation pane only
  for (const evt of ["contextmenu", "copy", "cut", "dragstart"]) {
    paneTranslation.addEventListener(evt, (e) => {
      if (state.viewMode === "translation") e.preventDefault();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (state.viewMode === "translation" && (e.ctrlKey || e.metaKey)) {
      const k = e.key.toLowerCase();
      if (k === "s" || k === "p" || k === "c") {
        e.preventDefault();
      }
    }
  });

  // Save reading position
  readerEl.addEventListener("scroll", () => {
    if (!state.currentWork) return;
    clearTimeout(state.scrollSaveTimer);
    state.scrollSaveTimer = setTimeout(() => {
      const obj = currentBookmarkObj();
      if (obj) {
        state.lastRead = { ...obj, scrollTop: Math.round(readerEl.scrollTop), ts: Date.now() };
        saveJSON(LS_LAST, state.lastRead);
      }
    }, 250);
  });

  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT") return;
    if (!state.currentWork) return;
    if (e.key === "ArrowLeft") navigateDelta(-1);
    else if (e.key === "ArrowRight") navigateDelta(1);
  });

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function formatBytes(b) {
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / 1024 / 1024).toFixed(2)} MB`;
  }

  // Safe inline **bold** DOM builder (zero innerHTML injection!)
  function appendRichText(el, text) {
    const re = /\*\*(.+?)\*\*/g;
    let last = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m.index > last) el.appendChild(document.createTextNode(text.slice(last, m.index)));
      const st = document.createElement("strong");
      st.className = "md-bold";
      st.textContent = m[1];
      el.appendChild(st);
      last = m.index + m[0].length;
    }
    if (last < text.length) el.appendChild(document.createTextNode(text.slice(last)));
  }

  function renderSourceParagraphs(container, text) {
    container.innerHTML = "";
    const blocks = text.split(/\n{2,}/);
    const frag = document.createDocumentFragment();
    for (const blk of blocks) {
      const cleaned = blk.replace(/^\n+|\n+$/g, "");
      if (!cleaned) continue;
      const p = document.createElement("p");
      const trimmed = cleaned.trim();
      if (!cleaned.includes("\n") && trimmed.length <= 48 &&
          /(品第|卷第|序$|跋$|讚$|No\.\s*\d+)/.test(trimmed) && !/[。！？，；]/.test(trimmed)) {
        p.className = "sutra-heading";
      }
      p.textContent = cleaned;
      frag.appendChild(p);
    }
    container.appendChild(frag);
  }

  function renderTranslationChapter(container, ch) {
    container.innerHTML = "";
    const frag = document.createDocumentFragment();
    if (ch.title) {
      const h2 = document.createElement("h2");
      h2.className = "md-ch-title";
      h2.textContent = ch.title;
      frag.appendChild(h2);
    }
    for (const blk of (ch.blocks || [])) {
      if (blk.type === "sub_heading") {
        const h3 = document.createElement("h3");
        h3.className = "md-sub-heading";
        h3.textContent = blk.text;
        frag.appendChild(h3);
      } else if (blk.type === "gatha") {
        const bq = document.createElement("blockquote");
        bq.className = "md-gatha";
        for (const ln of (blk.lines || [])) {
          const dv = document.createElement("div");
          if (ln) appendRichText(dv, ln);
          bq.appendChild(dv);
        }
        frag.appendChild(bq);
      } else {
        const p = document.createElement("p");
        appendRichText(p, blk.text || "");
        frag.appendChild(p);
      }
    }
    container.appendChild(frag);
  }

  function getFilteredWorks() {
    if (!state.catalog) return [];
    const q = window.T2S.norm(state.query);
    const out = [];
    for (const w of state.catalog.works) {
      if (state.canonFilter !== "ALL" && w[0] !== state.canonFilter) continue;
      if (q && !(w[1].toLowerCase().includes(q) || window.T2S.norm(w[2]).includes(window.T2S.core(state.query)) || window.T2S.norm(w[2]).includes(q) || w[0].toLowerCase() === q)) continue;
      out.push(w);
    }
    return out;
  }

  function renderList() {
    workList.innerHTML = "";
    if (state.tab === "toc") {
      if (!state.currentToc || !state.currentToc.chapters.length) {
        listMeta.textContent = "暫無章節目錄";
        workList.innerHTML = `<div class="empty-tip">目前無譯文章節目錄。</div>`;
        return;
      }
      const [lang, ed] = (state.selectedTr || "").split("/");
      const { canon, work_id } = state.currentWork;
      listMeta.textContent = `章節目錄 · 共 ${state.currentToc.total_chapters} 章`;
      const frag = document.createDocumentFragment();
      for (const ch of state.currentToc.chapters) {
        const a = document.createElement("a");
        a.className = `work-item toc-lv-${Math.min(ch.level || 0, 2)}`;
        if (ch.index === state.currentChapterIdx) a.classList.add("active");
        a.href = `#/${canon}/${work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${ch.index}`;
        a.innerHTML = `<div class="work-item-top"><span class="work-title" style="margin:0">${escapeHtml(ch.title)}</span><span class="work-juan">${(ch.chars || 0).toLocaleString()}</span></div>`;
        a.addEventListener("click", () => {
          if (isMobile()) appEl.classList.remove("mobile-sidebar-open");
        });
        frag.appendChild(a);
      }
      workList.appendChild(frag);
      return;
    }

    if (state.tab === "bookmarks") {
      const frag = document.createDocumentFragment();
      if (state.lastRead) {
        const lr = state.lastRead;
        const a = document.createElement("a");
        a.className = "work-item";
        a.href = lr.href || `#/${lr.canon}/${lr.work_id}/${lr.juan}`;
        a.innerHTML = `<div class="work-item-top"><span class="work-id">上次 · ${escapeHtml(lr.label || lr.work_id)}</span><span class="work-juan">${escapeHtml(lr.sub || "")}</span></div><div class="work-title">${escapeHtml(lr.title)}</div>`;
        frag.appendChild(a);
      }
      if (!state.bookmarks.length && !state.lastRead) {
        listMeta.textContent = "暫無書籤";
        workList.innerHTML = `<div class="empty-tip">閱讀時點擊右上角「☆」可收藏經典或譯文章節。</div>`;
        return;
      }
      listMeta.textContent = `書籤 ${state.bookmarks.length} 條`;
      for (const b of state.bookmarks) {
        const a = document.createElement("a");
        a.className = "work-item";
        a.href = b.href || `#/${b.canon}/${b.work_id}/${b.juan}`;
        a.innerHTML = `<div class="work-item-top"><span class="work-id">${escapeHtml(b.label || b.work_id)}</span><span class="work-juan">${escapeHtml(b.sub || "")}</span></div><div class="work-title">${escapeHtml(b.title)}</div>`;
        frag.appendChild(a);
      }
      workList.appendChild(frag);
      return;
    }

    const filtered = getFilteredWorks();
    listMeta.textContent = `共 ${filtered.length} 部經典${state.query ? `（篩選：「${state.query}」）` : ""}`;
    if (!filtered.length) {
      workList.innerHTML = `<div class="empty-tip">沒有找到符合條件的經典。</div>`;
      return;
    }
    const frag = document.createDocumentFragment();
    const slice = filtered.slice(0, state.listLimit);
    for (const w of slice) {
      const a = document.createElement("a");
      a.className = "work-item";
      if (state.currentWork && state.currentWork.canon === w[0] && state.currentWork.work_id === w[1]) a.classList.add("active");
      a.href = `#/${w[0]}/${w[1]}/001`;
      a.innerHTML = `<div class="work-item-top"><span class="work-id">${w[1]}</span><span class="work-juan">${w[3]} 卷</span></div><div class="work-title">${escapeHtml(w[2])}</div>`;
      a.addEventListener("click", () => { if (isMobile()) appEl.classList.remove("mobile-sidebar-open"); });
      frag.appendChild(a);
    }
    if (filtered.length > state.listLimit) {
      const more = document.createElement("button");
      more.className = "more-btn";
      more.textContent = `顯示更多（已展示 ${slice.length} / ${filtered.length}）`;
      more.addEventListener("click", () => { state.listLimit += 160; renderList(); });
      frag.appendChild(more);
    }
    workList.appendChild(frag);
  }

  function renderHome() {
    if (!state.catalog) return;
    $("heroStats").textContent = `收錄 ${state.catalog.canons.length} 個藏經分類、${state.catalog.total_works.toLocaleString()} 部佛典、${state.catalog.total_juans.toLocaleString()} 卷純文字原文（版本 ${state.catalog.version}，不含校注），並支援整經 Markdown 譯文自動解析目錄與偈頌。`;

    if (state.lastRead) {
      $("resumeWrap").hidden = false;
      const lr = state.lastRead;
      $("resumeBtn").textContent = `繼續閱讀：${lr.label || lr.work_id} ${lr.title}${lr.sub ? `（${lr.sub}）` : ""}`;
      $("resumeBtn").onclick = () => { location.hash = lr.href || `#/${lr.canon}/${lr.work_id}/${lr.juan}`; };
    } else {
      $("resumeWrap").hidden = true;
    }

    const qg = $("quickGrid");
    qg.innerHTML = "";
    const worksById = new Map(state.catalog.works.map((w) => [`${w[0]}/${w[1]}`, w]));
    for (const [c, id, fallbackTitle] of QUICK_WORKS) {
      const w = worksById.get(`${c}/${id}`);
      const a = document.createElement("a");
      a.className = "quick-card";
      a.href = `#/${c}/${id}/001`;
      a.innerHTML = `<div class="qid">${id}</div><div class="qtitle">${escapeHtml(w ? w[2] : fallbackTitle)}</div><div class="qmeta">${w ? `${w[3]} 卷 · ${formatBytes(w[4])}` : ""}</div>`;
      qg.appendChild(a);
    }

    const cg = $("canonGrid");
    cg.innerHTML = "";
    for (const c of state.catalog.canons) {
      const btn = document.createElement("button");
      btn.className = "canon-card";
      btn.innerHTML = `<span><span class="cid">${c.id}</span><span class="cname">${escapeHtml(c.name)}</span></span><span class="ccnt">${c.works} 部</span>`;
      btn.addEventListener("click", () => {
        canonSelect.value = c.id;
        state.canonFilter = c.id;
        state.query = "";
        searchInput.value = "";
        state.listLimit = 120;
        setActiveTab("catalog");
        if (isMobile()) appEl.classList.add("mobile-sidebar-open");
        else appEl.classList.remove("sidebar-collapsed");
      });
      cg.appendChild(btn);
    }
  }

  async function refreshTranslationStatus() {
    try {
      const data = await fetch("/api/translations").then((r) => r.json());
      const eds = data.editions || [];
      const pubBlock = $("publishedTrBlock");
      const pubGrid = $("publishedTrGrid");

      if (!eds.length) {
        pubBlock.hidden = true;
        $("trStatusText").textContent = "目前尚未上線整經譯文。";
      } else {
        const cards = [];
        for (const ed of eds) {
          for (const it of (ed.items || [])) {
            if (it.kind !== "merged") continue;
            cards.push({ ed, it });
          }
        }
        pubBlock.hidden = cards.length === 0;
        pubGrid.innerHTML = "";
        for (const { ed, it } of cards) {
          const a = document.createElement("a");
          a.className = "quick-card tr-card";
          a.href = `#/${it.canon}/${it.work_id}/tr/${encodeURIComponent(ed.lang)}/${encodeURIComponent(ed.edition)}/0`;
          a.innerHTML = `<div class="qid">譯文 · ${escapeHtml(it.work_id)}</div><div class="qtitle">${escapeHtml(it.title || it.work_id)}</div><div class="qmeta">共 ${it.chapter_count || 1} 章 · ${escapeHtml(ed.label)} · ${formatBytes(it.bytes)}</div>`;
          pubGrid.appendChild(a);
        }
        $("trStatusText").innerHTML = `已上線 <b>${eds.length}</b> 個譯本、<b>${data.total_files}</b> 份譯文檔案：${eds.map((e) => `<code>${escapeHtml(e.label)}</code>`).join("、")}。`;
      }
    } catch {
      $("trStatusText").textContent = "無法取得譯文目錄狀態。";
    }
  }

  // Navigation
  function navigateDelta(delta) {
    if (!state.currentWork) return;
    if (state.viewMode === "translation" && state.currentToc) {
      const next = state.currentChapterIdx + delta;
      if (next >= 0 && next < state.currentToc.total_chapters) {
        const [lang, ed] = state.selectedTr.split("/");
        location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${next}`;
      }
      return;
    }
    const juans = state.currentWork.juans.map((j) => j.id);
    if (state.currentJuan === "merged") return;
    const idx = juans.indexOf(state.currentJuan);
    const next = idx + delta;
    if (next >= 0 && next < juans.length) {
      location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/${juans[next]}`;
    }
  }
  $("prevBtn").addEventListener("click", () => {
    const juans = state.currentWork.juans.map((j) => j.id);
    const idx = juans.indexOf(state.currentJuan);
    if (idx > 0) location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/${juans[idx - 1]}`;
  });
  $("nextBtn").addEventListener("click", () => {
    const juans = state.currentWork.juans.map((j) => j.id);
    const idx = juans.indexOf(state.currentJuan);
    if (idx >= 0 && idx < juans.length - 1) location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/${juans[idx + 1]}`;
  });
  $("trPrevBtn").addEventListener("click", () => {
    if (!state.currentToc || state.currentChapterIdx <= 0) return;
    const [lang, ed] = state.selectedTr.split("/");
    location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${state.currentChapterIdx - 1}`;
  });
  $("trNextBtn").addEventListener("click", () => {
    if (!state.currentToc || state.currentChapterIdx >= state.currentToc.total_chapters - 1) return;
    const [lang, ed] = state.selectedTr.split("/");
    location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${state.currentChapterIdx + 1}`;
  });
  $("prevBtnBottom").addEventListener("click", () => navigateDelta(-1));
  $("nextBtnBottom").addEventListener("click", () => navigateDelta(1));

  juanSelect.addEventListener("change", () => {
    if (!state.currentWork) return;
    location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/${juanSelect.value}`;
  });
  chapterSelect.addEventListener("change", () => {
    if (!state.currentWork || !state.selectedTr) return;
    const idx = parseInt(chapterSelect.value, 10) || 0;
    const [lang, ed] = state.selectedTr.split("/");
    location.hash = `#/${state.currentWork.canon}/${state.currentWork.work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${idx}`;
  });

  function updateNavControls() {
    if (!state.currentWork) return;
    const juans = state.currentWork.juans.map((j) => j.id);
    const jIdx = juans.indexOf(state.currentJuan);
    const isMerged = state.currentJuan === "merged";
    $("prevBtn").disabled = isMerged || jIdx <= 0;
    $("nextBtn").disabled = isMerged || jIdx < 0 || jIdx >= juans.length - 1;

    const totalCh = state.currentToc ? state.currentToc.total_chapters : 0;
    $("trPrevBtn").disabled = state.currentChapterIdx <= 0;
    $("trNextBtn").disabled = totalCh === 0 || state.currentChapterIdx >= totalCh - 1;

    if (state.viewMode === "translation") {
      $("prevBtnBottom").disabled = $("trPrevBtn").disabled;
      $("nextBtnBottom").disabled = $("trNextBtn").disabled;
      const curCh = state.currentToc?.chapters[state.currentChapterIdx];
      $("runningHeaderText").textContent = `《${state.currentWork.title}》 · ${state.selectedTr || "譯文"}`;
      $("docKicker").textContent = `${state.currentWork.work_id} ${state.currentWork.title} · 第 ${state.currentChapterIdx + 1} / ${totalCh} 章`;
      $("docTitle").textContent = curCh ? curCh.title : state.currentWork.title;
      $("footPos").textContent = `─  ${state.currentChapterIdx + 1}  ─`;
      $("footPosMeta").textContent = `第 ${state.currentChapterIdx + 1} / ${totalCh} 章`;
    } else {
      $("prevBtnBottom").disabled = $("prevBtn").disabled;
      $("nextBtnBottom").disabled = $("nextBtn").disabled;
      const parts = [state.currentWork.canon, state.currentWork.canon_name];
      if (state.currentWork.source && state.currentWork.source !== state.currentWork.canon_name) parts.push(state.currentWork.source);
      if (state.currentWork.publish_date) parts.push(state.currentWork.publish_date);
      $("runningHeaderText").textContent = `《${state.currentWork.title}》 · CBETA 原文`;
      $("docKicker").textContent = parts.join(" · ");
      $("docTitle").textContent = `${state.currentWork.work_id} ${state.currentWork.title}`;
      const numLabel = isMerged ? "整經" : String(jIdx + 1);
      $("footPos").textContent = `─  ${numLabel}  ─`;
      $("footPosMeta").textContent = isMerged
        ? `${state.currentWork.work_id} · 整經（共 ${state.currentWork.juan_count} 卷）`
        : `第 ${jIdx + 1} / ${state.currentWork.juan_count} 卷`;
    }
  }

  function populateWorkChrome(work) {
    const parts = [work.canon, work.canon_name];
    if (work.source && work.source !== work.canon_name) parts.push(work.source);
    if (work.publish_date) parts.push(work.publish_date);
    $("docKicker").textContent = parts.join(" · ");
    $("docTitle").textContent = `${work.work_id} ${work.title}`;

    juanSelect.innerHTML = "";
    for (const j of work.juans) {
      const opt = document.createElement("option");
      opt.value = j.id;
      opt.textContent = `第 ${parseInt(j.id, 10)} 卷 (${formatBytes(j.bytes)})`;
      juanSelect.appendChild(opt);
    }
    if (work.juan_count > 1 && work.allow_inline_merged) {
      const opt = document.createElement("option");
      opt.value = "merged";
      opt.textContent = `整經合併閱讀 (${formatBytes(work.merged_bytes)})`;
      juanSelect.appendChild(opt);
    }

    translationSelect.innerHTML = "";
    for (const t of (work.translations || [])) {
      const opt = document.createElement("option");
      opt.value = `${t.lang}/${t.edition}`;
      opt.textContent = t.chapter_count ? `${t.label}（${t.chapter_count} 章）` : t.label;
      translationSelect.appendChild(opt);
    }
  }

  function populateTocUI(tocData) {
    chapterSelect.innerHTML = "";
    const grid = $("inlineTocGrid");
    grid.innerHTML = "";
    const [lang, ed] = (state.selectedTr || "").split("/");
    const { canon, work_id } = state.currentWork;
    for (const ch of (tocData.chapters || [])) {
      const opt = document.createElement("option");
      opt.value = String(ch.index);
      const indent = "　".repeat(Math.min(ch.level || 0, 2));
      opt.textContent = `${indent}${ch.title}`;
      chapterSelect.appendChild(opt);

      const a = document.createElement("a");
      a.className = `toc-leader-row lv-${Math.min(ch.level || 0, 2)}`;
      if (ch.index === state.currentChapterIdx) a.classList.add("active");
      a.href = `#/${canon}/${work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${ch.index}`;
      a.innerHTML = `<span class="toc-leader-title">${escapeHtml(ch.title)}</span><span class="toc-leader-dots"></span><span class="toc-leader-num">${ch.index + 1}</span>`;
      a.addEventListener("click", () => {
        inlineTocDetails.open = false;
      });
      grid.appendChild(a);
    }
    $("inlineTocSummary").textContent = `章節目錄（共 ${tocData.total_chapters} 章 · 總計 ${(tocData.total_chars || 0).toLocaleString()} 字）`;
    chapterSelect.value = String(state.currentChapterIdx);
  }

  async function loadSourceText(canon, workId, juan) {
    state.currentJuan = juan;
    juanSelect.value = juan;
    sutraBody.innerHTML = `<div class="loading-state">載入經文中…</div>`;
    $("metaBody").textContent = "";
    $("metaDetails").hidden = true;
    const tres = await fetch(`/api/text/${canon}/${workId}/${juan}`);
    if (!tres.ok) {
      const err = await tres.json().catch(() => ({ error: "載入失敗" }));
      sutraBody.innerHTML = `<div class="error-state">${escapeHtml(err.error || "載入失敗")}</div>`;
      return;
    }
    const tdata = await tres.json();
    if (tdata.header && tdata.header.length) {
      $("metaBody").textContent = tdata.header.join("\n");
      $("metaDetails").hidden = false;
    }
    renderSourceParagraphs(sutraBody, tdata.body);
  }

  async function ensureAndRenderTranslation() {
    if (!state.currentWork || !state.selectedTr) return;
    const [lang, ed] = state.selectedTr.split("/");
    const { canon, work_id } = state.currentWork;
    trBody.innerHTML = `<div class="loading-state">載入譯文中…</div>`;

    if (!state.currentToc || state.currentToc.work_id !== work_id || `${state.currentToc.lang}/${state.currentToc.edition}` !== state.selectedTr) {
      let tocRes;
      try {
        tocRes = await fetchTranslationApi(`/api/translation-toc/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${canon}/${work_id}`);
      } catch {
        trBody.innerHTML = `<div class="error-state">閱讀憑證取得失敗，請重新整理頁面</div>`;
        return;
      }
      if (!tocRes.ok) {
        const err = await tocRes.json().catch(() => ({ error: "暫無整經譯文" }));
        trBody.innerHTML = `<div class="error-state">${escapeHtml(err.error || "暫無整經譯文")}</div>`;
        state.currentToc = null;
        applyViewMode();
        return;
      }
      state.currentToc = await tocRes.json();
      if (state.currentChapterIdx >= state.currentToc.total_chapters) state.currentChapterIdx = 0;
      populateTocUI(state.currentToc);
      applyViewMode();
    }
    await loadTranslationChapter(state.currentChapterIdx);
  }

  async function loadTranslationChapter(idx) {
    if (!state.currentWork || !state.selectedTr || !state.currentToc) return;
    const [lang, ed] = state.selectedTr.split("/");
    const { canon, work_id } = state.currentWork;
    state.currentChapterIdx = Math.max(0, Math.min(idx, state.currentToc.total_chapters - 1));
    chapterSelect.value = String(state.currentChapterIdx);
    trBody.innerHTML = `<div class="loading-state">載入章節中…</div>`;

    let res;
    try {
      res = await fetchTranslationApi(`/api/translation-chapter/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${canon}/${work_id}/${state.currentChapterIdx}`);
    } catch {
      trBody.innerHTML = `<div class="error-state">閱讀憑證取得失敗，請重新整理頁面</div>`;
      return;
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: "章節載入失敗" }));
      trBody.innerHTML = `<div class="error-state">${escapeHtml(err.error || "章節載入失敗")}</div>`;
      return;
    }
    const ch = await res.json();
    renderTranslationChapter(trBody, ch);
    populateTocUI(state.currentToc);
    updateNavControls();
    updateBookmarkBtn();
    if (state.tab === "toc") renderList();
    if (state.viewMode === "translation") {
      readerEl.scrollTop = 0;
      const obj = currentBookmarkObj();
      if (obj) { state.lastRead = { ...obj, scrollTop: 0, ts: Date.now() }; saveJSON(LS_LAST, state.lastRead); }
    }
  }

  async function loadRoute() {
    const hash = location.hash || "#/";
    // Route 1: Whole-sutra translation chapter route #/T/T0279/tr/zh-CN/baihua-v1/0
    const mTr = hash.match(/^#\/([A-Z]{1,4})\/([A-Za-z0-9]{2,20})\/tr\/([^/]+)\/([^/]+)(?:\/(\d{1,5}))?$/);
    // Route 2: Original source juan route #/T/T0279/001
    const mSrc = hash.match(/^#\/([A-Z]{1,4})\/([A-Za-z0-9]{2,20})(?:\/(merged|\d{3,4}))?$/);

    if (!mTr && !mSrc) {
      state.currentWork = null;
      state.currentToc = null;
      homeView.hidden = false;
      docView.hidden = true;
      bookmarkBtn.hidden = true;
      downloadBtn.hidden = true;
      viewModeWrap.hidden = true;
      translationSelect.hidden = true;
      tabToc.hidden = true;
      if (state.tab === "toc") setActiveTab("catalog");
      $("breadcrumb").textContent = "CBETA 佛典閱覽室";
      document.title = "藏經閣 · CBETA 佛典閱覽室";
      renderHome();
      refreshTranslationStatus();
      renderList();
      readerEl.scrollTop = 0;
      return;
    }

    const reqId = ++state.activeReqId;
    const canon = mTr ? mTr[1] : mSrc[1];
    const workId = mTr ? mTr[2] : mSrc[2];
    const targetTr = mTr ? `${decodeURIComponent(mTr[3])}/${decodeURIComponent(mTr[4])}` : null;
    const targetCh = mTr ? parseInt(mTr[5] || "0", 10) : 0;
    const targetJuan = mSrc ? (mSrc[3] || "001") : (state.currentJuan || "001");

    homeView.hidden = true;
    docView.hidden = false;
    $("metaBody").textContent = "";
    $("metaDetails").hidden = true;

    try {
      let work = state.currentWork;
      const changedWork = !work || work.canon !== canon || work.work_id !== workId;
      if (changedWork) {
        const wres = await fetch(`/api/work/${canon}/${workId}`);
        if (reqId !== state.activeReqId) return;
        if (!wres.ok) throw new Error("找不到該部經典");
        work = await wres.json();
        state.currentWork = work;
        state.currentToc = null;
        populateWorkChrome(work);
      }

      const validJuans = work.juans.map((j) => j.id);
      state.currentJuan = (targetJuan === "merged" || validJuans.includes(targetJuan)) ? targetJuan : (validJuans[0] || "001");
      juanSelect.value = state.currentJuan;

      const trs = work.translations || [];
      $("breadcrumb").textContent = `${work.work_id} ${work.title}`;
      document.title = `${work.work_id} ${work.title} · 藏經閣`;

      if (mTr) {
        viewModeWrap.hidden = trs.length === 0;
        translationSelect.hidden = trs.length === 0;
        state.selectedTr = targetTr;
        if (trs.some((t) => `${t.lang}/${t.edition}` === targetTr)) translationSelect.value = targetTr;
        state.viewMode = "translation";
        state.currentChapterIdx = targetCh;
        applyViewMode();
        await ensureAndRenderTranslation();
        if (state.currentToc && state.currentToc.chapters.length > 0 && changedWork) {
          setActiveTab("toc");
        }
      } else {
        if (trs.length) {
          viewModeWrap.hidden = false;
          translationSelect.hidden = false;
          if (!state.selectedTr || !trs.some((t) => `${t.lang}/${t.edition}` === state.selectedTr)) {
            state.selectedTr = `${trs[0].lang}/${trs[0].edition}`;
          }
          translationSelect.value = state.selectedTr;
        } else {
          viewModeWrap.hidden = true;
          translationSelect.hidden = true;
          state.selectedTr = null;
        }
        state.viewMode = "source";
        applyViewMode();
        await loadSourceText(canon, workId, state.currentJuan);
        const lr = state.lastRead;
        if (lr && lr.href === hash && lr.scrollTop > 0) readerEl.scrollTop = lr.scrollTop;
        else readerEl.scrollTop = 0;
        const obj = currentBookmarkObj();
        if (obj) { state.lastRead = { ...obj, scrollTop: Math.round(readerEl.scrollTop), ts: Date.now() }; saveJSON(LS_LAST, state.lastRead); }
        renderList();
      }

      updateNavControls();
      updateBookmarkBtn();
      updateDownloadBtn();
    } catch (e) {
      if (reqId !== state.activeReqId) return;
      sutraBody.innerHTML = `<div class="error-state">${escapeHtml(e.message || "載入出錯")}</div>`;
      trBody.innerHTML = `<div class="error-state">${escapeHtml(e.message || "載入出錯")}</div>`;
    }
  }

  async function init() {
    await window.T2S.ready;
    const res = await fetch("/api/catalog");
    state.catalog = await res.json();
    $("versionLabel").textContent = `CBETA ${state.catalog.version} · ${state.catalog.total_works.toLocaleString()} 部`;

    canonSelect.innerHTML = `<option value="ALL">全部藏經（${state.catalog.total_works.toLocaleString()} 部）</option>`;
    for (const c of state.catalog.canons) {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = `${c.id} · ${c.name}（${c.works}）`;
      canonSelect.appendChild(opt);
    }

    window.addEventListener("hashchange", loadRoute);
    await loadRoute();
  }

  init().catch((err) => {
    listMeta.textContent = "目錄載入失敗";
    console.error(err);
  });
})();

