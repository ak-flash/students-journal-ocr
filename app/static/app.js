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
  const COLUMN_KINDS = [
    { value: "lesson", label: "Занятие" },
    { value: "final", label: "Итоговая" },
    { value: "credit", label: "Зачёт" },
  ];
  const COLUMN_KIND_LABELS = { lesson: "занятие", final: "итоговая", credit: "зачёт" };

  // ---------------------------------------------------------------- utils
  function toast(message, isError) {
    const t = $("#toast");
    t.textContent = message;
    t.className = "toast" + (isError ? " error" : "");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.add("hidden"), 3200);
  }

  async function api(path, options) {
    const res = await fetch(path, options);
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
    if (!state.currentId) return;
    let grid;
    try {
      grid = await api(`/api/journals/${state.currentId}/grid`);
    } catch (e) {
      toast("Не удалось загрузить таблицу: " + e.message, true);
      return;
    }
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
    clearInterval(state.recogTimer);
    state.recogTimer = null;
    state.recogStart = null;
    state.recogProgress = null;
  }

  function startRecogPolling() {
    clearInterval(state.recogTimer);
    if (!state.recogStart) state.recogStart = Date.now();
    showRecogProgress(state.recogProgress, true);
    state.recogTimer = setInterval(async () => {
      if (!state.currentId) return;
      try {
        const res = await api(`/api/journals/${state.currentId}/progress`);
        const p = res.progress;
        if (p) showRecogProgress(p, true);
      } catch (e) { /* поллинг не должен ломать UI */ }
    }, RECOG_POLL_MS);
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
      if (!state.recogTimer) startRecogPolling();
    } else {
      stopRecogPolling();
      showRecogProgress(null);
    }

    const totalCells = grid.students.reduce((n, s) => n + s.cells.length, 0);
    $("#journal-progress").textContent = grid.students.length
      ? `${grid.students.length} студентов · ${grid.columns.length} колонок · ${totalCells} ячеек` +
        (grid.conflict_count ? ` · расхождений моделей: ${grid.conflict_count}` : "") +
        (grid.needs_review_count ? ` · требуют проверки: ${grid.needs_review_count}` : "")
      : "Данных распознавания пока нет";

    // фото (открывается в модальном окне по кнопке «Фото журнала» и по иконке в панели таблицы)
    state.photoUrl = j.photo_path ? `/api/journals/${j.id}/photo` : null;
    ["#btn-photo", "#btn-photo-pane"].forEach((sel) => {
      const btn = $(sel);
      btn.disabled = !j.photo_path;
      btn.title = j.photo_path ? "Показать журнал (фото)" : "У этого журнала нет фото";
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

  function candidateLabel(cand) {
    const txt = (cand.raw_text || "").trim();
    return txt || "пусто";
  }

  function cellTitle(cell) {
    let title =
      `Сырой текст: «${cell.raw_text || ""}»\n` +
      `Оценки: ${cell.values && cell.values.length ? cell.values.join(", ") : "нет"}\n` +
      `Уверенность: ${cell.confidence != null ? Math.round(cell.confidence * 100) + "%" : "—"}` +
      (cell.needs_review ? "\n⚠ Требует проверки" : "") +
      (cell.reviewed_by ? `\nПроверено: ${cell.reviewed_by}` : "");
    if (cell.conflict && cell.candidates && cell.candidates.length) {
      title += "\n⚠ Модели разошлись:";
      cell.candidates.forEach((c) => {
        const conf = c.confidence != null ? ` (${Math.round(c.confidence * 100)}%)` : "";
        title += `\n  ${c.model}: ${candidateLabel(c)}${conf}${c.primary ? " ← ведущая" : ""}`;
      });
    }
    return title;
  }

  // Одно поле = одна целая оценка. «4+», «4-» и дефис приводим к целому/пустому.
  function parseGradeToken(raw) {
    const s = String(raw)
      .trim()
      .replace(/[+＋]/g, "")
      .replace(/[–—−\-]/g, "")
      .trim();
    if (!s) return null;
    if (!/^\d+$/.test(s)) return NaN;
    return parseInt(s, 10);
  }

  function fillCellInputs(box, cell) {
    box.innerHTML = "";
    const values = Array.isArray(cell.values) ? cell.values : [];
    const raw = (cell.raw_text || "").trim();
    const emptyPlaceholder = raw ? (raw.length > 5 ? raw.slice(0, 5) + "…" : raw) : "·";

    const addInput = (value, placeholder) => {
      const input = document.createElement("input");
      input.className = "cell-input";
      input.type = "text";
      input.inputMode = "numeric";
      input.autocomplete = "off";
      input.value = value == null ? "" : String(value);
      input.placeholder = placeholder || "·";
      input.dataset.cellId = cell.id;
      input.title = cellTitle(cell);
      input.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); input.blur(); }
        if (ev.key === "Escape") { ev.preventDefault(); fillCellInputs(box, cell); }
      });
      input.addEventListener("change", () => saveCell(cell, box));
      box.appendChild(input);
      return input;
    };

    if (values.length) {
      values.forEach((v) => addInput(v, "·"));
    } else {
      addInput("", emptyPlaceholder);
    }

    const addBtn = el("button", "cell-add", "+");
    addBtn.type = "button";
    addBtn.tabIndex = -1;
    addBtn.title = "Добавить ещё одну оценку в ячейку";
    addBtn.addEventListener("click", () => {
      const inp = addInput("", "·");
      inp.focus();
    });
    box.appendChild(addBtn);
  }

  function columnKind(c) {
    return c.kind || (c.is_final ? "final" : "lesson");
  }

  function columnLabel(c, i) {
    const kind = columnKind(c);
    if (kind === "lesson") {
      return `Занятие ${c.lesson_no != null ? c.lesson_no + 1 : i + 1}`;
    }
    return `${COLUMN_KIND_LABELS[kind] || kind} ${i + 1}`;
  }

  function renderTable(grid) {
    const table = $("#grid-table");
    table.innerHTML = "";

    // Группы колонок: у одного занятия 1–2 соседних столбца (одинаковый lesson_no).
    const groups = [];
    grid.columns.forEach((c, i) => {
      const kind = columnKind(c);
      const last = groups[groups.length - 1];
      if (
        kind === "lesson" && c.lesson_no != null &&
        last && last.kind === "lesson" && last.lesson_no === c.lesson_no
      ) {
        last.items.push({ c, i });
      } else {
        groups.push({ kind, lesson_no: c.lesson_no, startIdx: i, items: [{ c, i }] });
      }
    });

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

    const kindOrdinal = { lesson: 0, final: 0, credit: 0 };
    groups.forEach((g) => {
      const first = g.items[0].c;
      const kind = g.kind;
      kindOrdinal[kind] += 1;
      const ordinal = kindOrdinal[kind];
      let label;
      if (kind === "lesson") {
        label = `Зан. ${g.lesson_no != null ? g.lesson_no + 1 : g.startIdx + 1}`;
      } else if (kind === "final") {
        label = `Итог ${ordinal}`;
      } else {
        label = `Зачёт ${ordinal}`;
      }
      const groupCls =
        (kind === "final" ? "final-col" : kind === "credit" ? "credit-col" : "lesson-group") +
        (g.items.length > 1 ? " lesson-pair" : "");
      const gth = el("th", groupCls, label);
      gth.colSpan = g.items.length;
      gth.title =
        (first.header_raw || "") +
        (g.items.length > 1 ? ` (занятие из ${g.items.length} столбцов)` : "") +
        ` — ${COLUMN_KIND_LABELS[kind] || kind} колонка`;
      groupRow.appendChild(gth);

      g.items.forEach(({ c, i }, posInGroup) => {
        const pairCls = g.items.length > 1
          ? (posInGroup === 0 ? " pair-start" : posInGroup === g.items.length - 1 ? " pair-end" : "")
          : "";
        const th = el("th", groupCls + pairCls);
        th.title = (c.header_raw || "") + " (" + (COLUMN_KIND_LABELS[kind] || kind) + " колонка)";
        const head = el("div", "col-head");
        if (g.items.length > 1) {
          const sub = el("span", "col-sub", `${posInGroup + 1}/${g.items.length}`);
          sub.title = `Столбец ${posInGroup + 1} из ${g.items.length} занятия`;
          head.appendChild(sub);
        }
        const colDel = el("button", "col-del", "✕");
        colDel.type = "button";
        colDel.title = "Удалить колонку вместе с её оценками";
        colDel.setAttribute("aria-label", `Удалить колонку ${label}${g.items.length > 1 ? ` (столбец ${posInGroup + 1})` : ""}`);
        colDel.addEventListener("click", () => deleteColumn(c, i));
        head.appendChild(colDel);
        th.appendChild(head);
        const select = document.createElement("select");
        select.className = "col-kind-select";
        select.title = "Тип колонки: занятие, итоговая или зачёт";
        COLUMN_KINDS.forEach((k) => {
          const opt = document.createElement("option");
          opt.value = k.value;
          opt.textContent = k.label;
          if (k.value === kind) opt.selected = true;
          select.appendChild(opt);
        });
        select.addEventListener("change", () => changeColumnKind(c, select));
        th.appendChild(select);
        colRow.appendChild(th);
      });
    });
    ["2", "3", "4", "5", "Ср. обычных", "Ср. итоговых", "Итог", "Статус"].forEach((label, idx) => {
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
      td.colSpan = 2 + grid.columns.length + 8;
      td.style.padding = "24px";
      tr.appendChild(td);
      tbody.appendChild(tr);
    }

    for (const st of grid.students) {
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

      st.cells.forEach((cell) => {
        const td = el("td");
        const hasValues = cell.values && cell.values.length > 0;
        const kind = cell.kind || (cell.is_final ? "final" : "lesson");
        td.className =
          (kind === "final" ? "final-col " : kind === "credit" ? "credit-col " : "") +
          (cell.conflict ? "conflict " : "") +
          (cell.needs_review ? "needs-review " : "") + (hasValues ? "" : "cell-empty ");
        if (cell.id == null) {
          td.appendChild(document.createTextNode("—"));
        } else {
          const box = el("div", "cell-inputs");
          fillCellInputs(box, cell);
          td.appendChild(box);
          if (cell.conflict && cell.candidates && cell.candidates.length) {
            td.appendChild(candidateBox(cell));
          }
        }
        tr.appendChild(td);
      });

      const r = st.result || {};
      const num = (v) => (v === null || v === undefined ? "—" : v);
      tr.appendChild(el("td", "result-col result-start", String(num(r.cnt2))));
      tr.appendChild(el("td", "result-col", String(num(r.cnt3))));
      tr.appendChild(el("td", "result-col", String(num(r.cnt4))));
      tr.appendChild(el("td", "result-col", String(num(r.cnt5))));
      tr.appendChild(el("td", "result-col", r.avg_regular != null ? r.avg_regular.toFixed(2) : "—"));
      tr.appendChild(el("td", "result-col", r.avg_final != null ? r.avg_final.toFixed(2) : "—"));
      const itogTd = el("td", "result-col itog", r.final_score != null ? r.final_score.toFixed(1) : "—");
      if (st.absence_count) {
        const badge = el("span", "absence-badge", "нб");
        badge.title =
          `Есть пропуски (нб): ${st.absence_count}` +
          (st.absence_cols && st.absence_cols.length ? ` (колонки ${st.absence_cols.join(", ")})` : "");
        itogTd.appendChild(badge);
      }
      tr.appendChild(itogTd);
      tr.appendChild(el("td", "result-col status", RESULT_STATUS[r.status] || r.status || "—"));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
  }

  function candidateBox(cell) {
    const box = el("div", "cell-candidates");
    // В таблице уже стоит вариант ведущей модели (primary) — под ячейкой
    // показываем только предложение проверочной модели с кнопками решения.
    (cell.candidates || []).filter((cand) => !cand.primary).forEach((cand) => {
      const label = candidateLabel(cand);
      const conf = cand.confidence != null ? ` (${Math.round(cand.confidence * 100)}%)` : "";
      const row = el("div", "cand-row");
      const text = el("span", "cand-label", label);
      text.title = `Проверочная модель ${cand.model}: ${label}${conf}`;

      const ok = el("button", "cand-btn cand-confirm", "✓");
      ok.type = "button";
      ok.title = `Подтвердить вариант проверочной модели «${label}»`;
      ok.setAttribute("aria-label", `Подтвердить «${label}» (вариант модели ${cand.model})`);
      ok.addEventListener("click", (ev) => {
        ev.preventDefault();
        chooseCandidate(cell, cand);
      });

      const no = el("button", "cand-btn cand-dismiss", "✕");
      no.type = "button";
      no.title = "Отклонить: оставить оценку ведущей модели";
      no.setAttribute("aria-label", "Отклонить предложение проверочной модели");
      no.addEventListener("click", (ev) => {
        ev.preventDefault();
        dismissCandidate(cell);
      });

      row.appendChild(text);
      row.appendChild(ok);
      row.appendChild(no);
      box.appendChild(row);
    });
    return box;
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

  async function chooseCandidate(cell, cand) {
    try {
      const updated = await api(`/api/cells/${cell.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ raw_text: cand.raw_text || "", reviewed_by: "ui", action: "confirm" }),
      });
      toast(
        "Принято: " +
        (updated.values.length ? updated.values.join(", ") : "нет оценки") +
        " (" + cand.model + ")"
      );
      await loadGrid();
    } catch (e) {
      toast("Не удалось сохранить выбор: " + e.message, true);
    }
  }

  async function dismissCandidate(cell) {
    try {
      await api(`/api/cells/${cell.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reviewed_by: "ui", action: "dismiss" }),
      });
      toast("Предложение проверочной модели отклонено");
      await loadGrid();
    } catch (e) {
      toast("Не удалось отклонить предложение: " + e.message, true);
    }
  }

  async function saveCell(cell, box) {
    const inputs = Array.from(box.querySelectorAll(".cell-input"));
    const values = [];
    for (const input of inputs) {
      const parsed = parseGradeToken(input.value);
      if (Number.isNaN(parsed)) {
        toast(`Некорректная оценка «${input.value.trim()}»: введите одно целое число`, true);
        fillCellInputs(box, cell);
        return;
      }
      if (parsed === null) continue; // пустое поле / прочерк — оценки нет
      const lo = cell.is_final ? 2 : 1;
      if (parsed < lo || parsed > 5) {
        toast(
          `Оценка ${parsed} недопустима: для ${cell.is_final ? "итоговой колонки" : "занятия"} допустимо ${lo}–5`,
          true
        );
        fillCellInputs(box, cell);
        return;
      }
      values.push(parsed);
    }

    const sortNum = (arr) => arr.slice().sort((a, b) => a - b);
    const prev = sortNum(cell.values || []);
    const next = sortNum(values);
    if (prev.length === next.length && prev.every((v, i) => v === next[i])) {
      fillCellInputs(box, cell);
      return;
    }

    try {
      const updated = await api(`/api/cells/${cell.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ values, reviewed_by: "ui" }),
      });
      toast(
        "Ячейка сохранена: " +
        (updated.values.length ? updated.values.join(", ") : "нет оценок")
      );
      await loadGrid();
    } catch (e) {
      toast("Не удалось сохранить ячейку: " + e.message, true);
      fillCellInputs(box, cell);
    }
  }

  async function changeColumnKind(column, select) {
    const next = select.value;
    const prev = column.kind || (column.is_final ? "final" : "lesson");
    select.disabled = true;
    try {
      const res = await api(`/api/columns/${column.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: next }),
      });
      let msg = res.kind === "lesson"
        ? `Занятие ${res.lesson_no != null ? res.lesson_no + 1 : column.col_idx + 1}: занятие`
        : `Колонка ${column.col_idx + 1}: ` + (res.kind === "final" ? "итоговая" : "зачёт");
      if (res.ignored_ones) {
        msg += `. Оценки «1» в итоговой колонке не учитываются (${res.ignored_ones})`;
      }
      toast(msg);
      await loadGrid();
    } catch (e) {
      select.value = prev;
      select.disabled = false;
      toast("Не удалось изменить тип колонки: " + e.message, true);
    }
  }

  async function addColumn() {
    if (!state.currentId) return;
    try {
      const res = await api(`/api/journals/${state.currentId}/columns`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kind: "lesson" }),
      });
      if (res.kind === "lesson") {
        toast(`Добавлена колонка: занятие ${res.lesson_no != null ? res.lesson_no + 1 : ""}`.trim());
      } else {
        toast(`Добавлена колонка: ${res.kind === "final" ? "итоговая" : "зачёт"}`);
      }
      await loadGrid();
    } catch (e) {
      toast("Не удалось добавить колонку: " + e.message, true);
    }
  }

  async function deleteColumn(column, index) {
    if (!state.currentId) return;
    const kind = columnKind(column);
    const label = columnLabel(column, index);
    if (!window.confirm(`Удалить колонку «${label}»? Её оценки будут удалены, итоги пересчитаны.`)) return;
    try {
      const res = await api(`/api/columns/${column.id}`, { method: "DELETE" });
      toast(`Колонка удалена: ${res.header_raw || label}`);
      await loadGrid();
    } catch (e) {
      toast("Не удалось удалить колонку: " + e.message, true);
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
    const btn = $("#btn-recognize");
    btn.disabled = true;
    btn.textContent = "Распознаём…";
    state.recogStart = Date.now();
    hideWorkspaceData();
    showRecogProgress({ stage: "queued", label: "Запуск распознавания", detail: "" }, true);
    startRecogPolling();
    try {
      const res = await api(`/api/journals/${state.currentId}/recognize?sync=true`, { method: "POST" });
      // В уведомлении — только основная информация о конфликтах ячеек;
      // детальные сообщения (типы колонок и т.п.) выводятся в блоке предупреждений.
      const conflicts = (res.stats && res.stats.conflicts) || 0;
      toast(conflicts
        ? `Проверочная модель предложила другой вариант в ${conflicts} ячейк(ах) — они подсвечены оранжевым, подтвердите или отклоните предложение под ячейкой.`
        : "Распознавание завершено");
      await loadJournals();
      await loadGrid();
    } catch (e) {
      toast("Ошибка распознавания: " + e.message, true);
      await loadJournals();
      await loadGrid();
    } finally {
      stopRecogPolling();
      showRecogProgress(null);
      btn.disabled = false;
      btn.textContent = "Распознать";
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
    $("#btn-add-column").addEventListener("click", addColumn);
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
