/* UI проверки журналов: список, фото, редактируемая таблица, пересчёт. */
(function () {
  "use strict";

  const state = {
    journals: [],
    currentId: null,
    grid: null,
    zoom: 1,
    pollTimer: null,
    env: null,
    envOpen: false,
    envTimer: null,
    probe: null,
    probeBusy: false,
    photoOpen: false,
    photoUrl: null,
    fullscreen: false,
    recogTimer: null,
    recogStart: null,
    recogProgress: null,
    gridAbort: null,
  };

  const RECOG_POLL_MS = 1000;
  const STAGE_PERCENT = {
    queued: 5,
    prepare: 15,
    ocr: 35,
    ensemble: 35,
    retry: 45,
    merge: 80,
    save: 90,
    done: 100,
    error: 100,
  };

  const $ = (sel) => document.querySelector(sel);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };

  const STATUS_LABELS = {
    uploaded: "загружен",
    processing: "распознаётся…",
    recognized: "распознан",
    failed: "ошибка",
  };
  const RESULT_STATUS = {
    ok: "ok",
    no_final: "нет итоговых",
    no_regular: "нет обычных",
    no_data: "нет оценок",
    credit_only: "только зачёт",
  };
  const REG_FIELDS = [
    ["reg2", "2"], ["reg3", "3"], ["reg4", "4"], ["reg5", "5"], ["reg_nb", "нб"],
  ];
  const FIN_FIELDS = [
    ["fin2", "2"], ["fin3", "3"], ["fin4", "4"], ["fin5", "5"],
  ];

  // ---------------------------------------------------------------- utils
  function toast(message, isError) {
    const t = $("#toast");
    t.textContent = message;
    t.className = "toast" + (isError ? " error" : "");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.add("hidden"), 3200);
  }

  function withApiKey(options) {
    const opts = Object.assign({}, options || {});
    const headers = new Headers(opts.headers || {});
    const key = localStorage.getItem("sj_api_key");
    if (key) headers.set("X-API-Key", key);
    opts.headers = headers;
    return opts;
  }

  async function api(path, options) {
    let res = await fetch(path, withApiKey(options));
    if (res.status === 401 && !options?.skipKeyPrompt) {
      const entered = window.prompt("API защищён ключом. Введите API-ключ:");
      if (entered && entered.trim()) {
        localStorage.setItem("sj_api_key", entered.trim());
        res = await fetch(path, withApiKey(options));
      }
    }
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = data.detail || detail;
      } catch (e) { /* ignore */ }
      throw new Error(detail);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  }

  // ------------------------------------------------------- environment status
  const ENV_POLL_MS = { ready: 30000, degraded: 15000, pending: 4000, error: 8000 };
  const ENV_ICONS = { ok: "✓", warn: "!", pending: "…", error: "✕", skipped: "•" };

  async function refreshEnv() {
    clearTimeout(state.envTimer);
    let status;
    try {
      status = await api("/api/status");
    } catch (e) {
      status = {
        status: "error",
        ready: false,
        summary: "Не удалось проверить окружение: " + e.message,
        checked_at: new Date().toISOString(),
        checks: [],
      };
    }
    state.env = status;
    renderEnv(status);
    const delay = ENV_POLL_MS[status.status] || 10000;
    state.envTimer = setTimeout(refreshEnv, delay);
  }

  function renderEnv(status) {
    const bar = $("#env-bar");
    bar.dataset.status = status.status || "error";
    $("#env-summary").textContent = status.summary || "";
    const meta = [];
    if (status.ocr_backend) meta.push("OCR: " + status.ocr_backend);
    if (status.models && status.models.length) {
      meta.push(status.models.join(" + "));
    } else if (status.model) {
      meta.push(status.model);
    }
    if (status.checked_at) {
      meta.push("проверено " + new Date(status.checked_at).toLocaleTimeString("ru-RU"));
    }
    $("#env-meta").textContent = meta.join(" · ");

    const ul = $("#env-checks");
    ul.innerHTML = "";
    (status.checks || []).forEach((c) => {
      const li = el("li", "env-check " + c.status);
      li.appendChild(el("span", "env-check-icon", ENV_ICONS[c.status] || "•"));
      const body = el("div", "env-check-body");
      body.appendChild(el("span", "env-check-title", c.title));
      body.appendChild(el("span", "env-check-detail", c.detail || ""));
      if (c.hint) body.appendChild(el("span", "env-check-hint", c.hint));
      li.appendChild(body);
      ul.appendChild(li);
    });
    if (state.probe) {
      const p = state.probe;
      const head = el("li", "env-check " + (p.status || "pending"));
      head.appendChild(el("span", "env-check-icon", ENV_ICONS[p.status] || "•"));
      const hbody = el("div", "env-check-body");
      hbody.appendChild(el("span", "env-check-title", "Активная проверка провайдеров"));
      hbody.appendChild(el("span", "env-check-detail", p.summary || ""));
      head.appendChild(hbody);
      ul.appendChild(head);
      (p.results || []).forEach((r) => {
        const li = el("li", "env-check " + (r.status || "pending"));
        li.appendChild(el("span", "env-check-icon", ENV_ICONS[r.status] || "•"));
        const body = el("div", "env-check-body");
        body.appendChild(el("span", "env-check-title", "Провайдер: " + (r.label || r.model || r.name)));
        body.appendChild(el("span", "env-check-detail", r.detail || ""));
        if (r.hint) body.appendChild(el("span", "env-check-hint", r.hint));
        li.appendChild(body);
        ul.appendChild(li);
      });
    }
    ul.classList.toggle("hidden", !state.envOpen);
    $("#env-toggle").textContent = state.envOpen ? "Скрыть" : "Подробнее";
  }

  async function probeProviders() {
    const btn = $("#env-probe");
    if (state.probeBusy) return;
    state.probeBusy = true;
    btn.disabled = true;
    btn.textContent = "Проверка…";
    try {
      const res = await api("/api/status/probe", { method: "POST" });
      state.probe = res;
      state.envOpen = true;
      renderEnv(state.env || { checks: [] });
      toast(res.summary || "Проверка завершена", res.status === "error");
    } catch (e) {
      toast("Не удалось проверить провайдеров: " + e.message, true);
    } finally {
      state.probeBusy = false;
      btn.disabled = false;
      btn.textContent = "Проверить провайдеров";
    }
  }

  function toggleEnv() {
    state.envOpen = !state.envOpen;
    if (state.env) renderEnv(state.env);
  }

  // ------------------------------------------------------------- journals
  async function loadJournals(selectId) {
    try {
      state.journals = await api("/api/journals");
    } catch (e) {
      toast("Не удалось загрузить список журналов: " + e.message, true);
      return;
    }
    renderJournals();
    if (selectId) {
      await selectJournal(selectId);
    } else if (state.currentId && state.journals.some((j) => j.id === state.currentId)) {
      // статус мог измениться — просто обновим список
    }
  }

  function renderJournals() {
    const list = $("#journal-list");
    list.innerHTML = "";
    if (!state.journals.length) {
      list.appendChild(el("li", "muted", "Пока нет журналов. Загрузите фото или демо-эталон."));
      return;
    }
    for (const j of state.journals) {
      const li = el("li", "journal-item" + (j.id === state.currentId ? " active" : ""));
      const head = el("div", "j-head");
      head.appendChild(el("div", "j-title", j.title || "Без названия"));
      const delBtn = el("button", "journal-del", "✕");
      delBtn.type = "button";
      delBtn.title = "Удалить журнал";
      delBtn.setAttribute("aria-label", `Удалить журнал «${j.title || "Без названия"}»`);
      delBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        deleteJournal(j);
      });
      head.appendChild(delBtn);
      li.appendChild(head);
      const meta = el("div", "j-meta");
      meta.appendChild(el("span", "", j.group || "—"));
      meta.appendChild(el("span", "badge status " + j.status, STATUS_LABELS[j.status] || j.status));
      li.appendChild(meta);
      li.addEventListener("click", () => selectJournal(j.id));
      list.appendChild(li);
    }
  }

  async function deleteJournal(j) {
    const title = j.title || "Без названия";
    if (!window.confirm(
      `Удалить журнал «${title}»? Его колонки, оценки, итоги и фото будут удалены без возможности восстановления.`
    )) return;
    try {
      const res = await api(`/api/journals/${j.id}`, { method: "DELETE" });
      toast(`Журнал удалён: ${res.title || title}`);
      if (state.currentId === j.id) {
        state.currentId = null;
        state.grid = null;
        clearTimeout(state.pollTimer);
        stopRecogPolling();
        showRecogProgress(null);
        $("#workspace").classList.add("hidden");
        $("#empty-state").classList.remove("hidden");
      }
      await loadJournals();
    } catch (e) {
      toast("Не удалось удалить журнал: " + e.message, true);
    }
  }

  async function selectJournal(id) {
    state.currentId = id;
    renderJournals();
    await loadGrid();
  }

  // ----------------------------------------------------------------- grid
  async function loadGrid() {
    const id = state.currentId;
    if (!id) return;
    if (state.gridAbort) state.gridAbort.abort();
    const controller = new AbortController();
    state.gridAbort = controller;
    let grid;
    try {
      grid = await api(`/api/journals/${id}/grid`, { signal: controller.signal });
    } catch (e) {
      if (controller.signal.aborted || (e && e.name === "AbortError")) return;
      if (state.currentId !== id) return;
      toast("Не удалось загрузить таблицу: " + e.message, true);
      return;
    }
    // Быстрое переключение журналов: устаревший ответ не должен перерисовать чужую таблицу.
    if (controller.signal.aborted || state.currentId !== id) return;
    state.grid = grid;
    renderWorkspace(grid);
    schedulePoll(grid.journal.status);
  }

  function schedulePoll(status) {
    clearTimeout(state.pollTimer);
    if (status === "processing") {
      state.pollTimer = setTimeout(async () => {
        await loadGrid();
        await loadJournals();
      }, 2000);
    }
  }

  // ------------------------------------------------------- recognition progress
  function fmtElapsed(sec) {
    const total = Math.max(0, Math.floor(sec));
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function showRecogProgress(progress, forceStart) {
    const box = $("#recog-progress");
    if (!progress && !forceStart) {
      state.recogProgress = null;
      box.classList.add("hidden");
      return;
    }
    const p = progress || {};
    state.recogProgress = progress || state.recogProgress;
    if (forceStart && !state.recogStart) state.recogStart = Date.now();
    box.classList.remove("hidden");
    // Этапы ожидания ответа модели не имеют измеримого процента — бар «бесконечный».
    box.classList.toggle("indeterminate", p.stage === "ocr" || p.stage === "ensemble");
    $("#recog-stage").textContent = p.label || "Распознавание…";
    const elapsed = p.elapsed_seconds != null
      ? p.elapsed_seconds
      : (Date.now() - (state.recogStart || Date.now())) / 1000;
    $("#recog-time").textContent = "прошло " + fmtElapsed(elapsed);
    $("#recog-detail").textContent = p.detail || "";
    const pct = STAGE_PERCENT[p.stage] != null ? STAGE_PERCENT[p.stage] : 5;
    $("#recog-bar-fill").style.width = pct + "%";
  }

  function stopRecogPolling() {
    clearTimeout(state.recogTimer);
    state.recogTimer = null;
    state.recogStart = null;
    state.recogProgress = null;
  }

  function setRecognizeBusy(busy) {
    const btn = $("#btn-recognize");
    if (!btn) return;
    btn.disabled = !!busy;
    btn.textContent = busy ? "Распознаём…" : "Распознать";
  }

  async function afterRecognitionFinished(errorMessage) {
    stopRecogPolling();
    showRecogProgress(null);
    setRecognizeBusy(false);
    await loadJournals();
    if (state.currentId) await loadGrid();
    if (errorMessage) {
      toast("Ошибка распознавания: " + errorMessage, true);
      return;
    }
    const discrepancies = (state.grid && state.grid.discrepancy_count) || 0;
    toast(discrepancies
      ? `Проверочная модель насчитала другие количества оценок (расхождений: ${discrepancies}) — поля подсвечены оранжевым, под числом показано её значение. Правка поля снимает расхождение.`
      : "Распознавание завершено");
  }

  function startRecogPolling() {
    clearTimeout(state.recogTimer);
    if (!state.recogStart) state.recogStart = Date.now();
    showRecogProgress(state.recogProgress, true);
    const tick = async () => {
      if (!state.currentId) {
        state.recogTimer = null;
        return;
      }
      let finished = false;
      let errorMessage = null;
      try {
        const res = await api(`/api/journals/${state.currentId}/progress`);
        const p = res.progress;
        if (p) {
          showRecogProgress(p, true);
          if (p.active === false) {
            finished = true;
            errorMessage = p.error || (p.stage === "error" ? p.detail : null);
          }
        }
      } catch (e) {
        if (e && e.message && e.message.includes("не найден")) {
          stopRecogPolling();
          setRecognizeBusy(false);
          showRecogProgress(null);
          return;
        }
        /* временная ошибка сети — продолжаем поллинг */
      }
      if (finished) {
        await afterRecognitionFinished(errorMessage);
        return;
      }
      state.recogTimer = setTimeout(tick, RECOG_POLL_MS);
    };
    state.recogTimer = setTimeout(tick, RECOG_POLL_MS);
  }

  function renderWorkspace(grid) {
    $("#empty-state").classList.add("hidden");
    $("#workspace").classList.remove("hidden");
    $("#table-pane").classList.remove("hidden");

    const j = grid.journal;
    $("#journal-title").textContent = j.title || "Журнал";
    $("#journal-group").textContent = j.group || "—";
    const st = $("#journal-status");
    st.textContent = STATUS_LABELS[j.status] || j.status;
    st.className = "badge status " + j.status;

    // Прогресс распознавания: показываем при распознавании в процессе.
    if (j.status === "processing") {
      if (!state.recogStart && j.progress && j.progress.started_at) {
        state.recogStart = j.progress.started_at * 1000;
      }
      showRecogProgress(j.progress, true);
      setRecognizeBusy(true);
      if (!state.recogTimer) startRecogPolling();
    } else {
      if (state.recogTimer) stopRecogPolling();
      showRecogProgress(null);
      setRecognizeBusy(false);
    }

    $("#journal-progress").textContent = grid.students.length
      ? `${grid.students.length} студентов · счётчики оценок` +
        (grid.discrepancy_count ? ` · расхождений с проверочной моделью: ${grid.discrepancy_count}` : "")
      : "Данных распознавания пока нет";

    // фото (открывается в модальном окне по кнопке «Фото журнала» и по иконке в панели таблицы)
    const hasPhoto = j.has_photo !== undefined ? !!j.has_photo : !!j.photo_path;
    state.photoUrl = hasPhoto ? `/api/journals/${j.id}/photo` : null;
    ["#btn-photo", "#btn-photo-pane"].forEach((sel) => {
      const btn = $(sel);
      btn.disabled = !hasPhoto;
      btn.title = hasPhoto ? "Показать журнал (фото)" : "У этого журнала нет доступного фото";
    });
    syncPhoto();
    applyZoom();

    // предупреждения
    const warnBox = $("#warnings");
    warnBox.innerHTML = "";
    if (grid.warnings && grid.warnings.length) {
      const ul = document.createElement("ul");
      grid.warnings.forEach((w) => ul.appendChild(el("li", "", w)));
      warnBox.appendChild(ul);
      warnBox.classList.remove("hidden");
    } else {
      warnBox.classList.add("hidden");
    }

    // экспорт
    $("#export-json").href = `/api/journals/${j.id}/report?format=json`;
    $("#export-csv").href = `/api/journals/${j.id}/report?format=csv`;
    $("#export-xlsx").href = `/api/journals/${j.id}/report?format=xlsx`;

    renderTable(grid);
  }

  function renderTable(grid) {
    const table = $("#grid-table");
    table.innerHTML = "";

    const thead = document.createElement("thead");
    const groupRow = document.createElement("tr");
    groupRow.className = "head-groups";
    const colRow = document.createElement("tr");
    colRow.className = "head-cols";
    const thNum = el("th", "sticky-num", "№");
    thNum.rowSpan = 2;
    groupRow.appendChild(thNum);
    const thName = el("th", "sticky-name", "Студент");
    thName.rowSpan = 2;
    groupRow.appendChild(thName);

    const thReg = el("th", "lesson-group", "Обычные");
    thReg.colSpan = REG_FIELDS.length;
    thReg.title = "Количества обычных оценок (2, 3, 4, 5) и пропусков «нб»";
    groupRow.appendChild(thReg);
    const thFin = el("th", "final-col", "Итоговые");
    thFin.colSpan = FIN_FIELDS.length;
    thFin.title = "Количества итоговых оценок (2, 3, 4, 5)";
    groupRow.appendChild(thFin);

    REG_FIELDS.forEach(([, label]) => {
      colRow.appendChild(el("th", "lesson-group", label));
    });
    FIN_FIELDS.forEach(([, label]) => {
      colRow.appendChild(el("th", "final-col", label));
    });

    ["Обычных", "Ср. обычных", "Итоговых", "Ср. итоговых", "Итог", "Статус"].forEach((label, idx) => {
      const th = el("th", "result-col" + (idx === 0 ? " result-start" : ""), label);
      th.rowSpan = 2;
      groupRow.appendChild(th);
    });
    thead.appendChild(groupRow);
    thead.appendChild(colRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    if (!grid.students.length) {
      const tr = document.createElement("tr");
      const td = el("td", "muted", "Нет данных: загрузите эталон или распознайте фото.");
      td.colSpan = 2 + REG_FIELDS.length + FIN_FIELDS.length + 6;
      td.style.padding = "24px";
      tr.appendChild(td);
      tbody.appendChild(tr);
    }

    for (const st of grid.students) {
      const counts = st.counts || {};
      const second = st.second || null;
      const tr = document.createElement("tr");
      tr.appendChild(el("td", "sticky-num", st.number != null ? String(st.number) : ""));
      const nameTd = el("td", "sticky-name name");
      nameTd.appendChild(el("span", "student-name", st.full_name || ""));
      const delBtn = el("button", "student-del", "✕");
      delBtn.type = "button";
      delBtn.title = "Убрать студента из журнала (ошибочно распознанная строка)";
      delBtn.setAttribute("aria-label", `Убрать студента «${st.full_name || ""}» из журнала`);
      delBtn.addEventListener("click", () => deleteStudent(st));
      nameTd.appendChild(delBtn);
      tr.appendChild(nameTd);

      const addCountCell = (field, isFinal) => {
        const value = Number(counts[field] || 0);
        const secondValue = second ? Number(second[field] || 0) : null;
        const mismatch = second != null && secondValue !== value;
        const td = el("td", "count-cell" + (isFinal ? " final-col" : "") + (mismatch ? " conflict" : ""));
        const input = document.createElement("input");
        input.className = "cell-input count-input";
        input.type = "number";
        input.min = "0";
        input.step = "1";
        input.inputMode = "numeric";
        input.autocomplete = "off";
        input.value = String(value);
        input.dataset.field = field;
        input.title = "Количество" + (isFinal ? " итоговых " : " обычных ") + "оценок: целое число ≥ 0";
        input.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter") { ev.preventDefault(); input.blur(); }
          if (ev.key === "Escape") { ev.preventDefault(); loadGrid(); }
        });
        input.addEventListener("change", () => saveCounts(st, tr, input));
        td.appendChild(input);
        if (mismatch) {
          const note = el("span", "second-note", String(secondValue));
          note.title = `Проверочная модель насчитала ${secondValue} (основная: ${value})`;
          td.appendChild(note);
        }
        tr.appendChild(td);
      };
      REG_FIELDS.forEach(([field]) => addCountCell(field, false));
      FIN_FIELDS.forEach(([field]) => addCountCell(field, true));

      const r = st.result || {};
      const num = (v) => (v === null || v === undefined ? "—" : v);
      const fixed = (v, digits) => (v === null || v === undefined ? "—" : Number(v).toFixed(digits));
      tr.appendChild(el("td", "result-col result-start", String(num(r.n_regular))));
      tr.appendChild(el("td", "result-col", fixed(r.avg_regular, 2)));
      tr.appendChild(el("td", "result-col", String(num(r.n_final))));
      tr.appendChild(el("td", "result-col", fixed(r.avg_final, 2)));
      tr.appendChild(el("td", "result-col itog", fixed(r.final_score, 1)));
      tr.appendChild(el("td", "result-col status", RESULT_STATUS[r.status] || r.status || "—"));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
  }

  function parseCountInput(input) {
    const raw = String(input.value).trim();
    const parsed = Number(raw === "" ? "0" : raw);
    if (!Number.isInteger(parsed) || parsed < 0) return null;
    return parsed;
  }

  function markCountInvalid(input, invalid) {
    input.classList.toggle("invalid", !!invalid);
    if (invalid) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  }

  async function saveCounts(st, tr, changedInput) {
    if (!state.currentId) return;
    const body = {};
    let firstBad = null;
    // Валидируем конкретные поля, не перезагружая таблицу при ошибке — остальные
    // несохранённые правки в строке/таблице остаются на месте.
    for (const input of tr.querySelectorAll(".count-input")) {
      const parsed = parseCountInput(input);
      if (parsed === null) {
        markCountInvalid(input, true);
        if (!firstBad) firstBad = input;
        continue;
      }
      markCountInvalid(input, false);
      body[input.dataset.field] = parsed;
    }
    if (firstBad) {
      firstBad.focus();
      if (typeof firstBad.select === "function") firstBad.select();
      toast("Количество должно быть целым числом ≥ 0 — исправьте выделенное поле", true);
      return;
    }
    const prev = st.counts || {};
    const changed = Object.keys(body).some((k) => Number(prev[k] || 0) !== body[k]);
    if (!changed) return;
    const journalId = state.currentId;
    try {
      await api(`/api/journals/${journalId}/students/${st.id}/counts`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      toast("Счётчики сохранены, итог пересчитан");
      if (state.currentId === journalId) await loadGrid();
    } catch (e) {
      toast("Не удалось сохранить счётчики: " + e.message, true);
      if (changedInput) {
        markCountInvalid(changedInput, true);
        changedInput.focus();
      }
    }
  }

  async function deleteStudent(st) {
    if (!state.currentId) return;
    const label = st.full_name || "студента";
    if (!window.confirm(`Убрать «${label}» из журнала? Его оценки и итоги будут удалены.`)) return;
    try {
      const res = await api(`/api/journals/${state.currentId}/students/${st.id}`, { method: "DELETE" });
      toast(`Студент убран из журнала: ${res.full_name || label}`);
      await loadGrid();
    } catch (e) {
      toast("Не удалось убрать студента: " + e.message, true);
    }
  }

  // --------------------------------------------------------------- photo modal
  function syncPhoto() {
    const img = $("#journal-photo");
    const empty = $("#photo-empty");
    const url = state.photoUrl;
    $("#photo-modal-title").textContent = "Фото журнала";
    if (url) {
      if (img.dataset.src !== url) {
        img.dataset.src = url;
        img.src = url;
      }
      img.classList.remove("hidden");
      empty.classList.add("hidden");
      img.onerror = () => {
        img.classList.add("hidden");
        empty.classList.remove("hidden");
      };
    } else {
      img.removeAttribute("src");
      img.dataset.src = "";
      img.classList.add("hidden");
      empty.classList.remove("hidden");
    }
  }

  function openPhoto() {
    if (!state.currentId) return;
    state.photoOpen = true;
    $("#photo-modal").classList.remove("hidden");
    document.body.classList.add("modal-open");
    state.zoom = 1;
    applyZoom();
    syncPhoto();
  }

  function closePhoto() {
    if (!state.photoOpen) return;
    state.photoOpen = false;
    $("#photo-modal").classList.add("hidden");
    document.body.classList.remove("modal-open");
  }

  // ------------------------------------------------------------ fullscreen
  function setFullscreen(on) {
    state.fullscreen = !!on;
    $("#table-pane").classList.toggle("is-fullscreen", state.fullscreen);
    document.body.classList.toggle("table-fullscreen", state.fullscreen);
    const btn = $("#btn-fullscreen");
    btn.title = state.fullscreen ? "Свернуть (Esc)" : "На весь экран";
    btn.setAttribute("aria-label", state.fullscreen ? "Свернуть таблицу" : "Развернуть таблицу на весь экран");
    btn.setAttribute("aria-pressed", state.fullscreen ? "true" : "false");
    btn.querySelector(".icon-expand").classList.toggle("hidden", state.fullscreen);
    btn.querySelector(".icon-collapse").classList.toggle("hidden", !state.fullscreen);
  }

  // --------------------------------------------------------------- zoom
  function applyZoom() {
    const img = $("#journal-photo");
    img.style.width = (100 * state.zoom) + "%";
    $("#zoom-label").textContent = Math.round(state.zoom * 100) + "%";
  }

  function setZoom(z) {
    state.zoom = Math.min(4, Math.max(0.5, Math.round(z * 10) / 10));
    applyZoom();
  }

  // -------------------------------------------------------------- actions
  async function doRecalc() {
    if (!state.currentId) return;
    const btn = $("#btn-recalc");
    btn.disabled = true;
    try {
      const res = await api(`/api/journals/${state.currentId}/recalc`, { method: "POST" });
      toast(`Пересчитано: ${res.students} студентов`);
      await loadGrid();
    } catch (e) {
      toast("Ошибка пересчёта: " + e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // Скрыть информационные поля и таблицу на время распознавания.
  function hideWorkspaceData() {
    clearTimeout(state.pollTimer);
    ["#warnings", "#table-pane"].forEach((sel) => $(sel).classList.add("hidden"));
    $("#journal-progress").textContent = "Распознавание…";
  }

  async function doRecognize() {
    if (!state.currentId) return;
    if (state.env && !state.env.ready) {
      toast("Окружение ещё не готово: " + state.env.summary, true);
      await refreshEnv();
      return;
    }
    const hasData = !!(state.grid && state.grid.students && state.grid.students.length);
    if (hasData && !window.confirm(
      "Повторное распознавание заменит текущие данные журнала, включая ручные правки счётчиков. Продолжить?"
    )) return;
    const journalId = state.currentId;
    state.recogStart = Date.now();
    state.recogProgress = null;
    setRecognizeBusy(true);
    hideWorkspaceData();
    showRecogProgress({ stage: "queued", label: "Запуск распознавания", detail: "" }, true);
    try {
      // Фоновый режим: сервер сразу отвечает processing, прогресс забираем поллингом.
      await api(`/api/journals/${journalId}/recognize`, { method: "POST" });
      // Пользователь мог переключить журнал, пока шёл запрос.
      if (state.currentId === journalId) startRecogPolling();
    } catch (e) {
      stopRecogPolling();
      showRecogProgress(null);
      setRecognizeBusy(false);
      toast("Ошибка запуска распознавания: " + e.message, true);
      await loadJournals();
      if (state.currentId === journalId) await loadGrid();
    }
  }

  async function doDemo() {
    const btn = $("#btn-demo");
    btn.disabled = true;
    try {
      const created = await api("/api/journals/demo", { method: "POST" });
      toast(`Загружен эталон: ${created.title}`);
      await loadJournals(created.id);
    } catch (e) {
      toast("Не удалось загрузить демо: " + e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  async function onUpload(ev) {
    ev.preventDefault();
    const form = ev.target;
    const fd = new FormData(form);
    const btn = form.querySelector("button[type=submit]");
    btn.disabled = true;
    try {
      const created = await api("/api/journals", { method: "POST", body: fd });
      toast(`Журнал загружен: ${created.title}`);
      form.reset();
      await loadJournals(created.id);
    } catch (e) {
      toast("Ошибка загрузки: " + e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // ---------------------------------------------------------------- init
  function init() {
    $("#btn-demo").addEventListener("click", doDemo);
    $("#btn-refresh").addEventListener("click", () => loadJournals());
    $("#btn-recalc").addEventListener("click", doRecalc);
    $("#btn-recognize").addEventListener("click", doRecognize);
    $("#upload-form").addEventListener("submit", onUpload);
    $("#zoom-in").addEventListener("click", () => setZoom(state.zoom + 0.2));
    $("#zoom-out").addEventListener("click", () => setZoom(state.zoom - 0.2));
    $("#btn-photo").addEventListener("click", openPhoto);
    $("#btn-photo-pane").addEventListener("click", openPhoto);
    $("#btn-fullscreen").addEventListener("click", () => setFullscreen(!state.fullscreen));
    $("#photo-close").addEventListener("click", closePhoto);
    $("#photo-modal").addEventListener("click", (ev) => {
      if (ev.target.dataset.close) closePhoto();
    });
    const exportBtn = $("#btn-export");
    const exportMenu = $("#export-dropdown");
    const closeExport = () => {
      exportMenu.classList.add("hidden");
      exportBtn.setAttribute("aria-expanded", "false");
    };
    exportBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = exportMenu.classList.toggle("hidden") === false;
      exportBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    exportMenu.querySelectorAll("a").forEach((a) => a.addEventListener("click", closeExport));
    document.addEventListener("click", (ev) => {
      if (!exportMenu.classList.contains("hidden") && !ev.target.closest(".export")) closeExport();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        if (state.photoOpen) closePhoto();
        if (state.fullscreen) setFullscreen(false);
        closeExport();
      }
    });
    $("#env-toggle").addEventListener("click", toggleEnv);
    $("#env-probe").addEventListener("click", probeProviders);
    refreshEnv();
    loadJournals();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
