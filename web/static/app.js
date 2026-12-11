/* PaperTally AI — Theme Switcher, Scroll Motions, Mobile RAM Scanner & Studio Dashboard */

/* ============================================================================
 * THEME TOGGLE (DARK MODE DEFAULT + NORMAL LIGHT MODE)
 * ============================================================================ */
function initThemeToggle() {
  const btn = document.getElementById("theme-toggle-btn");
  const iconEl = document.getElementById("theme-icon");
  const labelEl = document.getElementById("theme-label");

  const sunSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`;
  const moonSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("pt_theme", theme);
    if (iconEl) iconEl.innerHTML = theme === "dark" ? moonSvg : sunSvg;
    if (labelEl) labelEl.textContent = theme === "dark" ? "Dark" : "Light";
  }

  applyTheme(localStorage.getItem("pt_theme") || "dark");
  if (btn) {
    btn.onclick = () => {
      const current = document.documentElement.getAttribute("data-theme") || "dark";
      applyTheme(current === "dark" ? "light" : "dark");
    };
  }
}

/* ============================================================================
 * SCROLL PROGRESS, REVEAL MOTIONS & INTERACTIVE SHOWCASE
 * ============================================================================ */
function initStoryShowcase() {
  // Showcase tab switcher (01 Capture | 02 Verify | 03 Storage)
  const tabs = document.querySelectorAll(".showcase-tab");
  const panes = document.querySelectorAll(".showcase-pane");
  tabs.forEach((tab) => {
    tab.onclick = () => {
      const targetId = tab.dataset.pane;
      tabs.forEach((t) => t.classList.toggle("active", t === tab));
      panes.forEach((p) => p.classList.toggle("active", p.id === targetId));
    };
  });

  // Interactive Batch Storage Calculator
  const bSlider = document.getElementById("calc-booklets");
  const pSlider = document.getElementById("calc-pages");
  function updateCalc() {
    if (!bSlider || !pSlider) return;
    const b = parseInt(bSlider.value, 10);
    const p = parseInt(pSlider.value, 10);
    document.getElementById("calc-booklets-val").textContent = String(b);
    document.getElementById("calc-pages-val").textContent = String(p);
    const rawMb = b * p * 4.5;
    const compMb = b * p * 0.14;
    const savedPct = ((1 - compMb / rawMb) * 100).toFixed(1);
    document.getElementById("calc-raw-out").textContent =
      rawMb >= 1000 ? `${(rawMb / 1024).toFixed(2)} GB` : `${rawMb.toFixed(0)} MB`;
    document.getElementById("calc-comp-out").textContent = `${compMb.toFixed(1)} MB`;
    document.getElementById("calc-comp-bar").style.width = `${Math.max(3, (compMb / rawMb) * 100)}%`;
    document.getElementById("calc-save-note").textContent =
      `Saves ${savedPct}% local storage across ${b * p} pages — purged automatically after finalization.`;
  }
  if (bSlider && pSlider) {
    bSlider.oninput = updateCalc;
    pSlider.oninput = updateCalc;
    updateCalc();
  }
}

/* ============================================================================
 * SHARED HELPERS & AUDIO FEEDBACK
 * ============================================================================ */
const AudioFeedback = (() => {
  let ctx = null;
  function tone(freq, durationMs, type = "sine") {
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type;
      osc.frequency.value = freq;
      gain.gain.setValueAtTime(0.12, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + durationMs / 1000);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + durationMs / 1000);
    } catch (_) {}
  }
  return {
    pageOk: () => tone(680, 90, "sine"),
    bookletDone: () => {
      tone(660, 110, "sine");
      setTimeout(() => tone(880, 180, "sine"), 120);
    },
    warn: () => tone(240, 260, "sawtooth"),
  };
})();

function showStudioToast(msg, kind = "ok") {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `studio-toast ${kind}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || `HTTP ${res.status}`);
  }
  return res.json();
}

/* ============================================================================
 * MOBILE SCANNER (RAM-ONLY CANVAS UPLOAD)
 * ============================================================================ */
async function initMobileScanner() {
  const examSelect = document.getElementById("exam-select");
  const activeBanner = document.getElementById("active-banner");
  const toastEl = document.getElementById("status-toast");
  const snapBtn = document.getElementById("snap-btn");
  const undoBtn = document.getElementById("undo-btn");
  const splitBtn = document.getElementById("split-btn");
  const scanModeBtn = document.getElementById("scan-mode-btn");
  const autoSnapBtn = document.getElementById("auto-snap-btn");
  const completeBtn = document.getElementById("complete-btn");
  const videoEl = document.getElementById("camera-video");
  const fallbackWrap = document.getElementById("camera-fallback");
  const fallbackFile = document.getElementById("fallback-file");
  const modal = document.getElementById("guard-modal");
  const guardTitle = document.getElementById("guard-title");
  const guardMsg = document.getElementById("guard-msg");
  const guardActions = document.getElementById("guard-actions");

  const pagesSheetBtn = document.getElementById("pages-sheet-btn");
  const pagesSheet = document.getElementById("pages-sheet");
  const closeSheetBtn = document.getElementById("close-sheet-btn");
  const sheetThumbs = document.getElementById("sheet-thumbs");
  const lastThumbImg = document.getElementById("last-thumb-img");
  const thumbPlaceholder = document.getElementById("thumb-placeholder");
  const pageCountBadge = document.getElementById("page-count-badge");

  let currentExamId = null;
  let currentBooklet = null;
  let lastBlob = null;
  let autoSnapEnabled = false;
  let scanMode = new URLSearchParams(location.search).get("mode") === "qpaper" ? "qpaper" : "booklet";
  let qpBlobs = [];
  let toastTimer = null;

  function updateModePill() {
    if (!scanModeBtn) return;
    scanModeBtn.textContent = scanMode === "qpaper" ? "Q-Paper" : "Booklet";
    scanModeBtn.classList.toggle("active-auto", scanMode === "qpaper");
  }
  updateModePill();

  function setToast(msg, kind = "info") {
    toastEl.textContent = msg;
    toastEl.className = `cam-toast ${kind}`;
    toastEl.style.display = "block";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastEl.style.display = "none";
    }, 3200);
  }

  function renderBookletState() {
    if (scanMode === "qpaper") {
      const qCount = qpBlobs.length;
      pageCountBadge.textContent = String(qCount);
      activeBanner.textContent = `Question Paper · ${qCount} page(s)`;
      activeBanner.style.display = "inline-block";
      completeBtn.disabled = qCount === 0;
      completeBtn.textContent = qCount ? `Save Rubric (${qCount})` : "Save Rubric";
      lastThumbImg.style.display = "none";
      thumbPlaceholder.style.display = qCount ? "inline" : "inline";
      thumbPlaceholder.textContent = qCount ? `QP:${qCount}` : "Pages";
      sheetThumbs.innerHTML = qpBlobs
        .map((_, i) => `<div class="sheet-thumb-item" style="display:flex;align-items:center;justify-content:center;background:#1e1e23;font-size:0.8rem;">QP ${i + 1}</div>`)
        .join("");
      return;
    }

    thumbPlaceholder.textContent = "Pages";
    const count = currentBooklet ? currentBooklet.page_count || 0 : 0;
    pageCountBadge.textContent = String(count);

    if (!currentBooklet || count === 0) {
      activeBanner.style.display = "none";
      completeBtn.disabled = true;
      completeBtn.textContent = "Done";
      lastThumbImg.style.display = "none";
      thumbPlaceholder.style.display = "inline";
    } else {
      const reg = currentBooklet.register_no || "Reading Roll No";
      activeBanner.textContent = `${reg} · Page ${count}`;
      activeBanner.style.display = "inline-block";
      completeBtn.disabled = false;
      completeBtn.textContent = `Done (${count})`;
      const pages = currentBooklet.pages || [];
      const last = pages[pages.length - 1];
      if (last && last.file_path) {
        const fname = last.file_path.split(/[\\/]/).pop();
        lastThumbImg.src = `/scans/${currentBooklet.exam_id}/${currentBooklet.id}/${fname}`;
        lastThumbImg.style.display = "block";
        thumbPlaceholder.style.display = "none";
      }
    }

    sheetThumbs.innerHTML = "";
    if (currentBooklet && currentBooklet.pages && currentBooklet.pages.length) {
      currentBooklet.pages.forEach((p) => {
        if (!p.file_path) return;
        const fname = p.file_path.split(/[\\/]/).pop();
        const div = document.createElement("div");
        div.className = "sheet-thumb-item";
        div.innerHTML = `<img src="/scans/${currentBooklet.exam_id}/${currentBooklet.id}/${fname}" alt="P${p.page_num}" /><span class="sheet-thumb-num">P${p.page_num}</span>`;
        sheetThumbs.appendChild(div);
      });
    } else {
      sheetThumbs.innerHTML = `<div style="grid-column:1/-1; text-align:center; color:var(--muted); padding:18px 0; font-size:0.84rem;">No pages captured in this booklet yet.</div>`;
    }
  }

  async function loadExamState() {
    const data = await apiJson("/api/exams");
    examSelect.innerHTML = data.exams
      .map((e) => `<option value="${e.id}">${e.name} (Max ${e.max_marks})</option>`)
      .join("");
    currentExamId = currentExamId || data.exams[0]?.id;
    examSelect.value = currentExamId;
    const state = await apiJson(`/api/exams/${currentExamId}/state`);
    currentBooklet = state.open_booklet;
    renderBookletState();
  }

  async function ensureOpenBooklet() {
    if (currentBooklet && currentBooklet.status === "OPEN") return currentBooklet;
    currentBooklet = await apiJson(`/api/exams/${currentExamId}/booklets/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reuse_open: true }),
    });
    return currentBooklet;
  }

  function showGuardModal(title, message, actions) {
    guardTitle.textContent = title;
    guardMsg.textContent = message;
    guardActions.innerHTML = "";
    actions.forEach(({ label, cls, onClick }) => {
      const b = document.createElement("button");
      b.className = `btn ${cls || ""}`;
      b.textContent = label;
      b.onclick = () => {
        modal.classList.remove("open");
        onClick();
      };
      guardActions.appendChild(b);
    });
    modal.classList.add("open");
  }

  async function uploadBlob(blob, flags = {}) {
    lastBlob = blob;
    if (scanMode === "qpaper") {
      qpBlobs.push(blob);
      AudioFeedback.pageOk();
      renderBookletState();
      setToast(`Added Question Paper Page ${qpBlobs.length}`, "ok");
      return;
    }
    await ensureOpenBooklet();
    const form = new FormData();
    form.append("file", blob, "frame.webp");
    form.append("force_blur", String(Boolean(flags.force_blur)));
    form.append("force_duplicate", String(Boolean(flags.force_duplicate)));
    form.append("force_cover", String(Boolean(flags.force_cover)));

    setToast("Uploading to server for verification...", "info");
    const res = await apiJson(`/api/booklets/${currentBooklet.id}/pages`, {
      method: "POST",
      body: form,
    });

    if (!res.accepted) {
      AudioFeedback.warn();
      setToast(res.message, "err");
      if (res.reason === "accidental_new_booklet") {
        showGuardModal("New Booklet Detected!", res.message, [
          { label: "Cancel", onClick: () => {} },
          {
            label: "Keep in Current",
            onClick: () => uploadBlob(lastBlob, { force_cover: true }),
          },
          {
            label: "Complete Previous & Start New",
            cls: "btn-success",
            onClick: async () => {
              await completeCurrentBooklet();
              await uploadBlob(lastBlob);
            },
          },
        ]);
      } else if (res.reason === "register_duplicate") {
        showGuardModal("Duplicate Student Paper!", res.message, [
          {
            label: "Discard Booklet",
            cls: "btn-danger",
            onClick: async () => {
              await apiJson(`/api/booklets/${currentBooklet.id}`, { method: "DELETE" });
              currentBooklet = null;
              renderBookletState();
              setToast("Duplicate paper discarded.", "info");
            },
          },
          {
            label: "Scan Anyway",
            onClick: () => uploadBlob(lastBlob, { force_duplicate: true }),
          },
        ]);
      } else if (res.reason === "visual_duplicate") {
        showGuardModal("Duplicate Page!", res.message, [
          { label: "Retake Next Page", cls: "btn-primary", onClick: () => {} },
          {
            label: "Keep Anyway",
            onClick: () => uploadBlob(lastBlob, { force_duplicate: true }),
          },
        ]);
      } else if (res.reason === "blurry") {
        showGuardModal("Blurry Capture", res.message, [
          { label: "Retake", cls: "btn-primary", onClick: () => {} },
          {
            label: "Keep Anyway",
            onClick: () => uploadBlob(lastBlob, { force_blur: true }),
          },
        ]);
      }
      return;
    }

    AudioFeedback.pageOk();
    currentBooklet = res.booklet;
    renderBookletState();
    const extra = res.page_warning ? ` (${res.page_warning})` : "";
    setToast(`Saved Page ${res.page.page_num} (${res.compressed_kb} KB)${extra}`, "ok");
  }

  async function completeCurrentBooklet() {
    if (scanMode === "qpaper") {
      if (!qpBlobs.length) return;
      setToast("Extracting Question Paper rubric...", "info");
      completeBtn.disabled = true;
      const form = new FormData();
      qpBlobs.forEach((b, i) => form.append("files", b, `qp_${i + 1}.webp`));
      const res = await apiJson(`/api/exams/${currentExamId}/question-paper`, {
        method: "POST",
        body: form,
      });
      AudioFeedback.bookletDone();
      qpBlobs = [];
      scanMode = "booklet";
      updateModePill();
      renderBookletState();
      setToast(`Rubric saved (${(res.rubric.questions || []).length} questions). Ready for booklets!`, "ok");
      return;
    }
    if (!currentBooklet || !currentBooklet.page_count) return;
    setToast("Counting marks across all pages...", "info");
    completeBtn.disabled = true;
    const completed = await apiJson(`/api/booklets/${currentBooklet.id}/complete`, {
      method: "POST",
    });
    AudioFeedback.bookletDone();
    const label = completed.register_no || "Student";
    const statusNote = completed.needs_review ? " — Flagged for review" : "";
    setToast(`Saved ${label}: Total ${completed.computed_total}${statusNote}`, "ok");
    currentBooklet = null;
    renderBookletState();
  }

  const getPortraitConstraints = () => ({
    video: {
      facingMode: { ideal: "environment" },
      width: { ideal: 1080 },
      height: { ideal: 1440 },
      aspectRatio: { ideal: 3 / 4 },
      resizeMode: "crop-and-scale",
    },
    audio: false,
  });

  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("HTTPS required for getUserMedia");
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(getPortraitConstraints());
    } catch (_) {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment", width: { ideal: 1080 }, height: { ideal: 1440 } },
        audio: false,
      });
    }
    videoEl.srcObject = stream;
    const track = stream.getVideoTracks()[0];
    if (track && typeof track.applyConstraints === "function") {
      window.addEventListener("orientationchange", () => {
        track.applyConstraints({
          width: { ideal: 1080 },
          height: { ideal: 1440 },
          aspectRatio: { ideal: 3 / 4 },
        }).catch(() => {});
      });
    }
  } catch (_) {
    videoEl.style.display = "none";
    fallbackWrap.style.display = "block";
    snapBtn.onclick = () => fallbackFile.click();
  }

  if (!snapBtn.onclick) {
    const offscreen = document.createElement("canvas");
    snapBtn.onclick = () => {
      if (!videoEl.videoWidth) return;
      offscreen.width = videoEl.videoWidth;
      offscreen.height = videoEl.videoHeight;
      offscreen.getContext("2d").drawImage(videoEl, 0, 0);
      offscreen.toBlob((blob) => {
        if (blob) uploadBlob(blob);
      }, "image/webp", 0.82);
    };
  }

  fallbackFile.onchange = () => {
    const file = fallbackFile.files[0];
    if (file) uploadBlob(file);
    fallbackFile.value = "";
  };

  undoBtn.onclick = async () => {
    if (scanMode === "qpaper") {
      if (qpBlobs.length) {
        qpBlobs.pop();
        renderBookletState();
        setToast("Removed last Question Paper page", "info");
      }
      return;
    }
    if (!currentBooklet) return;
    const res = await apiJson(`/api/booklets/${currentBooklet.id}/undo-last-page`, { method: "POST" });
    currentBooklet = res.booklet;
    renderBookletState();
    setToast(`Removed Page ${res.removed_page}`, "info");
  };

  splitBtn.onclick = async () => {
    if (!currentBooklet || (currentBooklet.page_count || 0) < 2) {
      return setToast("Need at least 2 pages to split last page into a new booklet.", "info");
    }
    setToast("Completing previous booklet & moving last page...", "info");
    const res = await apiJson(`/api/booklets/${currentBooklet.id}/split-last-page`, { method: "POST" });
    AudioFeedback.bookletDone();
    currentBooklet = res.new_booklet;
    renderBookletState();
    setToast("Moved last page to a new student booklet.", "ok");
  };

  const motionCanvas = document.createElement("canvas");
  motionCanvas.width = 64;
  motionCanvas.height = 48;
  const motionCtx = motionCanvas.getContext("2d", { willReadFrequently: true });
  let prevSample = null;
  let sawFlipMotion = false;
  let steadyCount = 0;
  let lastAutoSnapMs = 0;
  let uploading = false;

  pagesSheetBtn.onclick = () => pagesSheet.classList.add("open");
  closeSheetBtn.onclick = () => pagesSheet.classList.remove("open");
  pagesSheet.onclick = (e) => {
    if (e.target === pagesSheet) pagesSheet.classList.remove("open");
  };

  if (scanModeBtn) {
    scanModeBtn.onclick = () => {
      scanMode = scanMode === "booklet" ? "qpaper" : "booklet";
      updateModePill();
      renderBookletState();
      setToast(
        scanMode === "qpaper"
          ? "Question Paper mode: snap pages then tap Save Rubric."
          : "Booklet mode: snap student pages.",
        "info"
      );
    };
  }

  autoSnapBtn.onclick = () => {
    autoSnapEnabled = !autoSnapEnabled;
    autoSnapBtn.textContent = autoSnapEnabled ? "Auto: On" : "Auto: Off";
    autoSnapBtn.classList.toggle("active-auto", autoSnapEnabled);
  };

  setInterval(() => {
    if (!autoSnapEnabled || uploading || modal.classList.contains("open") || !videoEl.videoWidth) {
      prevSample = null;
      return;
    }
    motionCtx.drawImage(videoEl, 0, 0, 64, 48);
    const frame = motionCtx.getImageData(0, 0, 64, 48).data;
    if (prevSample) {
      let diffSum = 0;
      for (let i = 0; i < frame.length; i += 4) {
        diffSum += Math.abs(frame[i] - prevSample[i]) + Math.abs(frame[i + 1] - prevSample[i + 1]);
      }
      const meanDiff = diffSum / (64 * 48 * 2);
      if (meanDiff > 16) {
        sawFlipMotion = true;
        steadyCount = 0;
      } else if (sawFlipMotion && meanDiff < 4.5) {
        steadyCount += 1;
        if (steadyCount >= 3 && Date.now() - lastAutoSnapMs > 2500) {
          sawFlipMotion = false;
          steadyCount = 0;
          lastAutoSnapMs = Date.now();
          uploading = true;
          const offscreen = document.createElement("canvas");
          offscreen.width = videoEl.videoWidth;
          offscreen.height = videoEl.videoHeight;
          offscreen.getContext("2d").drawImage(videoEl, 0, 0);
          offscreen.toBlob(async (blob) => {
            try {
              if (blob) await uploadBlob(blob);
            } finally {
              uploading = false;
            }
          }, "image/webp", 0.82);
        }
      }
    }
    prevSample = new Uint8ClampedArray(frame);
  }, 260);

  completeBtn.onclick = completeCurrentBooklet;
  examSelect.onchange = () => {
    currentExamId = examSelect.value;
    loadExamState();
  };

  await loadExamState();
}

/* ============================================================================
 * TEACHER STUDIO WORKBENCH
 * ============================================================================ */
async function initDashboard() {
  const examSelect = document.getElementById("exam-select");
  const statusBadge = document.getElementById("exam-status-badge");
  const alertsEl = document.getElementById("retention-alerts");
  const statBooklets = document.getElementById("stat-booklets");
  const statFlagged = document.getElementById("stat-flagged");
  const statStorage = document.getElementById("stat-storage");
  const storageBar = document.getElementById("storage-bar");
  const storageSub = document.getElementById("storage-sub");
  const statAvg = document.getElementById("stat-avg");
  const statPass = document.getElementById("stat-pass");
  const statActive = document.getElementById("stat-active");
  const tbody = document.getElementById("booklets-tbody");
  const exportXlsxBtn = document.getElementById("export-xlsx-btn");
  const exportCsvBtn = document.getElementById("export-csv-btn");
  const finalizeBtn = document.getElementById("finalize-btn");
  const searchInput = document.getElementById("search-input");
  const sortSelect = document.getElementById("sort-select");

  // Progressive disclosure toggles (Stats drawer, IP Webcam drawer, Actions dropdown)
  const qpBtn = document.getElementById("toggle-qp-btn");
  const qpDrawer = document.getElementById("qp-drawer");
  const statsBtn = document.getElementById("toggle-stats-btn");
  const statsDrawer = document.getElementById("stats-drawer");
  const ipcamBtn = document.getElementById("toggle-ipcam-btn");
  const ipcamDrawer = document.getElementById("ipcam-drawer");
  const actionsBtn = document.getElementById("actions-menu-btn");
  const actionsMenu = document.getElementById("actions-menu");

  if (qpBtn && qpDrawer) {
    qpBtn.onclick = () => qpDrawer.classList.toggle("open");
  }

  if (statsBtn && statsDrawer) {
    statsBtn.onclick = () => statsDrawer.classList.toggle("open");
  }
  if (ipcamBtn && ipcamDrawer) {
    ipcamBtn.onclick = () => ipcamDrawer.classList.toggle("open");
  }
  if (actionsBtn && actionsMenu) {
    actionsBtn.onclick = (e) => {
      e.stopPropagation();
      actionsMenu.classList.toggle("open");
    };
    document.addEventListener("click", () => actionsMenu.classList.remove("open"));
  }

  let currentExamId = null;
  let allBooklets = [];
  let activeFilter = "ALL";
  let editingBooklet = null;

  async function refresh() {
    const examsResp = await apiJson("/api/exams");
    const exams = examsResp.exams;
    if (!currentExamId && exams.length) currentExamId = exams[0].id;

    examSelect.innerHTML = exams
      .map((e) => `<option value="${e.id}">${e.name} (${e.completed_booklets} papers)</option>`)
      .join("");
    examSelect.value = currentExamId;

    alertsEl.innerHTML = (examsResp.retention_alerts || [])
      .map((a) => `<div class="banner-warn">${a.message}</div>`)
      .join("");

    const state = await apiJson(`/api/exams/${currentExamId}/state`);
    const ex = state.exam;
    statusBadge.textContent = ex.photos_purged ? "PURGED (RECORDS KEPT)" : ex.status;
    statusBadge.className = `badge ${ex.status === "FINALIZED" ? "badge-ok" : "badge-open"}`;
    exportXlsxBtn.href = `/api/exams/${currentExamId}/export?format=xlsx`;
    exportCsvBtn.href = `/api/exams/${currentExamId}/export?format=csv`;

    const qpStatus = document.getElementById("qp-status-text");
    const qpArea = document.getElementById("qp-preview-area");
    const qpThumbs = document.getElementById("qp-thumbs");
    const qpChips = document.getElementById("qp-rubric-chips");
    const qpSummaryItem = document.getElementById("qp-summary-item");
    const qpQuickOpen = document.getElementById("qp-quick-open");
    if (qpQuickOpen && qpDrawer) {
      qpQuickOpen.onclick = () => {
        qpDrawer.classList.toggle("open");
        if (qpDrawer.classList.contains("open")) {
          qpDrawer.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      };
    }
    if (qpStatus) {
      if (ex.question_paper_json) {
        try {
          const parsed = JSON.parse(ex.question_paper_json);
          const qs = parsed.questions || [];
          const urls = parsed.page_urls || [];
          qpStatus.textContent = `${parsed.exam_title || "Question Paper"} — ${qs.length} questions (${parsed.total_marks || ex.max_marks} marks), ${urls.length} page(s) saved.`;
          if (qpBtn) qpBtn.textContent = `Question Paper (${qs.length || urls.length})`;
          if (qpSummaryItem) qpSummaryItem.style.display = "flex";
          if (qpQuickOpen) qpQuickOpen.textContent = `View (${urls.length}p / ${qs.length}Q)`;
          if (qpArea) {
            qpArea.style.display = "block";
            if (qpThumbs) {
              qpThumbs.innerHTML = urls.length
                ? urls.map((u, i) => `<a href="${u}" target="_blank" class="viewer-thumb-btn" title="Open Question Paper Page ${i + 1}"><img src="${u}" alt="QP ${i + 1}" /></a>`).join("")
                : `<span style="font-size:0.78rem; color:var(--muted);">No saved images yet — re-scan in Mobile Q-Paper mode or upload below.</span>`;
            }
            if (qpChips) {
              qpChips.innerHTML = qs.length
                ? qs.map((q) => `<span class="spec-pill tabular">${q.question_label}: ${q.max_marks}m</span>`).join("")
                : "";
            }
          }
        } catch (_) {}
      } else {
        qpStatus.textContent = "Upload question paper photos once (or scan via Mobile Q-Paper mode) to cross-check each question's max marks.";
        if (qpBtn) qpBtn.textContent = "Question Paper";
        if (qpSummaryItem) qpSummaryItem.style.display = "none";
        if (qpArea) qpArea.style.display = "none";
      }
    }

    allBooklets = state.booklets || [];
    const finished = allBooklets.filter((b) => b.status !== "OPEN");
    const flagged = finished.filter((b) => b.needs_review);
    const totalBytes = allBooklets.reduce(
      (acc, b) => acc + (b.pages || []).reduce((pAcc, p) => pAcc + (p.file_size_bytes || 0), 0),
      0
    );
    const usedMb = totalBytes / (1024 * 1024);
    const budgetPct = Math.min(100, (usedMb / 168.0) * 100);

    const an = state.analytics || { avg_score: 0, highest_score: 0, pass_percent: 0 };
    statBooklets.textContent = String(finished.length);
    statFlagged.textContent = String(flagged.length);
    statStorage.textContent = `${usedMb.toFixed(2)} MB`;
    storageBar.style.width = `${budgetPct.toFixed(1)}%`;
    storageSub.textContent = `${budgetPct.toFixed(1)}% of 168 MB batch budget`;
    statAvg.textContent = `${an.avg_score} / ${an.highest_score}`;
    statPass.textContent = `${an.pass_percent}%`;
    statActive.textContent = state.open_booklet
      ? `${state.open_booklet.register_no || state.open_booklet.id} (${state.open_booklet.page_count}p)`
      : "Idle";

    renderTable();
  }

  function renderTable() {
    const q = (searchInput.value || "").trim().toLowerCase();
    const sortBy = sortSelect ? sortSelect.value : "newest";

    let rows = allBooklets.filter((b) => {
      if (activeFilter !== "ALL" && b.status !== activeFilter) return false;
      if (q) {
        const hay = `${b.register_no} ${b.student_name}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    rows = rows.slice().sort((a, b) => {
      if (sortBy === "reg") return (a.register_no || "").localeCompare(b.register_no || "");
      if (sortBy === "high") return (b.computed_total || 0) - (a.computed_total || 0);
      if (sortBy === "low") return (a.computed_total || 0) - (b.computed_total || 0);
      if (sortBy === "flagged") return (b.needs_review ? 1 : 0) - (a.needs_review ? 1 : 0);
      return 0;
    });

    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No booklets yet. Scan Page 1 from the Mobile Scanner or IP Webcam to begin.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map((b) => {
        const qSummary = (b.question_marks || [])
          .map((m) => `${m.question_label}:${m.marks}`)
          .join(" · ");
        const badgeCls =
          b.status === "COMPLETE" ? "badge-ok" : b.status === "FLAGGED" ? "badge-warn" : "badge-open";
        const firstPage = (b.pages || []).find((p) => p.file_path);
        const thumbHtml = firstPage
          ? `<img class="thumb-mini" src="/scans/${b.exam_id}/${b.id}/${firstPage.file_path.split(/[\\/]/).pop()}" alt="P1" />`
          : `<div class="thumb-mini" style="display:flex;align-items:center;justify-content:center;font-size:0.68rem;color:var(--muted);">—</div>`;
        return `
          <tr>
            <td>${thumbHtml}</td>
            <td class="tabular"><strong>${b.register_no || "—"}</strong></td>
            <td>${b.student_name || "—"}</td>
            <td class="tabular">${b.page_count}p</td>
            <td style="max-width:260px; color:var(--muted);">${qSummary || b.review_reason || "—"}</td>
            <td class="tabular"><strong>${b.computed_total}</strong></td>
            <td><span class="badge ${badgeCls}">${b.status}</span></td>
            <td class="no-print"><button class="btn btn-sm" onclick="window.__openReview('${b.id}')">Verify / Edit</button></td>
          </tr>`;
      })
      .join("");
  }

  // Review Studio Modal
  const mainImgEl = document.getElementById("rev-main-img");
  const pageCaptionEl = document.getElementById("rev-page-caption");

  function setMainPreview(pageObj, booklet) {
    if (!pageObj || !pageObj.file_path) {
      mainImgEl.src = "";
      pageCaptionEl.textContent = "Image purged (grade record preserved)";
      return;
    }
    const fname = pageObj.file_path.split(/[\\/]/).pop();
    mainImgEl.src = `/scans/${booklet.exam_id}/${booklet.id}/${fname}`;
    mainImgEl.classList.remove("zoomed");
    pageCaptionEl.textContent = `Page ${pageObj.page_num} · ${(pageObj.file_size_bytes / 1024).toFixed(1)} KB (click to zoom)`;
    document.querySelectorAll(".viewer-thumb-btn").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.dataset.pnum) === pageObj.page_num);
    });
  }

  mainImgEl.onclick = () => mainImgEl.classList.toggle("zoomed");
  document.getElementById("rev-zoom-btn").onclick = () => mainImgEl.classList.toggle("zoomed");

  window.__openReview = (bookletId) => {
    const b = allBooklets.find((x) => x.id === bookletId);
    if (!b) return;
    editingBooklet = JSON.parse(JSON.stringify(b));
    document.getElementById("rev-id").textContent = b.id;
    document.getElementById("rev-reg").value = b.register_no || "";
    document.getElementById("rev-name").value = b.student_name || "";

    const warnBox = document.getElementById("rev-warning");
    if (b.review_reason) {
      warnBox.style.display = "block";
      warnBox.textContent = b.review_reason;
    } else {
      warnBox.style.display = "none";
    }

    const pagesEl = document.getElementById("rev-pages");
    pagesEl.innerHTML = (b.pages || [])
      .map((p) => {
        if (!p.file_path) return `<div class="viewer-thumb-btn" data-pnum="${p.page_num}">P${p.page_num}</div>`;
        const fname = p.file_path.split(/[\\/]/).pop();
        return `<button class="viewer-thumb-btn" data-pnum="${p.page_num}" type="button">
          <img src="/scans/${b.exam_id}/${b.id}/${fname}" alt="Page ${p.page_num}" />
        </button>`;
      })
      .join("");

    pagesEl.querySelectorAll(".viewer-thumb-btn").forEach((btn) => {
      btn.onclick = () => {
        const pg = (b.pages || []).find((x) => x.page_num === Number(btn.dataset.pnum));
        setMainPreview(pg, b);
      };
    });

    if (b.pages && b.pages.length) {
      setMainPreview(b.pages[0], b);
    } else {
      setMainPreview(null, b);
    }

    renderQuestionInputs();
    document.getElementById("review-modal").classList.add("open");
  };

  function renderQuestionInputs() {
    const container = document.getElementById("rev-questions");
    const list = editingBooklet.question_marks || [];
    container.innerHTML = list
      .map(
        (m, idx) => `
      <div class="row">
        <input class="input q-lbl" data-idx="${idx}" value="${m.question_label}" style="width:92px;" />
        <input class="input q-val tabular" data-idx="${idx}" type="number" step="0.5" value="${m.marks}" style="width:92px;" />
        <button class="btn btn-sm" onclick="window.__delQ(${idx})" type="button">×</button>
      </div>`
      )
      .join("");

    container.querySelectorAll(".q-lbl").forEach((el) => {
      el.oninput = () => {
        editingBooklet.question_marks[el.dataset.idx].question_label = el.value;
      };
    });
    container.querySelectorAll(".q-val").forEach((el) => {
      el.oninput = () => {
        editingBooklet.question_marks[el.dataset.idx].marks = parseFloat(el.value) || 0;
        updateReviewTotal();
      };
    });
    updateReviewTotal();
  }

  function updateReviewTotal() {
    const total = (editingBooklet.question_marks || []).reduce(
      (s, m) => s + (parseFloat(m.marks) || 0),
      0
    );
    document.getElementById("rev-total").textContent = String(Math.round(total * 100) / 100);
  }

  window.__delQ = (idx) => {
    editingBooklet.question_marks.splice(idx, 1);
    renderQuestionInputs();
  };

  document.getElementById("add-q-btn").onclick = () => {
    const nextNum = (editingBooklet.question_marks || []).length + 1;
    editingBooklet.question_marks.push({ question_label: `Q${nextNum}`, marks: 0 });
    renderQuestionInputs();
  };

  document.getElementById("close-review-btn").onclick = () => {
    document.getElementById("review-modal").classList.remove("open");
  };

  document.getElementById("rev-save-btn").onclick = async () => {
    await apiJson(`/api/booklets/${editingBooklet.id}/marks`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        register_no: document.getElementById("rev-reg").value,
        student_name: document.getElementById("rev-name").value,
        question_marks: editingBooklet.question_marks,
        resolve_review: true,
      }),
    });
    document.getElementById("review-modal").classList.remove("open");
    showStudioToast("Booklet marks saved and verified.", "ok");
    await refresh();
  };

  document.getElementById("rev-delete-btn").onclick = async () => {
    await apiJson(`/api/booklets/${editingBooklet.id}`, { method: "DELETE" });
    document.getElementById("review-modal").classList.remove("open");
    showStudioToast("Booklet deleted.", "ok");
    await refresh();
  };

  document.getElementById("rev-retally-btn").onclick = async () => {
    const btn = document.getElementById("rev-retally-btn");
    btn.disabled = true;
    btn.textContent = "Re-tallying...";
    try {
      await apiJson(`/api/booklets/${editingBooklet.id}/re-tally`, { method: "POST" });
      await refresh();
      window.__openReview(editingBooklet.id);
      showStudioToast("AI tally refreshed.", "ok");
    } finally {
      btn.disabled = false;
      btn.textContent = "Re-run AI";
    }
  };

  document.getElementById("print-btn").onclick = () => window.print();

  async function openQrModal() {
    const info = await apiJson("/api/connect-info");
    document.getElementById("qr-container").innerHTML = info.qr_svg || "<p>QR unavailable</p>";
    document.getElementById("qr-url-label").innerHTML = `<a href="${info.mobile_url}" target="_blank" style="color:var(--ink);">${info.mobile_url}</a>`;
    document.getElementById("qr-https-note").innerHTML = info.is_https
      ? '<span class="badge badge-ok">HTTPS Active — Phone rear camera ready</span>'
      : '<span class="badge badge-warn">Local HTTP only — start ngrok/cloudflared for live phone camera</span>';
    document.getElementById("qr-modal").classList.add("open");
  }

  document.getElementById("qr-connect-btn").onclick = openQrModal;
  const heroQrBtn = document.getElementById("hero-qr-btn");
  if (heroQrBtn) heroQrBtn.onclick = openQrModal;
  document.getElementById("close-qr-btn").onclick = () => {
    document.getElementById("qr-modal").classList.remove("open");
  };

  document.getElementById("new-exam-btn").onclick = () => {
    document.getElementById("new-exam-modal").classList.add("open");
  };
  document.getElementById("cancel-exam-btn").onclick = () => {
    document.getElementById("new-exam-modal").classList.remove("open");
  };
  document.getElementById("save-exam-btn").onclick = async () => {
    const name = document.getElementById("new-exam-name").value.trim() || "New Exam";
    const subject = document.getElementById("new-exam-subject").value.trim();
    const maxMarks = parseFloat(document.getElementById("new-exam-max").value) || 80;
    const created = await apiJson("/api/exams", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, subject, max_marks: maxMarks }),
    });
    currentExamId = created.id;
    document.getElementById("new-exam-modal").classList.remove("open");
    showStudioToast(`Created batch: ${created.name}`, "ok");
    await refresh();
  };

  finalizeBtn.onclick = async () => {
    await apiJson(`/api/exams/${currentExamId}/finalize`, { method: "POST" });
    await refresh();
    showStudioToast("Exam finalized! Excel report saved & auto-purge scheduled.", "ok");
  };

  const qpUploadBtn = document.getElementById("qp-upload-btn");
  if (qpUploadBtn) {
    qpUploadBtn.onclick = async () => {
      const input = document.getElementById("qp-files-input");
      if (!input.files.length) return showStudioToast("Select 1 or more question paper photos first.", "err");
      qpUploadBtn.disabled = true;
      qpUploadBtn.textContent = "Extracting...";
      try {
        const form = new FormData();
        Array.from(input.files).forEach((f) => form.append("files", f));
        const res = await apiJson(`/api/exams/${currentExamId}/question-paper`, { method: "POST", body: form });
        showStudioToast(`Rubric extracted: ${(res.rubric.questions || []).length} questions`, "ok");
        await refresh();
      } finally {
        qpUploadBtn.disabled = false;
        qpUploadBtn.textContent = "Extract Rubric";
      }
    };
  }

  document.getElementById("ipcam-snap-btn").onclick = async () => {
    const url = document.getElementById("ipcam-url").value.trim();
    if (!url) return showStudioToast("Enter IP Webcam address (e.g. 192.168.1.50:8080)", "err");
    const booklet = await apiJson(`/api/exams/${currentExamId}/booklets/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reuse_open: true }),
    });
    const res = await apiJson(`/api/booklets/${booklet.id}/capture-ip-webcam`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ip_webcam_url: url }),
    });
    if (!res.accepted) showStudioToast(res.message, "err");
    else showStudioToast(`Captured Page ${res.page.page_num} (${res.compressed_kb} KB)`, "ok");
    await refresh();
  };

  document.getElementById("ipcam-complete-btn").onclick = async () => {
    const state = await apiJson(`/api/exams/${currentExamId}/state`);
    if (!state.open_booklet) return showStudioToast("No open booklet to complete.", "err");
    const done = await apiJson(`/api/booklets/${state.open_booklet.id}/complete`, { method: "POST" });
    showStudioToast(`Completed ${done.register_no || "Booklet"}: Total ${done.computed_total}`, "ok");
    await refresh();
  };

  document.querySelectorAll(".filter-btn").forEach((btn) => {
    btn.onclick = () => {
      activeFilter = btn.dataset.filter;
      document.querySelectorAll(".filter-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      renderTable();
    };
  });

  if (sortSelect) sortSelect.onchange = renderTable;
  searchInput.oninput = renderTable;
  examSelect.onchange = () => {
    currentExamId = examSelect.value;
    refresh();
  };

  // Keyboard shortcuts: '/' focuses search, 'Esc' closes modals
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".modal-backdrop.open").forEach((m) => m.classList.remove("open"));
    } else if (e.key === "/" && document.activeElement.tagName !== "INPUT") {
      e.preventDefault();
      searchInput.focus();
    }
  });

  const wsProto = location.protocol === "https:" ? "wss" : "ws";
  try {
    const ws = new WebSocket(`${wsProto}://${location.host}/ws/live`);
    ws.onmessage = () => refresh();
  } catch (_) {}

  await refresh();
}
