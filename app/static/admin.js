(() => {
  const $ = (id) => document.getElementById(id);

  const state = {
    csrf: null,
    user: null,
    catalog: null,
    worksByKey: new Map(),
    selectedWork: null,
    pendingFile: null,      // single .md/.txt File for direct raw upload (supports gb18030!)
    batchFiles: [],         // multiple .md/.txt or single .zip
    toastTimer: null,
    previewTimer: null,
    trData: null,
    manageEdition: "zh-CN/baihua-v1",
    manageFilter: "all",     // "all" | "uploaded" | "missing"
    manageView: "grid",      // "grid" | "list"
    manageQuery: "",
    manageListLimit: 200,
    uploadedSet: new Set(),
  };

  function toast(msg, type = "ok") {
    const el = $("toast");
    el.textContent = msg;
    el.className = `toast ${type}`;
    el.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { el.hidden = true; }, 4200);
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function formatBytes(b) {
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
    return `${(b / 1024 / 1024).toFixed(2)} MB`;
  }

  function formatTime(ts) {
    try { return new Date(typeof ts === "number" ? ts * 1000 : ts).toLocaleString("zh-CN"); } catch { return String(ts); }
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET" && state.csrf) {
      headers["X-CSRF-Token"] = state.csrf;
    }
    const res = await fetch(url, { credentials: "same-origin", ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  // Auth
  async function checkAuth() {
    const data = await api("/api/admin/me");
    if (data.authenticated) {
      state.user = data.user;
      state.csrf = data.csrf;
      $("loginView").hidden = true;
      $("adminView").hidden = false;
      await initDashboard();
    } else {
      $("loginView").hidden = false;
      $("adminView").hidden = true;
    }
  }

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("loginErr").hidden = true;
    $("loginBtn").disabled = true;
    try {
      const data = await api("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("loginUser").value.trim(),
          password: $("loginPass").value,
        }),
      });
      state.user = data.user;
      state.csrf = data.csrf;
      $("loginPass").value = "";
      $("loginView").hidden = true;
      $("adminView").hidden = false;
      await initDashboard();
    } catch (err) {
      $("loginErr").textContent = err.message;
      $("loginErr").hidden = false;
    } finally {
      $("loginBtn").disabled = false;
    }
  });

  $("logoutBtn").addEventListener("click", async () => {
    try { await api("/api/admin/logout", { method: "POST" }); } catch {}
    state.csrf = null;
    state.user = null;
    $("adminView").hidden = true;
    $("loginView").hidden = false;
  });

  // Tabs
  document.querySelectorAll(".nav-tabs .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-tabs .tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const target = btn.dataset.panel;
      document.querySelectorAll(".panel").forEach((p) => { p.hidden = p.id !== `panel-${target}`; });
      if (target === "manage") loadManage();
      if (target === "settings") loadAudit();
    });
  });

  async function initDashboard() {
    await window.T2S.ready;
    if (!state.catalog) {
      state.catalog = await api("/api/catalog");
      state.worksByKey = new Map(state.catalog.works.map((w) => [`${w[0]}/${w[1]}`, w]));
      $("workSearch").value = "T0279";
      populateWorkOptions("T0279");
      if (state.worksByKey.has("T/T0279")) {
        $("workSelect").value = "T/T0279";
        await onWorkSelected("T", "T0279");
      }
    }
    await refreshStatPill();
  }

  async function refreshStatPill() {
    try {
      const data = await api("/api/admin/translations");
      state.trData = data;
      const tWorks = state.catalog ? state.catalog.works.filter((w) => w[0] === "T") : [];
      const upSet = new Set();
      for (const ed of (data.editions || [])) {
        for (const it of (ed.items || [])) {
          if (it.canon === "T" && it.kind === "merged") upSet.add(it.work_id);
        }
      }
      state.uploadedSet = upSet;
      $("statPill").textContent = `T 藏 ${tWorks.length.toLocaleString()} 部 · 已上傳 ${upSet.size} 部`;
    } catch {
      $("statPill").textContent = "已登入";
    }
  }

  function populateWorkOptions(q) {
    const sel = $("workSelect");
    const lower = window.T2S.norm(q.trim());
    // Support typing T10n0279 -> normalize match
    const cnMatch = lower.match(/^([a-z]+)\d+n([0-9a-z]+)$/);
    const normId = cnMatch ? `${cnMatch[1]}${cnMatch[2].padStart(4, "0")}` : null;

    const matches = [];
    for (const w of state.catalog.works) {
      const idL = w[1].toLowerCase();
      if (!lower || idL.includes(lower) || (normId && idL === normId) || window.T2S.norm(w[2]).includes(window.T2S.core(q.trim())) || window.T2S.norm(w[2]).includes(lower)) {
        matches.push(w);
        if (matches.length >= 100) break;
      }
    }
    sel.innerHTML = "";
    for (const w of matches) {
      const opt = document.createElement("option");
      opt.value = `${w[0]}/${w[1]}`;
      const mark = (w[0] === "T" && state.uploadedSet.has(w[1])) ? "✓ " : "";
      opt.textContent = `${mark}${w[1]} · ${w[2]}（${w[3]} 卷）`;
      sel.appendChild(opt);
    }
    if (!matches.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "無符合經典";
      sel.appendChild(opt);
    }
  }

  let searchTimer = null;
  $("workSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      populateWorkOptions($("workSearch").value);
      const val = $("workSelect").value;
      if (val && val.includes("/")) {
        const [c, wid] = val.split("/");
        await onWorkSelected(c, wid);
      }
    }, 120);
  });

  $("workSelect").addEventListener("change", async () => {
    const val = $("workSelect").value;
    if (!val || !val.includes("/")) return;
    const [c, wid] = val.split("/");
    await onWorkSelected(c, wid);
  });

  $("langInput").addEventListener("input", () => { updateTargetPreview(); });
  $("editionInput").addEventListener("input", () => { updateTargetPreview(); });

  function updateTargetPreview() {
    if (!state.selectedWork) {
      $("targetPreview").textContent = "儲存路徑：請先選擇經典";
      return;
    }
    const lang = $("langInput").value.trim() || "zh-CN";
    const ed = $("editionInput").value.trim() || "baihua-v1";
    const { canon, work_id, title } = state.selectedWork;
    $("targetPreview").textContent = `儲存路徑：/srv/cbeta-library/translations/${lang}/${ed}/merged/${canon}/${work_id}_${title}.md`;
  }

  function updateTrCount() {
    $("trCount").textContent = `${$("trText").value.length.toLocaleString()} 字`;
  }

  function renderTocPreview(data) {
    const list = $("tocPreviewList");
    const stat = $("tocStatPill");
    const meta = $("tocMeta");
    const toc = data.toc || data.chapters || [];
    stat.textContent = `共 ${data.chapter_count ?? data.total_chapters ?? toc.length} 章`;
    meta.textContent = `${data.has_headings ? `已識別 #–### 章節標題（最小層級 ${"#".repeat(data.min_hash_level || 3)} 已歸一為頂級）` : "未偵測到 #–### 標題，已自動歸為單篇"}｜偈頌塊：${data.gatha_blocks || 0}｜已過濾雜句/分隔線：${data.noise_filtered || 0}｜總字數：${(data.total_chars || 0).toLocaleString()}`;

    if (!toc.length) {
      list.innerHTML = `<div class="muted empty-center">未解析到章節內容</div>`;
      return;
    }
    list.innerHTML = toc.map((ch) => `
      <div class="toc-item lv-${Math.min(ch.level || 0, 2)}">
        <span>${escapeHtml(ch.title)}</span>
        <span class="toc-chars">${(ch.chars || 0).toLocaleString()} 字</span>
      </div>
    `).join("");
  }

  async function requestTocPreview(filename = "") {
    const text = $("trText").value;
    if (!text.trim()) {
      $("tocStatPill").textContent = "待解析";
      $("tocPreviewList").innerHTML = `<div class="muted empty-center">選擇 .md 檔或貼上內容後，此處會即時顯示章節目錄。</div>`;
      return null;
    }
    try {
      const data = await api("/api/admin/preview-md", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          filename,
          title: state.selectedWork ? state.selectedWork.title : "",
        }),
      });
      renderTocPreview(data);
      return data;
    } catch (err) {
      $("tocStatPill").textContent = "解析失敗";
      toast(err.message, "err");
      return null;
    }
  }

  $("previewTocBtn").addEventListener("click", () => requestTocPreview());
  $("trText").addEventListener("input", () => {
    state.pendingFile = null;
    $("directUploadBtn").hidden = true;
    updateTrCount();
    clearTimeout(state.previewTimer);
    if ($("trText").value.length <= 800000) {
      state.previewTimer = setTimeout(() => requestTocPreview(), 600);
    }
  });

  async function onWorkSelected(canon, workId, loadExisting = true) {
    const w = state.worksByKey.get(`${canon}/${workId}`);
    if (!w) return;
    state.selectedWork = { canon: w[0], work_id: w[1], title: w[2], juans: w[3] };
    updateTargetPreview();
    $("existingTip").textContent = "";
    $("previewLink").hidden = true;

    if (!loadExisting) return;
    const lang = $("langInput").value.trim();
    const ed = $("editionInput").value.trim();
    try {
      const tdata = await api(`/api/translation/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${canon}/${workId}/merged`);
      $("trText").value = tdata.body;
      state.pendingFile = null;
      $("directUploadBtn").hidden = true;
      updateTrCount();
      $("existingTip").textContent = `已存在整經譯文（${tdata.filename} · ${formatBytes(tdata.bytes)}），儲存將自動備份舊版後覆蓋`;
      $("previewLink").href = `/#/${canon}/${workId}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/0`;
      $("previewLink").hidden = false;
      const tocData = await api(`/api/translation-toc/${encodeURIComponent(lang)}/${encodeURIComponent(ed)}/${canon}/${workId}`);
      renderTocPreview(tocData);
    } catch {
      $("existingTip").textContent = "目前尚未上傳此經譯文，可拖入 .md 檔案或直接貼上內容";
    }
  }

  // Single .md file selection / drag-drop
  const singleDropZone = $("singleDropZone");
  $("pickMdBtn").addEventListener("click", () => $("mdFileInput").click());
  $("mdFileInput").addEventListener("change", (e) => {
    const f = e.target.files[0];
    if (f) handlePickedMdFile(f);
    e.target.value = "";
  });
  singleDropZone.addEventListener("dragover", (e) => { e.preventDefault(); singleDropZone.classList.add("drag"); });
  singleDropZone.addEventListener("dragleave", () => singleDropZone.classList.remove("drag"));
  singleDropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    singleDropZone.classList.remove("drag");
    const f = e.dataTransfer.files[0];
    if (f) handlePickedMdFile(f);
  });

  async function handlePickedMdFile(file) {
    const low = file.name.toLowerCase();
    if (!(low.endsWith(".md") || low.endsWith(".txt"))) {
      return toast("請選擇 .md 或 .txt 檔案", "err");
    }
    if (file.size > 30 * 1024 * 1024) {
      return toast("單檔超過 30 MiB 上限", "err");
    }
    state.pendingFile = file;
    $("directUploadBtn").hidden = false;
    $("directUploadBtn").textContent = `直接上傳：${file.name} (${formatBytes(file.size)})`;

    // For reasonable sizes (<= 8 MB), load text for preview (gb18030 handled cleanly via upload-md too!)
    if (file.size <= 8 * 1024 * 1024) {
      try {
        const buf = await file.arrayBuffer();
        let text;
        try {
          text = new TextDecoder("utf-8", { fatal: true }).decode(buf);
        } catch {
          text = new TextDecoder("gb18030").decode(buf);
        }
        $("trText").value = text.replace(/^\uFEFF/, "");
        updateTrCount();
        const prev = await requestTocPreview(file.name);
        if (prev && prev.guessed_work) {
          const gw = prev.guessed_work;
          $("workSearch").value = gw.work_id;
          populateWorkOptions(gw.work_id);
          $("workSelect").value = `${gw.canon}/${gw.work_id}`;
          await onWorkSelected(gw.canon, gw.work_id, false);
          toast(`已自動識別經典：${gw.work_id} ${gw.title}（共 ${prev.total_chapters} 章），確認無誤後點儲存`);
        } else {
          toast(`已讀取 ${file.name}（共 ${prev ? prev.total_chapters : "?"} 章），請確認目標經號後儲存`);
        }
      } catch {
        toast("本地預覽讀取失敗，仍可點「直接上傳」由伺服器自動辨碼匯入", "err");
      }
    } else {
      toast(`檔案較大（${formatBytes(file.size)}），請點擊「直接上傳」交由伺服器解析匯入`);
    }
  }

  $("directUploadBtn").addEventListener("click", async () => {
    const file = state.pendingFile;
    if (!file) return;
    if (!state.selectedWork) return toast("請先選擇目標經典", "err");
    const lang = $("langInput").value.trim();
    const edition = $("editionInput").value.trim();
    const { canon, work_id } = state.selectedWork;
    $("directUploadBtn").disabled = true;
    try {
      const buf = await file.arrayBuffer();
      const qs = new URLSearchParams({ lang, edition, canon, work_id, filename: file.name });
      const res = await api(`/api/admin/upload-md?${qs.toString()}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: buf,
      });
      renderTocPreview(res);
      $("existingTip").textContent = `已儲存 ${res.filename}（${formatBytes(res.bytes)} · 編碼 ${res.encoding} · 共 ${res.chapter_count} 章）`;
      $("previewLink").href = `/#/${canon}/${work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(edition)}/0`;
      $("previewLink").hidden = false;
      $("directUploadBtn").hidden = true;
      state.pendingFile = null;
      toast(`上傳成功：${res.rel_path}（共 ${res.chapter_count} 章）`);
      await refreshStatPill();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      $("directUploadBtn").disabled = false;
    }
  });

  $("saveTrBtn").addEventListener("click", async () => {
    if (state.pendingFile && state.pendingFile.size > 8 * 1024 * 1024) {
      return $("directUploadBtn").click();
    }
    if (!state.selectedWork) return toast("請先選擇經典", "err");
    const lang = $("langInput").value.trim();
    const edition = $("editionInput").value.trim();
    const text = $("trText").value;
    if (!text.trim()) return toast("譯文內容不能為空", "err");

    $("saveTrBtn").disabled = true;
    try {
      const { canon, work_id } = state.selectedWork;
      const res = await api("/api/admin/translation", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, edition, canon, work_id, text }),
      });
      renderTocPreview(res);
      $("existingTip").textContent = `已儲存 ${res.filename}（${formatBytes(res.bytes)} · 共 ${res.chapter_count} 章）`;
      $("previewLink").href = `/#/${canon}/${work_id}/tr/${encodeURIComponent(lang)}/${encodeURIComponent(edition)}/0`;
      $("previewLink").hidden = false;
      $("directUploadBtn").hidden = true;
      state.pendingFile = null;
      toast(`儲存成功：${res.rel_path}（共 ${res.chapter_count} 章）`);
      await refreshStatPill();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      $("saveTrBtn").disabled = false;
    }
  });

  // Batch upload (multiple .md/.txt or single .zip)
  const batchDropZone = $("batchDropZone");
  $("batchFileInput").addEventListener("change", (e) => {
    setBatchFiles(Array.from(e.target.files || []));
  });
  batchDropZone.addEventListener("dragover", (e) => { e.preventDefault(); batchDropZone.classList.add("drag"); });
  batchDropZone.addEventListener("dragleave", () => batchDropZone.classList.remove("drag"));
  batchDropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    batchDropZone.classList.remove("drag");
    setBatchFiles(Array.from(e.dataTransfer.files || []));
  });

  function setBatchFiles(files) {
    const valid = files.filter((f) => /\.(md|txt|zip)$/i.test(f.name));
    if (!valid.length) return toast("請選擇 .md、.txt 或 .zip 檔案", "err");
    state.batchFiles = valid;
    const tot = valid.reduce((s, f) => s + f.size, 0);
    $("batchLabel").textContent = `已選 ${valid.length} 個檔案（合計 ${formatBytes(tot)}）：${valid.slice(0, 4).map((f) => f.name).join("、")}${valid.length > 4 ? "…" : ""}`;
    $("uploadBatchBtn").disabled = false;
  }

  $("uploadBatchBtn").addEventListener("click", async () => {
    if (!state.batchFiles.length) return;
    const lang = $("batchLang").value.trim();
    const edition = $("batchEdition").value.trim();
    $("uploadBatchBtn").disabled = true;
    $("batchResult").hidden = false;
    $("batchResult").textContent = "匯入處理中…";
    const okList = [];
    const errList = [];

    try {
      for (const f of state.batchFiles) {
        const buf = await f.arrayBuffer();
        if (/\.zip$/i.test(f.name)) {
          try {
            const res = await api(`/api/admin/upload-zip?lang=${encodeURIComponent(lang)}&edition=${encodeURIComponent(edition)}`, {
              method: "POST",
              headers: { "Content-Type": "application/zip" },
              body: buf,
            });
            for (const it of res.imported) okList.push(`${it.file} → ${it.target}（${it.chapters} 章 · ${formatBytes(it.bytes)}）`);
            for (const sk of res.skipped) errList.push(`${sk.file}：${sk.reason}`);
          } catch (e) {
            errList.push(`${f.name}：${e.message}`);
          }
        } else {
          try {
            const qs = new URLSearchParams({ lang, edition, filename: f.name });
            const res = await api(`/api/admin/upload-md?${qs.toString()}`, {
              method: "POST",
              headers: { "Content-Type": "application/octet-stream" },
              body: buf,
            });
            okList.push(`${f.name} → ${res.rel_path}（${res.chapter_count} 章 · ${res.encoding} · ${formatBytes(res.bytes)}）`);
          } catch (e) {
            errList.push(`${f.name}：${e.message}`);
          }
        }
      }
      let html = `<div><strong>匯入成功：${okList.length} 部</strong>｜略過/失敗：${errList.length} 項</div>`;
      if (okList.length) html += `<div style="margin-top:6px"><strong>成功明細：</strong><br>${okList.map((s) => `✓ ${escapeHtml(s)}`).join("<br>")}</div>`;
      if (errList.length) html += `<div style="margin-top:6px"><strong>略過/失敗明細：</strong><br>${errList.map((s) => `– ${escapeHtml(s)}`).join("<br>")}</div>`;
      $("batchResult").innerHTML = html;
      toast(`批量匯入完成：成功 ${okList.length} 部，失敗/略過 ${errList.length} 項`);
      await refreshStatPill();
    } finally {
      $("uploadBatchBtn").disabled = false;
    }
  });

  // Manage (T canon 2,457 works color-block & table view)
  function getManageEditionObj(data) {
    const eds = data.editions || [];
    const sel = $("manageEditionSelect");
    const prev = sel.value || state.manageEdition;
    sel.innerHTML = "";
    const list = eds.length ? eds : [{ lang: "zh-CN", edition: "baihua-v1", label: "zh-CN / baihua-v1", items: [] }];
    for (const ed of list) {
      const opt = document.createElement("option");
      opt.value = `${ed.lang}/${ed.edition}`;
      opt.textContent = `${ed.label}`;
      sel.appendChild(opt);
    }
    const chosen = list.find((e) => `${e.lang}/${e.edition}` === prev) || list[0];
    state.manageEdition = `${chosen.lang}/${chosen.edition}`;
    sel.value = state.manageEdition;
    return chosen;
  }

  function renderManage() {
    if (!state.catalog || !state.trData) return;
    const ed = getManageEditionObj(state.trData);
    const upMap = new Map();
    for (const it of (ed.items || [])) {
      if (it.canon === "T" && it.kind === "merged") upMap.set(it.work_id, it);
    }

    const tWorks = state.catalog.works.filter((w) => w[0] === "T");
    const total = tWorks.length;
    const upCount = tWorks.filter((w) => upMap.has(w[1])).length;
    const missCount = total - upCount;
    const pct = total ? (upCount * 100 / total).toFixed(1) : "0.0";

    $("cntAll").textContent = String(total);
    $("cntUp").textContent = String(upCount);
    $("cntMiss").textContent = String(missCount);
    $("manageEditionNote").textContent = `目前譯本：${ed.label} · 僅顯示大正新脩大藏經（T）${total.toLocaleString()} 部，已上傳 ${upCount} 部，未上傳 ${missCount} 部`;

    $("progressSummary").innerHTML = `
      <div class="stat-row">
        <div class="stat-box"><span>T 藏總計</span><strong>${total.toLocaleString()}</strong></div>
        <div class="stat-box up"><span>已上傳</span><strong>${upCount.toLocaleString()} <small style="font-size:12px;font-weight:500">(${pct}%)</small></strong></div>
        <div class="stat-box miss"><span>未上傳</span><strong>${missCount.toLocaleString()}</strong></div>
      </div>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
    `;

    const qNorm = window.T2S ? window.T2S.norm(state.manageQuery) : state.manageQuery.toLowerCase();
    const qCore = window.T2S ? window.T2S.core(state.manageQuery) : qNorm;
    const filtered = tWorks.filter((w) => {
      const isUp = upMap.has(w[1]);
      if (state.manageFilter === "uploaded" && !isUp) return false;
      if (state.manageFilter === "missing" && isUp) return false;
      if (qNorm) {
        const idL = w[1].toLowerCase();
        const tN = window.T2S ? window.T2S.norm(w[2]) : w[2].toLowerCase();
        if (!(idL.includes(qNorm) || tN.includes(qNorm) || (qCore && tN.includes(qCore)))) return false;
      }
      return true;
    });

    if (!filtered.length) {
      $("manageBody").innerHTML = `<p class="muted" style="text-align:center;padding:24px 0">沒有符合條件的經典。</p>`;
      return;
    }

    const openInEditor = async (canon, workId) => {
      $("langInput").value = ed.lang;
      $("editionInput").value = ed.edition;
      $("workSearch").value = workId;
      populateWorkOptions(workId);
      $("workSelect").value = `${canon}/${workId}`;
      document.querySelector('.nav-tabs .tab-btn[data-panel="submit"]').click();
      await onWorkSelected(canon, workId, true);
    };

    if (state.manageView === "grid") {
      let html = `<div class="tile-grid">`;
      for (const w of filtered) {
        const it = upMap.get(w[1]);
        const cls = it ? "up" : "miss";
        const tip = it
          ? `${w[1]} ${w[2]}｜已上傳 · ${it.chapter_count ?? 1} 章 · ${formatBytes(it.bytes)}`
          : `${w[1]} ${w[2]}｜未上傳（${w[3]} 卷）`;
        html += `<button type="button" class="sutra-tile ${cls}" data-open="${escapeHtml(w[1])}" title="${escapeHtml(tip)}">
          <span class="tid">${escapeHtml(w[1])}</span>
          <span class="tname">${escapeHtml(w[2])}</span>
        </button>`;
      }
      html += `</div>`;
      $("manageBody").innerHTML = html;
      $("manageBody").querySelectorAll("[data-open]").forEach((btn) => {
        btn.addEventListener("click", () => openInEditor("T", btn.dataset.open));
      });
      return;
    }

    // List view (paginated cleanly to keep DOM fast)
    const slice = filtered.slice(0, state.manageListLimit);
    let html = `<div class="table-wrap"><table>
      <thead><tr><th>狀態</th><th>經號</th><th>經名</th><th>卷數 / 章數</th><th>大小</th><th>更新時間</th><th>操作</th></tr></thead><tbody>`;
    for (const w of slice) {
      const it = upMap.get(w[1]);
      if (it) {
        const readHref = `/#/T/${encodeURIComponent(w[1])}/tr/${encodeURIComponent(ed.lang)}/${encodeURIComponent(ed.edition)}/0`;
        const dlHref = `/api/admin/translation-download/${encodeURIComponent(ed.lang)}/${encodeURIComponent(ed.edition)}/T/${encodeURIComponent(w[1])}`;
        html += `<tr class="row-up">
          <td><span class="status-badge up">已上傳</span></td>
          <td><code>${escapeHtml(w[1])}</code></td>
          <td>${escapeHtml(w[2])}</td>
          <td>${it.chapter_count ?? 1} 章</td>
          <td>${formatBytes(it.bytes)}</td>
          <td>${escapeHtml(formatTime(it.mtime))}</td>
          <td class="actions">
            <button class="ghost-btn sm" data-open="${escapeHtml(w[1])}">編輯</button>
            <a class="ghost-btn sm" href="${readHref}" target="_blank">閱讀 ↗</a>
            <a class="ghost-btn sm" href="${dlHref}">下載</a>
            <button class="danger-btn" data-del='${escapeHtml(JSON.stringify({ lang: ed.lang, edition: ed.edition, ...it }))}'>刪除</button>
          </td>
        </tr>`;
      } else {
        html += `<tr>
          <td><span class="status-badge miss">未上傳</span></td>
          <td><code>${escapeHtml(w[1])}</code></td>
          <td>${escapeHtml(w[2])}</td>
          <td>${w[3]} 卷</td>
          <td class="muted">-</td>
          <td class="muted">-</td>
          <td class="actions">
            <button class="ghost-btn sm" data-open="${escapeHtml(w[1])}">去上傳</button>
          </td>
        </tr>`;
      }
    }
    html += `</tbody></table></div>`;
    if (filtered.length > slice.length) {
      html += `<div style="text-align:center;margin-top:12px"><button class="ghost-btn" id="manageMoreBtn">顯示更多（已展示 ${slice.length} / ${filtered.length}）</button></div>`;
    }
    $("manageBody").innerHTML = html;

    $("manageBody").querySelectorAll("[data-open]").forEach((btn) => {
      btn.addEventListener("click", () => openInEditor("T", btn.dataset.open));
    });
    const moreBtn = $("manageMoreBtn");
    if (moreBtn) {
      moreBtn.addEventListener("click", () => {
        state.manageListLimit += 200;
        renderManage();
      });
    }
    $("manageBody").querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const it = JSON.parse(btn.dataset.del);
        if (!confirm(`確定刪除 ${it.lang}/${it.edition} 中的 ${it.work_id}（${it.filename}）？刪除前會自動保留備份。`)) return;
        try {
          await api(`/api/admin/translation/${encodeURIComponent(it.lang)}/${encodeURIComponent(it.edition)}/${it.canon}/${it.work_id}/${it.juan}`, {
            method: "DELETE",
          });
          toast(`已刪除 ${it.filename}`);
          await loadManage();
          await refreshStatPill();
        } catch (err) {
          toast(err.message, "err");
        }
      });
    });
  }

  async function loadManage() {
    $("manageBody").textContent = "載入中…";
    try {
      await refreshStatPill();
      renderManage();
    } catch (err) {
      $("manageBody").textContent = `載入失敗：${err.message}`;
    }
  }

  $("refreshManageBtn").addEventListener("click", loadManage);
  $("manageEditionSelect").addEventListener("change", () => {
    state.manageEdition = $("manageEditionSelect").value;
    renderManage();
  });
  $("manageFilters").querySelectorAll(".pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("manageFilters").querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.manageFilter = btn.dataset.filter;
      state.manageListLimit = 200;
      renderManage();
    });
  });
  $("manageViewSwitch").querySelectorAll(".pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("manageViewSwitch").querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.manageView = btn.dataset.view;
      state.manageListLimit = 200;
      renderManage();
    });
  });
  let manageSearchTimer = null;
  $("manageSearch").addEventListener("input", () => {
    clearTimeout(manageSearchTimer);
    manageSearchTimer = setTimeout(() => {
      state.manageQuery = $("manageSearch").value.trim();
      state.manageListLimit = 200;
      renderManage();
    }, 100);
  });

  // Settings & Audit
  $("pwForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if ($("newPw").value !== $("newPw2").value) return toast("兩次輸入的新密碼不一致", "err");
    try {
      await api("/api/admin/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ old_password: $("oldPw").value, new_password: $("newPw").value }),
      });
      $("pwForm").reset();
      toast("密碼已更新");
      loadAudit();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  async function loadAudit() {
    $("auditList").textContent = "載入中…";
    try {
      const data = await api("/api/admin/audit");
      if (!data.entries.length) {
        $("auditList").innerHTML = `<p class="muted">暫無紀錄</p>`;
        return;
      }
      $("auditList").innerHTML = data.entries.map((r) => `
        <div class="audit-row">
          <span class="muted">${escapeHtml(formatTime(r.ts))}</span>
          <strong>${escapeHtml(r.action)}</strong>
          <span><code>${escapeHtml(r.target)}</code> <span class="muted">(${escapeHtml(r.user)} @ ${escapeHtml(r.ip)})</span></span>
        </div>
      `).join("");
    } catch (err) {
      $("auditList").textContent = `載入失敗：${err.message}`;
    }
  }
  $("refreshAuditBtn").addEventListener("click", loadAudit);

  checkAuth().catch((err) => {
    $("loginErr").textContent = `連線失敗：${err.message}`;
    $("loginErr").hidden = false;
  });
})();

