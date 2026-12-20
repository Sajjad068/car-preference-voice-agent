/* HW3 Persian RTL Dashboard — Client logic */
(() => {
  "use strict";

  const state = {
    phones: [],
    jobs: [],
    preferences: [],
    promptVersions: [],
    calls: [],
    selectedCallId: null,
    evalCases: [],
    evalRuns: [],
    activeCall: null,
    lastFinalizedCallId: null,
    speechRecognition: null,
    isSpeechRecognizing: false,
    mediaRecorder: null,
    mediaStream: null,
    recordedChunks: [],
    isAudioRecording: false,
  };

  // --- Utilities ---

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatNullable(value) {
    if (value === null || value === undefined || value === "") return "—";
    return escapeHtml(value);
  }

  function formatDate(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return escapeHtml(iso);
      return d.toLocaleString("fa-IR", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return escapeHtml(iso);
    }
  }

  function flagBadge(flag) {
    if (flag === "eligible") return '<span class="badge badge-success">eligible</span>';
    if (flag === "answered") return '<span class="badge badge-info">answered</span>';
    if (flag === "opt-out") return '<span class="badge badge-danger">opt-out</span>';
    return `<span class="badge badge-neutral">${escapeHtml(flag || "—")}</span>`;
  }

  function regressionBadge(status) {
    switch (status) {
      case "fixed":
        return '<span class="badge badge-success">fixed (بهبود یافت)</span>';
      case "broke":
        return '<span class="badge badge-danger">broke (خراب شد)</span>';
      case "pass_unchanged":
        return '<span class="badge badge-info">pass_unchanged</span>';
      case "fail_unchanged":
        return '<span class="badge badge-warning">fail_unchanged</span>';
      case "new":
        return '<span class="badge badge-neutral">new (جدید)</span>';
      default:
        return `<span class="badge badge-neutral">${escapeHtml(status || "—")}</span>`;
    }
  }

  function showToast(message, type = "info", durationMs = 4500) {
    const container = $("toast-container");
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, durationMs);
  }

  function setGlobalError(message) {
    const banner = $("global-error-banner");
    if (!message) {
      banner.style.display = "none";
      banner.textContent = "";
      return;
    }
    banner.textContent = message;
    banner.style.display = "block";
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    const contentType = resp.headers.get("content-type") || "";
    let data = null;
    if (contentType.includes("application/json")) {
      data = await resp.json().catch(() => null);
    } else {
      const text = await resp.text().catch(() => "");
      data = text ? { detail: text } : null;
    }
    if (!resp.ok) {
      const errMsg =
        (data && (data.detail || data.message)) ||
        `خطای HTTP ${resp.status}`;
      throw new Error(typeof errMsg === "string" ? errMsg : JSON.stringify(errMsg));
    }
    return data;
  }

  function setButtonLoading(btn, loading, loadingLabel = "در حال پردازش...") {
    if (!btn) return;
    if (loading) {
      if (!btn.dataset.origHtml) btn.dataset.origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = loadingLabel;
    } else {
      if (btn.dataset.origHtml) {
        btn.innerHTML = btn.dataset.origHtml;
        delete btn.dataset.origHtml;
      }
      btn.disabled = false;
    }
  }

  // --- Theme & Tabs ---

  function initTheme() {
    const saved = localStorage.getItem("hw3_theme") || "dark";
    applyTheme(saved);
    $("btn-theme-toggle").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      localStorage.setItem("hw3_theme", next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    const isDark = theme === "dark";
    $("theme-icon-sun").style.display = isDark ? "block" : "none";
    $("theme-icon-moon").style.display = isDark ? "none" : "block";
  }

  function switchTab(tabName) {
    if (tabName !== "voice") {
      stopTtsAudio();
    }
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function initTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.dataset.tab;
        switchTab(tab);
        if (tab === "traces") loadTraces().catch(reportError);
        if (tab === "evals") loadEvalsTab().catch(reportError);
      });
    });
  }

  function reportError(err) {
    const msg = err && err.message ? err.message : String(err);
    showToast(msg, "error", 6000);
  }

  // --- Health & Prompts ---

  async function loadHealth() {
    const pill = $("health-status");
    const txt = $("health-text");
    try {
      const h = await apiFetch("/api/health");
      pill.className = "health-pill " + (h.status === "ok" ? "ok" : "error");
      const gemStatus = h.gemini_configured ? "Gemini متصل" : "کلید Gemini تنظیم نشده";
      txt.textContent = `سرور فعال • ${gemStatus} • پرامپت ${h.active_prompt_version}`;
      const schedBadge = $("scheduler-info-badge");
      if (schedBadge) {
        schedBadge.textContent = h.scheduler_running
          ? `زمان‌بندی فعال (${h.daily_job_time})`
          : `زمان‌بندی غیرفعال (${h.daily_job_time})`;
        schedBadge.className = `badge ${h.scheduler_running ? "badge-success" : "badge-warning"}`;
      }
      setGlobalError(null);
    } catch (err) {
      pill.className = "health-pill error";
      txt.textContent = "خطا در ارتباط با سرور";
      setGlobalError(`عدم دسترسی به API: ${err.message}`);
    }
  }

  async function loadPromptVersions() {
    const versions = await apiFetch("/api/prompts");
    state.promptVersions = Array.isArray(versions) ? versions : [];
    const latest = state.promptVersions[state.promptVersions.length - 1] || "v1.1";
    const baseline = state.promptVersions[0] || "v1.0";

    document.querySelectorAll(".prompt-version-select").forEach((sel) => {
      const prev = sel.value;
      sel.innerHTML = state.promptVersions
        .map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`)
        .join("");
      if (prev && state.promptVersions.includes(prev)) {
        sel.value = prev;
      } else if (sel.id === "compare-baseline") {
        sel.value = baseline;
      } else {
        sel.value = latest;
      }
    });
  }

  // --- TAB 1: Phones & Daily Job ---

  async function loadPhonesTab() {
    const [phones, jobs, prefs] = await Promise.all([
      apiFetch("/api/phones"),
      apiFetch("/api/jobs"),
      apiFetch("/api/preferences"),
    ]);
    state.phones = Array.isArray(phones) ? phones : [];
    state.jobs = Array.isArray(jobs) ? jobs : [];
    state.preferences = Array.isArray(prefs) ? prefs : [];

    renderKpis();
    renderPhonesTable();
    renderJobsTable();
    renderPreferencesTable();
    renderVoicePhoneOptions();
  }

  function renderKpis() {
    $("kpi-total-phones").textContent = state.phones.length;
    $("kpi-eligible-phones").textContent = state.phones.filter((p) => p.flag === "eligible").length;
    $("kpi-answered-phones").textContent = state.phones.filter((p) => p.flag === "answered").length;
    $("kpi-optout-phones").textContent = state.phones.filter((p) => p.flag === "opt-out").length;
    $("kpi-pref-count").textContent = state.preferences.length;
  }

  function renderPhonesTable() {
    const tbody = $("phones-tbody");
    if (!state.phones.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">هیچ شماره‌ای ثبت نشده است.</td></tr>';
      return;
    }
    tbody.innerHTML = state.phones
      .map((p) => {
        const numEsc = escapeHtml(p.number);
        return `
          <tr>
            <td><span class="ltr">${escapeHtml(p.id)}</span></td>
            <td><span class="ltr">${numEsc}</span></td>
            <td>${formatNullable(p.label)}</td>
            <td>${flagBadge(p.flag)}</td>
            <td>${formatDate(p.last_called_at)}</td>
            <td>
              <select class="compact-select js-phone-flag" data-number="${numEsc}">
                <option value="eligible" ${p.flag === "eligible" ? "selected" : ""}>eligible</option>
                <option value="answered" ${p.flag === "answered" ? "selected" : ""}>answered</option>
                <option value="opt-out" ${p.flag === "opt-out" ? "selected" : ""}>opt-out</option>
              </select>
            </td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll(".js-phone-flag").forEach((sel) => {
      sel.addEventListener("change", async (e) => {
        const num = e.target.dataset.number;
        const newFlag = e.target.value;
        try {
          await apiFetch(`/api/phones/${encodeURIComponent(num)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ flag: newFlag }),
          });
          showToast(`وضعیت شماره ${num} به ${newFlag} تغییر یافت.`, "success");
          await loadPhonesTab();
        } catch (err) {
          reportError(err);
          await loadPhonesTab();
        }
      });
    });
  }

  function renderJobsTable() {
    const tbody = $("jobs-tbody");
    if (!state.jobs.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">هنوز اجرایی ثبت نشده است.</td></tr>';
      return;
    }
    tbody.innerHTML = state.jobs
      .map(
        (j) => `
        <tr>
          <td><span class="ltr">${escapeHtml(j.id)}</span></td>
          <td>${formatDate(j.run_at)}</td>
          <td><span class="badge ${j.trigger_type === "scheduled" ? "badge-info" : "badge-neutral"}">${escapeHtml(j.trigger_type)}</span></td>
          <td>${escapeHtml(j.eligible_count)}</td>
          <td>${escapeHtml(j.called_count)}</td>
          <td>${escapeHtml(j.skipped_count)}</td>
          <td>${escapeHtml(j.summary)}</td>
        </tr>`
      )
      .join("");
  }

  function renderPreferencesTable() {
    const tbody = $("prefs-tbody");
    if (!state.preferences.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="empty-cell">هنوز ترجیحی در SQLite ثبت نشده است.</td></tr>';
      return;
    }
    tbody.innerHTML = state.preferences
      .map(
        (row) => `
        <tr>
          <td><span class="ltr">${escapeHtml(row.id)}</span></td>
          <td><span class="ltr">${escapeHtml(row.call_id)}</span></td>
          <td><span class="ltr">${escapeHtml(row.number)}</span></td>
          <td><span class="ltr">${escapeHtml(row.prompt_version)}</span></td>
          <td><span class="badge badge-info">${escapeHtml(row.intent)}</span></td>
          <td>${formatNullable(row.make)}</td>
          <td>${formatNullable(row.body_type)}</td>
          <td>${formatNullable(row.model)}</td>
          <td>${formatNullable(row.budget)}</td>
          <td>${row.complete ? '<span class="badge badge-success">بله</span>' : '<span class="badge badge-warning">خیر</span>'}</td>
          <td>${formatDate(row.created_at)}</td>
        </tr>`
      )
      .join("");
  }

  function renderVoicePhoneOptions() {
    const sel = $("voice-phone-select");
    const prev = sel.value;
    if (!state.phones.length) {
      sel.innerHTML = '<option value="">شماره‌ای موجود نیست</option>';
      return;
    }
    sel.innerHTML = state.phones
      .map(
        (p) =>
          `<option value="${escapeHtml(p.number)}">${escapeHtml(p.number)} (${escapeHtml(p.flag)})${p.label ? " — " + escapeHtml(p.label) : ""}</option>`
      )
      .join("");
    if (prev && state.phones.some((p) => p.number === prev)) {
      sel.value = prev;
    }
  }

  function bindPhonesActions() {
    $("form-add-phone").addEventListener("submit", async (e) => {
      e.preventDefault();
      const number = $("input-phone-number").value.trim();
      const label = $("input-phone-label").value.trim();
      const flag = $("input-phone-flag").value;
      if (!number) return;
      try {
        await apiFetch("/api/phones", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ number, label, flag }),
        });
        $("input-phone-number").value = "";
        $("input-phone-label").value = "";
        showToast(`شماره ${number} با موفقیت اضافه شد.`, "success");
        await loadPhonesTab();
      } catch (err) {
        reportError(err);
      }
    });

    $("btn-run-job").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const promptVersion = $("job-prompt-version").value || null;
      const resBox = $("job-last-result");
      setButtonLoading(btn, true, "در حال اجرای Daily Job...");
      try {
        const res = await apiFetch("/api/jobs/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt_version: promptVersion, trigger_type: "manual" }),
        });
        resBox.style.display = "block";
        resBox.textContent = `اجرا انجام شد: مجاز=${res.eligible_count ?? "—"} | تماس=${res.called_count ?? "—"} | ردشده=${res.skipped_count ?? "—"} — ${res.summary || ""}`;
        showToast("Daily Job با موفقیت اجرا شد.", "success");
        await Promise.all([loadPhonesTab(), loadTraces()]);
      } catch (err) {
        resBox.style.display = "block";
        resBox.textContent = `خطا: ${err.message}`;
        reportError(err);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  // --- TAB 2: Voice Call ---

  function setVoiceControlsEnabled(enabled) {
    $("btn-speech-rec").disabled = !enabled;
    $("btn-audio-rec").disabled = !enabled;
    $("btn-end-call").disabled = !enabled;
    $("input-voice-text").disabled = !enabled;
    $("btn-send-text").disabled = !enabled;
  }

  let ttsAbortController = null;
  let ttsObjectUrl = null;
  const ttsBlobCache = new Map();

  function stopTtsAudio() {
    if (ttsAbortController) {
      ttsAbortController.abort();
      ttsAbortController = null;
    }
    const player = $("tts-audio-player");
    if (player) {
      try {
        player.pause();
        player.removeAttribute("src");
        player.load();
      } catch {
        // ignore audio reset errors
      }
    }
    if (ttsObjectUrl) {
      URL.revokeObjectURL(ttsObjectUrl);
      ttsObjectUrl = null;
    }
  }

  function isCallActive(expectedCallId = null) {
    if (!state.activeCall || state.activeCall.status !== "in_progress") return false;
    if (expectedCallId !== null && state.activeCall.call_id !== expectedCallId) return false;
    return true;
  }

  async function speakText(text) {
    const cleanText = (text || "").trim();
    if (!$("toggle-tts").checked || !cleanText || !isCallActive()) return;
    // Why: Gemini TTS is intentionally used ONLY in the interactive browser call tab.
    stopTtsAudio();
    const player = $("tts-audio-player");
    if (!player) return;

    const expectedCallId = state.activeCall.call_id;
    const controller = new AbortController();
    ttsAbortController = controller;
    try {
      let blob = ttsBlobCache.get(cleanText);
      if (!blob) {
        const resp = await fetch("/api/tts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: cleanText }),
          signal: controller.signal,
        });
        if (!resp.ok) {
          const errData = await resp.json().catch(() => null);
          throw new Error((errData && errData.detail) || `HTTP ${resp.status}`);
        }
        blob = await resp.blob();
        if (ttsBlobCache.size >= 16) {
          const oldestKey = ttsBlobCache.keys().next().value;
          ttsBlobCache.delete(oldestKey);
        }
        ttsBlobCache.set(cleanText, blob);
      }

      // Guard against race conditions where the user ended the call while TTS was fetching.
      if (
        controller.signal.aborted ||
        !$("toggle-tts").checked ||
        !isCallActive(expectedCallId)
      ) {
        return;
      }
      ttsObjectUrl = URL.createObjectURL(blob);
      player.src = ttsObjectUrl;
      player.onended = () => {
        if (ttsObjectUrl) {
          URL.revokeObjectURL(ttsObjectUrl);
          ttsObjectUrl = null;
        }
      };
      await player.play();
    } catch (err) {
      if (err && err.name === "AbortError") return;
      // TTS failures must never break the ongoing call flow.
      showToast(`پخش صوتی Gemini TTS انجام نشد: ${err.message || err}`, "warning", 5000);
    } finally {
      if (ttsAbortController === controller) {
        ttsAbortController = null;
      }
    }
  }

  function renderTranscript(turns) {
    const box = $("voice-transcript");
    if (!turns || !turns.length) {
      box.innerHTML = '<div class="empty-state">هنوز پیامی ردوبدل نشده است.</div>';
      return;
    }
    box.innerHTML = turns
      .map((t) => {
        const role = t.role === "agent" ? "agent" : "user";
        const roleLabel = role === "agent" ? "ایجنت" : "کاربر";
        return `
          <div class="msg-bubble ${role}">
            <div class="msg-meta">
              <strong>${roleLabel}</strong>
              <span class="badge badge-neutral">${escapeHtml(t.source_modality || "text")}</span>
              <span>#${escapeHtml(t.turn_index)}</span>
              <span>${formatDate(t.timestamp)}</span>
            </div>
            <div class="msg-text">${escapeHtml(t.text)}</div>
          </div>`;
      })
      .join("");
    box.scrollTop = box.scrollHeight;
  }

  function renderActiveCallMeta(callObj, gateFlags = []) {
    const strip = $("active-call-meta");
    if (!callObj) {
      strip.style.display = "none";
      return;
    }
    strip.style.display = "flex";
    const statusBadge =
      callObj.status === "refused"
        ? '<span class="badge badge-danger">refused</span>'
        : callObj.status === "completed"
        ? '<span class="badge badge-info">completed</span>'
        : '<span class="badge badge-success">in_progress</span>';
    const flagsHtml = (gateFlags || [])
      .map((f) => `<span class="badge badge-warning">${escapeHtml(f)}</span>`)
      .join("");
    strip.innerHTML = `
      <span class="badge badge-neutral">Call ID: <span class="ltr">${escapeHtml(callObj.call_id || callObj.id)}</span></span>
      <span class="badge badge-neutral">شماره: <span class="ltr">${escapeHtml(callObj.number)}</span></span>
      <span class="badge badge-neutral">پرامپت: <span class="ltr">${escapeHtml(callObj.prompt_version)}</span></span>
      ${statusBadge}
      ${flagsHtml}
    `;
  }

  function buildExplainabilityHtml(trace) {
    const gate = trace.gate || {
      passed: Boolean(trace.gate_passed),
      reasons: trace.gate_reasons || [],
      flags: trace.gate_flags || [],
    };
    const gatePassed = Boolean(gate.passed);
    const gateReasons = Array.isArray(gate.reasons) ? gate.reasons : [];
    const gateFlags = Array.isArray(gate.flags) ? gate.flags : [];
    const intentObj = trace.intent || null;
    const pref = trace.preference_row || null;

    return `
      <div class="kv-grid">
        <div class="kv-item">
          <span class="kv-key">Call ID / شماره</span>
          <span class="kv-val ltr">#${escapeHtml(trace.id)} • ${escapeHtml(trace.number)}</span>
        </div>
        <div class="kv-item">
          <span class="kv-key">نسخه پرامپت / منبع</span>
          <span class="kv-val ltr">${escapeHtml(trace.prompt_version)} • ${escapeHtml(trace.source)}</span>
        </div>
        <div class="kv-item">
          <span class="kv-key">نتیجه Safety Gate</span>
          <span class="kv-val">${gatePassed ? '<span class="badge badge-success">پاس شد</span>' : '<span class="badge badge-danger">رد شد</span>'}</span>
        </div>
        <div class="kv-item">
          <span class="kv-key">درج ردیف در SQLite</span>
          <span class="kv-val">${trace.db_row_written ? '<span class="badge badge-success">نوشته شد</span>' : '<span class="badge badge-warning">نوشته نشد</span>'}</span>
        </div>
      </div>

      <div class="detail-section">
        <h3>عملیات پایگاه داده (DB Decision)</h3>
        <p><strong>اقدام:</strong> <code>${escapeHtml(trace.db_action || "—")}</code></p>
        <p><strong>دلیل:</strong> ${escapeHtml(trace.db_reason || "—")}</p>
        ${
          trace.sql_preview
            ? `<pre class="code-block" dir="ltr">${escapeHtml(trace.sql_preview)}</pre>`
            : '<div class="muted-small">هیچ دستور INSERT در <code>car_preferences</code> اجرا نشد (دلیل در بالا ثبت شده است).</div>'
        }
      </div>

      ${
        pref
          ? `<div class="detail-section">
              <h3>ردیف درج‌شده در <code>car_preferences</code></h3>
              <div class="kv-grid">
                <div class="kv-item"><span class="kv-key">intent</span><span class="kv-val">${formatNullable(pref.intent)}</span></div>
                <div class="kv-item"><span class="kv-key">make</span><span class="kv-val">${formatNullable(pref.make)}</span></div>
                <div class="kv-item"><span class="kv-key">body_type</span><span class="kv-val">${formatNullable(pref.body_type)}</span></div>
                <div class="kv-item"><span class="kv-key">model</span><span class="kv-val">${formatNullable(pref.model)}</span></div>
                <div class="kv-item"><span class="kv-key">budget</span><span class="kv-val">${formatNullable(pref.budget)}</span></div>
                <div class="kv-item"><span class="kv-key">complete</span><span class="kv-val">${pref.complete ? "1 (true)" : "0 (false)"}</span></div>
              </div>
            </div>`
          : ""
      }

      <div class="detail-section">
        <h3>جزئیات Safety Gate</h3>
        ${
          gateFlags.length
            ? `<div>${gateFlags.map((f) => `<span class="badge badge-warning">${escapeHtml(f)}</span>`).join(" ")}</div>`
            : '<span class="muted-small">فلگ هشداری ثبت نشده است.</span>'
        }
        ${
          gateReasons.length
            ? `<ul class="reason-list">${gateReasons.map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>`
            : ""
        }
      </div>

      <div class="detail-section">
        <h3>Intent استخراج‌شده (JSON)</h3>
        <pre class="code-block" dir="ltr">${escapeHtml(intentObj ? JSON.stringify(intentObj, null, 2) : "null (Intent استخراج نشده)")}</pre>
      </div>
    `;
  }

  function setVoiceStatusBar(message) {
    const bar = $("interim-bar");
    if (!message) {
      bar.style.display = "none";
      bar.textContent = "";
      return;
    }
    bar.style.display = "block";
    bar.textContent = message;
  }

  async function sendTurnJson(text, sourceModality = "text") {
    if (!state.activeCall || !text.trim()) return;
    stopTtsAudio();
    const callId = state.activeCall.call_id;
    setVoiceControlsEnabled(false);
    setVoiceStatusBar("در حال ارسال پیام و تولید پاسخ فارسی از Gemini...");
    try {
      const res = await apiFetch(`/api/calls/${callId}/turn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ transcript: text.trim(), source_modality: sourceModality }),
      });
      state.activeCall.transcript = res.transcript || state.activeCall.transcript;
      renderTranscript(state.activeCall.transcript);
      renderActiveCallMeta(state.activeCall, res.gate_flags || []);
      setVoiceStatusBar(null);
      if (res.agent_reply) speakText(res.agent_reply);
      if (res.should_end) {
        showToast("ایجنت پیشنهاد پایان تماس داد. می‌توانید «پایان تماس» را بزنید.", "warning", 5000);
      }
    } catch (err) {
      setVoiceStatusBar(`خطا در دریافت پاسخ: ${err.message}`);
      reportError(err);
    } finally {
      if (state.activeCall && state.activeCall.status === "in_progress") {
        setVoiceControlsEnabled(true);
      }
    }
  }

  async function sendTurnAudio(blob) {
    if (!state.activeCall || !blob || !blob.size) return;
    stopTtsAudio();
    const callId = state.activeCall.call_id;
    const formData = new FormData();
    const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
    formData.append("audio", blob, `turn.${ext}`);
    formData.append("source_modality", "audio_asr");
    setVoiceControlsEnabled(false);
    setVoiceStatusBar("در حال تبدیل صوت به متن و تولید پاسخ فارسی با Gemini...");
    showToast("در حال ارسال صدا برای ترنسکرایب Gemini...", "info");
    try {
      const res = await apiFetch(`/api/calls/${callId}/turn`, {
        method: "POST",
        body: formData,
      });
      state.activeCall.transcript = res.transcript || state.activeCall.transcript;
      renderTranscript(state.activeCall.transcript);
      renderActiveCallMeta(state.activeCall, res.gate_flags || []);
      setVoiceStatusBar(null);
      if (res.agent_reply) speakText(res.agent_reply);
      showToast(`ترنسکرایب شد: «${res.user_transcript || ""}»`, "success");
      if (res.should_end) {
        showToast("ایجنت پیشنهاد پایان تماس داد.", "warning");
      }
    } catch (err) {
      setVoiceStatusBar(`خطا در پردازش صوت: ${err.message}`);
      reportError(err);
    } finally {
      if (state.activeCall && state.activeCall.status === "in_progress") {
        setVoiceControlsEnabled(true);
      }
    }
  }

  function stopSpeechRecognition(keepStatusMessage = false) {
    if (state.speechRecognition) {
      try {
        state.speechRecognition.stop();
      } catch {
        // ignore
      }
    }
    state.isSpeechRecognizing = false;
    $("btn-speech-rec").classList.remove("btn-recording");
    $("speech-rec-label").textContent = "گفتار به متن مرورگر (Web Speech)";
    if (!keepStatusMessage) {
      setVoiceStatusBar(null);
    }
  }

  function toggleSpeechRecognition() {
    if (state.isSpeechRecognizing) {
      stopSpeechRecognition();
      return;
    }
    stopTtsAudio();
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast(
        "مرورگر شما از Web Speech API پشتیبانی نمی‌کند. لطفاً از دکمه «ضبط و ارسال فایل صوتی» یا ورودی متنی استفاده کنید.",
        "warning",
        6000
      );
      return;
    }

    const rec = new SpeechRec();
    rec.lang = $("asr-lang").value || "fa-IR";
    rec.interimResults = true;
    rec.continuous = false;
    state.speechRecognition = rec;
    state.isSpeechRecognizing = true;
    $("btn-speech-rec").classList.add("btn-recording");
    $("speech-rec-label").textContent = "در حال شنیدن... (برای توقف بزنید)";
    $("interim-bar").style.display = "block";
    $("interim-bar").textContent = "منتظر صحبت شما...";

    let finalTranscript = "";
    let lastErrorMessage = "";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const piece = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += piece + " ";
        } else {
          interim += piece;
        }
      }
      setVoiceStatusBar(finalTranscript || interim || "در حال پردازش گفتار...");
    };

    rec.onerror = (event) => {
      if (event.error === "network") {
        lastErrorMessage =
          "تشخیص گفتار زنده مرورگر به سرویس گوگل متصل نشد (network). لطفاً از دکمه «ضبط و ارسال فایل صوتی (Gemini ASR)» یا ورودی متنی استفاده کنید.";
      } else if (event.error === "no-speech") {
        lastErrorMessage = "صدایی دریافت نشد. دوباره صحبت کنید یا از ضبط فایل صوتی استفاده کنید.";
      } else if (event.error === "not-allowed") {
        lastErrorMessage = "دسترسی میکروفون رد شد. لطفاً اجازه میکروفون را در مرورگر فعال کنید.";
      } else {
        lastErrorMessage = `خطای تشخیص گفتار مرورگر: ${event.error}. از ضبط فایل صوتی استفاده کنید.`;
      }
      setVoiceStatusBar(lastErrorMessage);
      stopSpeechRecognition(true);
      showToast(lastErrorMessage, "error", 6500);
    };

    rec.onend = async () => {
      stopSpeechRecognition(Boolean(lastErrorMessage));
      const cleaned = finalTranscript.trim();
      if (cleaned) {
        await sendTurnJson(cleaned, "audio_asr");
      }
    };

    try {
      rec.start();
    } catch (err) {
      stopSpeechRecognition();
      reportError(err);
    }
  }

  async function toggleAudioRecorder() {
    if (state.isAudioRecording) {
      if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
        state.mediaRecorder.stop();
      }
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
      showToast("مرورگر شما اجازه ضبط صوت (MediaRecorder) ندارد.", "error");
      return;
    }
    try {
      stopTtsAudio();
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.mediaStream = stream;
      state.recordedChunks = [];
      const preferredTypes = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg", "audio/mp4"];
      const mimeType = preferredTypes.find((t) => MediaRecorder.isTypeSupported(t)) || "";
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      state.mediaRecorder = recorder;
      state.isAudioRecording = true;
      $("btn-audio-rec").classList.add("btn-recording");
      $("audio-rec-label").textContent = "در حال ضبط... (برای ارسال دوباره بزنید)";

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) state.recordedChunks.push(ev.data);
      };

      recorder.onstop = async () => {
        state.isAudioRecording = false;
        $("btn-audio-rec").classList.remove("btn-recording");
        $("audio-rec-label").textContent = "ضبط و ارسال فایل صوتی (Gemini ASR)";
        if (state.mediaStream) {
          state.mediaStream.getTracks().forEach((track) => track.stop());
          state.mediaStream = null;
        }
        const blobType = recorder.mimeType || "audio/webm";
        const blob = new Blob(state.recordedChunks, { type: blobType });
        state.recordedChunks = [];
        if (blob.size > 0) {
          await sendTurnAudio(blob);
        }
      };

      recorder.start();
    } catch (err) {
      state.isAudioRecording = false;
      $("btn-audio-rec").classList.remove("btn-recording");
      $("audio-rec-label").textContent = "ضبط و ارسال فایل صوتی (Gemini ASR)";
      showToast(`خطا در دسترسی به میکروفون: ${err.message}`, "error");
    }
  }

  function bindVoiceActions() {
    $("toggle-tts").addEventListener("change", () => {
      if (!$("toggle-tts").checked) {
        stopTtsAudio();
      }
    });

    $("btn-start-call").addEventListener("click", async (e) => {
      stopTtsAudio();
      const btn = e.currentTarget;
      const manual = $("voice-manual-phone").value.trim();
      const number = manual || $("voice-phone-select").value;
      const promptVersion = $("voice-prompt-version").value || null;
      if (!number) {
        showToast("لطفاً یک شماره انتخاب یا وارد کنید.", "warning");
        return;
      }

      $("voice-final-result").style.display = "none";
      setButtonLoading(btn, true, "در حال شروع...");
      try {
        const res = await apiFetch("/api/calls/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            number,
            prompt_version: promptVersion,
            source: "interactive",
          }),
        });
        const callId = res.call_id ?? res.id;
        state.activeCall = {
          call_id: callId,
          number: res.number || number,
          prompt_version: res.prompt_version || promptVersion,
          status: res.status || "in_progress",
          transcript: Array.isArray(res.transcript) ? res.transcript : [],
        };

        // Handle start_call opening message shapes gracefully
        if (!state.activeCall.transcript.length && res.agent_greeting) {
          state.activeCall.transcript.push({
            turn_index: 0,
            role: "agent",
            text: res.agent_greeting,
            source_modality: "text",
            timestamp: new Date().toISOString(),
          });
        }

        renderActiveCallMeta(state.activeCall, res.gate_flags || res.gate?.flags || []);
        renderTranscript(state.activeCall.transcript);

        const badge = $("call-status-badge");
        if (res.status === "refused" || res.allowed === false) {
          badge.className = "badge badge-danger";
          badge.textContent = "رد شده توسط Safety Gate";
          setVoiceControlsEnabled(false);
          const reasons = res.gate_reasons || res.gate?.reasons || [res.reason || "تماس مجاز نیست."];
          $("voice-final-result").style.display = "block";
          $("voice-final-body").innerHTML = `
            <div class="alert-banner alert-danger">
              تماس با شماره <span class="ltr">${escapeHtml(number)}</span> توسط Safety Gate رد شد و هیچ ردیفی درج نشد.
              <ul class="reason-list">${reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>
            </div>`;
          state.lastFinalizedCallId = callId;
          showToast("تماس توسط Safety Gate رد شد.", "warning", 5000);
          await loadTraces();
        } else {
          badge.className = "badge badge-success";
          badge.textContent = `تماس فعال (#${callId})`;
          setVoiceControlsEnabled(true);
          const greeting =
            res.agent_greeting ||
            res.agent_reply ||
            (state.activeCall.transcript[0] && state.activeCall.transcript[0].text) ||
            "";
          if (greeting) speakText(greeting);
          showToast(`تماس #${callId} آغاز شد.`, "success");
        }
      } catch (err) {
        reportError(err);
      } finally {
        setButtonLoading(btn, false);
      }
    });

    $("btn-speech-rec").addEventListener("click", toggleSpeechRecognition);
    $("btn-audio-rec").addEventListener("click", toggleAudioRecorder);

    $("form-voice-text").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("input-voice-text");
      const text = input.value.trim();
      if (!text) return;
      input.value = "";
      await sendTurnJson(text, "text");
    });

    $("btn-end-call").addEventListener("click", async (e) => {
      if (!state.activeCall) return;
      stopSpeechRecognition();
      stopTtsAudio();
      const callId = state.activeCall.call_id;
      // Immediately flip status locally so no in-flight TTS response can start playing.
      state.activeCall.status = "ending";
      const btn = e.currentTarget;
      setVoiceControlsEnabled(false);
      setButtonLoading(btn, true, "در حال استخراج Intent...");
      let endedOk = false;
      try {
        const trace = await apiFetch(`/api/calls/${callId}/end`, { method: "POST" });
        endedOk = true;
        state.activeCall.status = trace.status || "completed";
        state.activeCall.transcript = trace.transcript || state.activeCall.transcript;
        state.lastFinalizedCallId = trace.id || callId;
        renderTranscript(state.activeCall.transcript);
        renderActiveCallMeta(state.activeCall, trace.gate?.flags || []);
        $("call-status-badge").className = "badge badge-info";
        $("call-status-badge").textContent = `پایان‌یافته (#${callId})`;
        $("voice-final-result").style.display = "block";
        $("voice-final-body").innerHTML = buildExplainabilityHtml(trace);
        showToast("تماس پایان یافت و Intent استخراج شد.", "success");
        await Promise.all([loadPhonesTab(), loadTraces()]);
      } catch (err) {
        state.activeCall.status = "in_progress";
        setVoiceControlsEnabled(true);
        reportError(err);
      } finally {
        setButtonLoading(btn, false);
        if (endedOk) {
          $("btn-end-call").disabled = true;
        }
      }
    });

    $("btn-open-call-trace").addEventListener("click", async () => {
      switchTab("traces");
      await loadTraces();
      if (state.lastFinalizedCallId) {
        await selectTrace(state.lastFinalizedCallId);
      }
    });
  }

  // --- TAB 3: Traces & Explainability ---

  async function loadTraces() {
    const source = $("trace-filter-source").value;
    const limit = $("trace-filter-limit").value || "50";
    const qs = new URLSearchParams({ limit });
    if (source) qs.set("source", source);
    const list = await apiFetch(`/api/calls?${qs.toString()}`);
    state.calls = Array.isArray(list) ? list : [];
    renderTracesList();
    if (state.selectedCallId && state.calls.some((c) => c.id === state.selectedCallId)) {
      await selectTrace(state.selectedCallId);
    } else if (state.calls.length && !state.selectedCallId) {
      await selectTrace(state.calls[0].id);
    } else if (!state.calls.length) {
      $("trace-detail").innerHTML = '<div class="empty-state">هیچ تماسی با این فیلتر پیدا نشد.</div>';
    }
  }

  function renderTracesList() {
    const container = $("traces-list");
    if (!state.calls.length) {
      container.innerHTML = '<div class="empty-state">هنوز تماسی ثبت نشده است.</div>';
      return;
    }
    container.innerHTML = state.calls
      .map((c) => {
        const active = c.id === state.selectedCallId ? "active" : "";
        const gatePassed =
          c.gate && typeof c.gate.passed === "boolean"
            ? c.gate.passed
            : Boolean(c.gate_passed);
        return `
          <div class="trace-item ${active}" data-id="${escapeHtml(c.id)}">
            <div class="trace-item-top">
              <strong class="ltr">#${escapeHtml(c.id)} • ${escapeHtml(c.number)}</strong>
              <span class="muted-small ltr">${escapeHtml(c.prompt_version)}</span>
            </div>
            <div class="trace-item-badges">
              <span class="badge badge-neutral">${escapeHtml(c.source)}${c.eval_case_id ? `:${escapeHtml(c.eval_case_id)}` : ""}</span>
              <span class="badge ${gatePassed ? "badge-success" : "badge-danger"}">${gatePassed ? "gate: pass" : "gate: fail"}</span>
              <span class="badge ${c.db_row_written ? "badge-info" : "badge-warning"}">${c.db_row_written ? "DB ✓" : "no-write"}</span>
            </div>
            <span class="muted-small">${formatDate(c.started_at)}</span>
          </div>`;
      })
      .join("");

    container.querySelectorAll(".trace-item").forEach((el) => {
      el.addEventListener("click", () => {
        selectTrace(Number(el.dataset.id)).catch(reportError);
      });
    });
  }

  async function selectTrace(callId) {
    state.selectedCallId = callId;
    document.querySelectorAll(".trace-item").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.id) === callId);
    });
    const detail = $("trace-detail");
    detail.innerHTML = '<div class="empty-state">در حال بارگذاری جزئیات...</div>';
    const trace = await apiFetch(`/api/calls/${callId}`);
    const turns = Array.isArray(trace.transcript) ? trace.transcript : [];
    const transcriptHtml = turns.length
      ? turns
          .map(
            (t) => `
          <div class="msg-bubble ${t.role === "agent" ? "agent" : "user"}">
            <div class="msg-meta">
              <strong>${t.role === "agent" ? "ایجنت" : "کاربر"}</strong>
              <span class="badge badge-neutral">${escapeHtml(t.source_modality || "text")}</span>
              <span>#${escapeHtml(t.turn_index)}</span>
            </div>
            <div class="msg-text">${escapeHtml(t.text)}</div>
          </div>`
          )
          .join("")
      : '<div class="muted-small">ترنسکریپتی ثبت نشده است.</div>';

    detail.innerHTML = `
      ${buildExplainabilityHtml(trace)}
      <div class="detail-section">
        <h3>ترنسکریپت کامل مکالمه (${turns.length} نوبت)</h3>
        <div class="transcript-box">${transcriptHtml}</div>
      </div>
    `;
  }

  function bindTracesActions() {
    $("trace-filter-source").addEventListener("change", () => loadTraces().catch(reportError));
    $("trace-filter-limit").addEventListener("change", () => loadTraces().catch(reportError));
    $("btn-refresh-traces").addEventListener("click", () => loadTraces().catch(reportError));
  }

  // --- TAB 4: Eval & Prompt Comparison ---

  async function loadEvalsTab() {
    const [cases, runs] = await Promise.all([
      apiFetch("/api/evals/cases"),
      apiFetch("/api/evals/runs"),
    ]);
    state.evalCases = Array.isArray(cases) ? cases : [];
    state.evalRuns = Array.isArray(runs) ? runs : [];
    renderEvalCases();
    renderEvalRunsTable();
  }

  function renderEvalCases() {
    const grid = $("eval-cases-grid");
    if (!state.evalCases.length) {
      grid.innerHTML = '<div class="empty-state">کیس Eval تعریف نشده است.</div>';
      return;
    }
    const selectedVersion = $("eval-run-version").value;
    grid.innerHTML = state.evalCases
      .map((c) => {
        const latestRun = state.evalRuns.find(
          (r) => r.case_id === c.case_id && (!selectedVersion || r.prompt_version === selectedVersion)
        );
        let statusBadge = '<span class="badge badge-neutral">اجرا نشده</span>';
        let extra = "";
        if (latestRun) {
          statusBadge = latestRun.passed
            ? '<span class="badge badge-success">PASS</span>'
            : '<span class="badge badge-danger">FAIL</span>';
          extra = `
            <div class="muted-small">
              پرامپت: <span class="ltr">${escapeHtml(latestRun.prompt_version)}</span>
              ${latestRun.failure_reason ? `<br/>خطا: ${escapeHtml(latestRun.failure_reason)}` : ""}
            </div>
            ${
              latestRun.call_id
                ? `<button type="button" class="btn btn-ghost js-open-eval-trace" data-call-id="${escapeHtml(latestRun.call_id)}">مشاهده Trace #${escapeHtml(latestRun.call_id)}</button>`
                : ""
            }
          `;
        }
        return `
          <div class="case-card">
            <div class="case-card-top">
              <strong class="ltr">${escapeHtml(c.case_id)}</strong>
              ${statusBadge}
            </div>
            <div><strong>${escapeHtml(c.title || c.case_id)}</strong></div>
            <p class="case-desc">${escapeHtml(c.description || "")}</p>
            ${extra}
          </div>`;
      })
      .join("");

    grid.querySelectorAll(".js-open-eval-trace").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const cid = Number(btn.dataset.callId);
        switchTab("traces");
        await loadTraces();
        await selectTrace(cid);
      });
    });
  }

  function renderEvalRunsTable() {
    const tbody = $("eval-runs-tbody");
    if (!state.evalRuns.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">هنوز اجرایی در eval_runs ثبت نشده است.</td></tr>';
      return;
    }
    tbody.innerHTML = state.evalRuns
      .slice(0, 60)
      .map(
        (r) => `
        <tr>
          <td><span class="ltr">${escapeHtml(r.run_group_id)}</span></td>
          <td><span class="ltr">${escapeHtml(r.prompt_version)}</span></td>
          <td><span class="ltr">${escapeHtml(r.case_id)}</span></td>
          <td>${r.passed ? '<span class="badge badge-success">pass</span>' : '<span class="badge badge-danger">fail</span>'}</td>
          <td>${formatNullable(r.failure_reason)}</td>
          <td>${r.call_id ? `<button type="button" class="btn btn-ghost js-jump-trace" data-call-id="${escapeHtml(r.call_id)}">#${escapeHtml(r.call_id)}</button>` : "—"}</td>
          <td>${formatDate(r.executed_at)}</td>
        </tr>`
      )
      .join("");

    tbody.querySelectorAll(".js-jump-trace").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const cid = Number(btn.dataset.callId);
        switchTab("traces");
        await loadTraces();
        await selectTrace(cid);
      });
    });
  }

  function renderDiff(diffText) {
    const viewer = $("prompt-diff-viewer");
    if (!diffText || !diffText.trim()) {
      viewer.innerHTML = '<div class="diff-empty">تفاوتی بین این دو نسخه وجود ندارد.</div>';
      return;
    }
    const lines = diffText.split(/\r?\n/);
    viewer.innerHTML = lines
      .map((line) => {
        let cls = "diff-line";
        if (line.startsWith("+++") || line.startsWith("---")) cls += " diff-meta";
        else if (line.startsWith("@@")) cls += " diff-hunk";
        else if (line.startsWith("+")) cls += " diff-add";
        else if (line.startsWith("-")) cls += " diff-del";
        return `<div class="${cls}">${escapeHtml(line)}</div>`;
      })
      .join("");
  }

  async function runComparePrompts() {
    const baseline = $("compare-baseline").value;
    const candidate = $("compare-candidate").value;
    if (!baseline || !candidate) return;
    try {
      const res = await apiFetch(
        `/api/evals/compare?baseline=${encodeURIComponent(baseline)}&candidate=${encodeURIComponent(candidate)}`
      );
      const summary = res.summary || {};
      $("compare-summary").innerHTML = `
        <span class="badge badge-success">fixed: ${escapeHtml(summary.fixed ?? 0)}</span>
        <span class="badge badge-danger">broke: ${escapeHtml(summary.broke ?? 0)}</span>
        <span class="badge badge-info">pass_unchanged: ${escapeHtml(summary.pass_unchanged ?? 0)}</span>
        <span class="badge badge-warning">fail_unchanged: ${escapeHtml(summary.fail_unchanged ?? 0)}</span>
      `;
      const cells = Array.isArray(res.cells) ? res.cells : [];
      const tbody = $("compare-matrix-tbody");
      if (!cells.length) {
        tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">هنوز نتیجه Eval برای مقایسه وجود ندارد.</td></tr>';
      } else {
        tbody.innerHTML = cells
          .map((cell) => {
            const bBadge =
              cell.baseline_passed === null || cell.baseline_passed === undefined
                ? '<span class="badge badge-neutral">اجرا نشده</span>'
                : cell.baseline_passed
                ? '<span class="badge badge-success">pass</span>'
                : '<span class="badge badge-danger">fail</span>';
            const cBadge = cell.candidate_passed
              ? '<span class="badge badge-success">pass</span>'
              : '<span class="badge badge-danger">fail</span>';
            return `
              <tr>
                <td><strong class="ltr">${escapeHtml(cell.case_id)}</strong></td>
                <td>${bBadge}</td>
                <td>${formatNullable(cell.baseline_reason)}</td>
                <td>${cBadge}</td>
                <td>${formatNullable(cell.candidate_reason)}</td>
                <td>${regressionBadge(cell.status)}</td>
              </tr>`;
          })
          .join("");
      }
      renderDiff(res.prompt_diff || "");
    } catch (err) {
      reportError(err);
    }
  }

  function bindEvalActions() {
    $("eval-run-version").addEventListener("change", () => renderEvalCases());

    $("btn-run-eval").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const version = $("eval-run-version").value;
      if (!version) return;
      setButtonLoading(btn, true, `در حال اجرای Eval (${version})...`);
      showToast(`اجرای Eval Suite برای ${version} آغاز شد (ممکن است چند ثانیه طول بکشد)...`, "info");
      try {
        const res = await apiFetch("/api/evals/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt_version: version, use_live_gemini: true }),
        });
        showToast(
          `Eval نسخه ${version} پایان یافت: ${res.passed_count ?? "?"}/${res.total_cases ?? 4} قبول شد.`,
          "success"
        );
        await Promise.all([loadEvalsTab(), loadTraces(), runComparePrompts()]);
      } catch (err) {
        reportError(err);
      } finally {
        setButtonLoading(btn, false);
      }
    });

    $("btn-compare-prompts").addEventListener("click", runComparePrompts);

    $("btn-load-prompt").addEventListener("click", async () => {
      const v = $("viewer-prompt-version").value;
      if (!v) return;
      try {
        const p = await apiFetch(`/api/prompts/${encodeURIComponent(v)}`);
        $("prompt-content-viewer").textContent = p.content || "";
      } catch (err) {
        reportError(err);
      }
    });
  }

  // --- Bootstrap ---

  async function refreshAll() {
    await loadHealth();
    try {
      await loadPromptVersions();
    } catch (err) {
      reportError(err);
    }
    try {
      await loadPhonesTab();
    } catch (err) {
      reportError(err);
    }
  }

  async function init() {
    initTheme();
    initTabs();
    bindPhonesActions();
    bindVoiceActions();
    bindTracesActions();
    bindEvalActions();

    $("btn-refresh-all").addEventListener("click", () => {
      refreshAll().then(() => showToast("داده‌ها به‌روزرسانی شدند.", "success"));
    });

    await refreshAll();
    // Preload compare diff silently if versions exist
    if (state.promptVersions.length >= 2) {
      await loadEvalsTab().catch(() => {});
      await runComparePrompts().catch(() => {});
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
