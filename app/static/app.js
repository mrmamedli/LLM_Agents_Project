"use strict";

const API = "/api";

const FILE_STATUS = {
  uploaded: "Загружен",
  processing: "Обработка…",
  done: "Готово",
  processed: "Готово",
  failed: "Ошибка",
  error: "Ошибка",
};
const ACTIVE_STATUSES = new Set(["uploaded", "processing"]);
const DOC_TYPES = {
  lecture: "Лекция",
  assignment: "Задание",
  rules: "Правила курса",
  other: "Другое",
};
const DEADLINE_STATUS = {
  confirmed: "Дата подтверждена",
  detected: "Найден",
  needs_confirmation: "Требует подтверждения",
  undefined: "Дата не определена",
};
const POLL_INTERVAL_MS = 2000;
const EMAIL_STORAGE_KEY = "studyhub.email";

const state = {
  authenticated: false,
  accountEmail: localStorage.getItem(EMAIL_STORAGE_KEY) || "",
  subjects: [],
  view: null, // subject UUID, "calendar" or null
  files: [],
  selectedFileId: null,
  card: null,
  calendarFilter: "",
  pollTimer: null,
};

const $ = (selector) => document.querySelector(selector);

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (value === true) el.setAttribute(key, "");
    else if (value !== false && value != null) el.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return el;
}

let toastTimer;
function showError(message) {
  if ($("#outage").open) return;
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 5000);
}

class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function showOutage() {
  const dialog = $("#outage");
  if (dialog.open) return;
  clearTimeout(state.pollTimer);
  dialog.oncancel = (event) => event.preventDefault();
  dialog.showModal();
  watchBackend(dialog, () => {
    dialog.close();
    if (state.authenticated) schedulePoll();
  });
}

async function api(path, options = {}) {
  const response = await fetch(API + path, { credentials: "same-origin", ...options });
  const text = await response.text();
  if (!response.ok) {
    // A single upstream operation can time out while the rest of the API is healthy.
    if (response.status === 503 && response.headers.has("Retry-After") && !(await backendAvailable())) {
      showOutage();
    }
    let detail = response.statusText;
    try {
      detail = JSON.parse(text).detail || detail;
    } catch {
      // body is not JSON, keep the status text
    }
    throw new ApiError(typeof detail === "string" ? detail : JSON.stringify(detail), response.status);
  }
  return text ? JSON.parse(text) : null;
}

function jsonRequest(method, body) {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

function friendlyError(error) {
  if (!(error instanceof ApiError)) return "Не удалось связаться с сервером. Попробуйте ещё раз.";
  const messages = {
    "Email already registered": "Аккаунт с таким email уже существует.",
    "Invalid timezone": "Не удалось определить часовой пояс. Проверьте настройки устройства.",
    "Invalid credentials": "Неверный email или пароль.",
    "Email not verified": "Сначала подтвердите email.",
    "Invalid token": "Ссылка недействительна или устарела. Введите email и пароль, чтобы запросить новое письмо.",
    "Not authenticated": "Войдите, чтобы продолжить.",
    "Invalid session": "Сессия истекла. Войдите снова.",
    "Chat model unavailable": "Модель временно недоступна. Попробуйте ещё раз позже.",
  };
  if (messages[error.message]) return messages[error.message];
  if (error.status === 422) return "Проверьте правильность заполнения полей.";
  return error.message || "Произошла ошибка. Попробуйте ещё раз.";
}

function setBusy(form, busy) {
  form.querySelectorAll("input, button").forEach((control) => {
    control.disabled = busy;
  });
  const submit = form.querySelector('[type="submit"]');
  if (!submit) return;
  if (busy) {
    submit.dataset.label = submit.textContent;
    submit.textContent = "Подождите…";
  } else if (submit.dataset.label) {
    submit.textContent = submit.dataset.label;
  }
}

function setInlineMessage(target, message = "", kind = "error") {
  target.textContent = message;
  target.className = `auth-message ${kind}${message ? "" : " hidden"}`;
}

// ---------- authentication ----------

function rememberEmail(email) {
  state.accountEmail = email.trim().toLowerCase();
  localStorage.setItem(EMAIL_STORAGE_KEY, state.accountEmail);
}

function setAuthMode(mode) {
  const loginMode = mode === "login";
  $("#login-tab").classList.toggle("active", loginMode);
  $("#register-tab").classList.toggle("active", !loginMode);
  $("#login-tab").setAttribute("aria-selected", String(loginMode));
  $("#register-tab").setAttribute("aria-selected", String(!loginMode));
  $("#login-form").classList.toggle("hidden", !loginMode);
  $("#register-form").classList.toggle("hidden", loginMode);
  $("#auth-title").textContent = loginMode ? "С возвращением" : "Создайте аккаунт";
  $("#auth-subtitle").textContent = loginMode
    ? "Войдите, чтобы продолжить работу"
    : "Начните собирать материалы и дедлайны";
  setInlineMessage($("#auth-message"));

  const source = loginMode ? $("#register-email") : $("#login-email");
  const target = loginMode ? $("#login-email") : $("#register-email");
  if (!target.value) target.value = source.value || state.accountEmail;
}

function showAuth(mode = "login", message = "", kind = "error") {
  clearTimeout(state.pollTimer);
  $("#access-dialog").close();
  state.authenticated = false;
  state.subjects = [];
  state.view = null;
  $("#app-header").classList.add("hidden");
  $("#view").classList.add("hidden");
  $("#auth-view").classList.remove("hidden");
  $("#auth-forms").classList.remove("hidden");
  $("#verification-view").classList.add("hidden");
  setAuthMode(mode);
  setInlineMessage($("#auth-message"), message, kind);
}

function showVerification(email) {
  rememberEmail(email);
  $("#auth-forms").classList.add("hidden");
  $("#verification-view").classList.remove("hidden");
  $("#verification-email").textContent = state.accountEmail;
  setInlineMessage($("#verification-message"));
  $("#back-to-login").focus();
}

async function enterApp(user) {
  state.authenticated = true;
  if (!user.local_mode) rememberEmail(user.email);
  $("#access").classList.toggle("hidden", Boolean(user.local_mode));
  state.subjects = await api("/subjects");
  $("#auth-view").classList.add("hidden");
  $("#app-header").classList.remove("hidden");
  $("#view").classList.remove("hidden");
  $("#account-email").textContent = user.local_mode ? "Локальный режим" : user.email;
  $("#logout").classList.toggle("hidden", Boolean(user.local_mode));
  if (state.subjects.length) await openSubject(state.subjects[0].id);
  else render();
}

async function login(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const email = $("#login-email").value.trim();
  setInlineMessage($("#auth-message"));
  setBusy(form, true);
  try {
    await api("/auth/login", jsonRequest("POST", { email, password: $("#login-password").value }));
    const user = await api("/auth/me");
    form.reset();
    await enterApp(user);
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) {
      showVerification(email);
    } else {
      setInlineMessage($("#auth-message"), friendlyError(error));
    }
  } finally {
    setBusy(form, false);
  }
}

async function register(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const email = $("#register-email").value.trim();
  const password = $("#register-password").value;
  if (password !== $("#register-password-confirm").value) {
    setInlineMessage($("#auth-message"), "Пароли не совпадают.");
    return;
  }
  setInlineMessage($("#auth-message"));
  setBusy(form, true);
  try {
    await api("/auth/register", jsonRequest("POST", { email, password }));
    form.reset();
    try {
      await api("/auth/login", jsonRequest("POST", { email, password }));
      const user = await api("/auth/me");
      await enterApp(user);
    } catch (loginError) {
      if (loginError instanceof ApiError && loginError.status === 403) showVerification(email);
      else throw loginError;
    }
  } catch (error) {
    setInlineMessage($("#auth-message"), friendlyError(error));
  } finally {
    setBusy(form, false);
  }
}

async function verifyEmailFromLink() {
  const token = new URLSearchParams(location.hash.slice(1)).get("verify-email");
  if (token === null) return false;
  history.replaceState(history.state, "", location.pathname + location.search);
  if (!token) {
    showAuth("login", "В ссылке не хватает данных. Откройте ссылку из последнего письма.");
    return true;
  }
  showAuth("login", "Подтверждаем email…", "success");
  setBusy($("#auth-forms"), true);
  try {
    await api("/auth/verify-email", jsonRequest("POST", { token }));
    showAuth("login", "Email подтверждён. Теперь войдите в аккаунт.", "success");
  } catch (error) {
    showAuth("login", friendlyError(error));
  } finally {
    setBusy($("#auth-forms"), false);
  }
  $(state.accountEmail ? "#login-password" : "#login-email").focus();
  return true;
}

async function resendVerification() {
  const button = $("#resend-verification");
  button.disabled = true;
  setInlineMessage($("#verification-message"));
  try {
    await api(
      "/auth/verification-token/refresh",
      jsonRequest("POST", { email: state.accountEmail }),
    );
    setInlineMessage(
      $("#verification-message"),
      "Новое письмо отправлено. Перейдите по ссылке из последнего письма.",
      "success",
    );
  } catch (error) {
    setInlineMessage($("#verification-message"), friendlyError(error));
  } finally {
    button.disabled = false;
  }
}

async function logout() {
  $("#logout").disabled = true;
  try {
    await api("/auth/logout", { method: "POST" });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) showError(friendlyError(error));
  } finally {
    $("#logout").disabled = false;
    showAuth("login");
  }
}

function reportError(error) {
  if (error instanceof ApiError && error.status === 401) {
    showAuth("login", "Сессия истекла. Войдите снова.");
    return;
  }
  showError(friendlyError(error));
}

// ---------- dates ----------

function browserTimeZone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function withTimeZone(path) {
  const zone = browserTimeZone();
  if (!zone) return path;
  return path + (path.includes("?") ? "&" : "?") + new URLSearchParams({ timezone: zone });
}

function todayKey() {
  return new Date().toLocaleDateString("sv-SE");
}

function dayKey(due) {
  return due.slice(0, 10);
}

function formatDay(key, options) {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(year, month - 1, day).toLocaleDateString("ru-RU", options);
}

function formatDue(due) {
  const day = formatDay(dayKey(due), { day: "numeric", month: "long", year: "numeric" });
  return due.includes("T") ? `${day}, ${due.slice(11, 16)}` : day;
}

function pill(label, kind) {
  return h("span", { class: `pill ${kind}` }, label);
}

// ---------- rendering: shell ----------

function render() {
  renderTabs();
  if (state.view === "calendar") renderCalendar();
  else if (state.view !== null) renderSubject();
  else {
    $("#view").replaceChildren(
      h("p", { class: "empty" }, "Создайте первый предмет, чтобы начать загружать материалы."),
    );
  }
}

function renderTabs() {
  $("#tabs").replaceChildren(
    ...state.subjects.map((subject) =>
      h(
        "button",
        {
          class: "tab" + (state.view === subject.id ? " active" : ""),
          onclick: () => openSubject(subject.id),
        },
        subject.name,
      ),
    ),
    h(
      "button",
      { class: "tab" + (state.view === "calendar" ? " active" : ""), onclick: openCalendar },
      "Календарь",
    ),
  );
}

// ---------- subjects ----------

async function openSubject(id) {
  clearTimeout(state.pollTimer);
  state.view = id;
  state.files = [];
  state.selectedFileId = null;
  state.card = null;
  render();
  await loadFiles();
  renderFiles();
  schedulePoll();
}

async function addSubject(event) {
  event.preventDefault();
  const input = $("#subject-name");
  const name = input.value.trim();
  if (!name) return;
  try {
    const subject = await api("/subjects", jsonRequest("POST", { name }));
    state.subjects.push(subject);
    input.value = "";
    await openSubject(subject.id);
  } catch (error) {
    reportError(error);
  }
}

async function removeSubject(subject) {
  if (!confirm(`Удалить предмет «${subject.name}» вместе со всеми файлами?`)) return;
  try {
    await api(`/subjects/${subject.id}`, { method: "DELETE" });
    state.subjects = state.subjects.filter((s) => s.id !== subject.id);
    if (state.subjects.length) await openSubject(state.subjects[0].id);
    else {
      clearTimeout(state.pollTimer);
      state.view = null;
      render();
    }
  } catch (error) {
    reportError(error);
  }
}

function renderSubject() {
  const subject = state.subjects.find((s) => s.id === state.view);
  $("#view").replaceChildren(
    h(
      "div",
      { class: "subject-head" },
      h("h2", {}, subject.name),
      h("button", { class: "btn danger", onclick: () => removeSubject(subject) }, "Удалить предмет"),
    ),
    uploadZone(),
    materialQuestionForm(subject.id),
    h(
      "div",
      { class: "split" },
      h("section", { class: "panel", id: "files-panel" }),
      h("section", { class: "panel", id: "card-panel" }),
    ),
  );
  renderFiles();
  renderCard();
}

function materialQuestionForm(subjectId) {
  const input = h("textarea", { name: "question", required: true, maxlength: 1000, rows: 2 });
  const submit = h("button", { type: "submit", class: "btn primary" }, "Спросить");
  const result = h("div", { class: "material-answer", "aria-live": "polite" });
  const form = h(
    "form",
    {
      class: "material-question",
      onsubmit: async (event) => {
        event.preventDefault();
        const question = input.value.trim();
        if (!question || submit.disabled) return;
        submit.disabled = true;
        result.textContent = "Ищем ответ в материалах…";
        try {
          const response = await api(
            `/subjects/${subjectId}/questions`,
            jsonRequest("POST", { question }),
          );
          result.replaceChildren(
            h("p", {}, response.answer || "В материалах предмета недостаточно данных для ответа."),
          );
          if (response.sources.length) {
            result.append(
              h(
                "ul",
                { class: "material-sources", "aria-label": "Источники" },
                response.sources.map((source) =>
                  h(
                    "li",
                    {},
                    h("strong", {},
                      `[${source.number}] ${source.filename} `,
                      materialSourceLink(source.file_id, source.page, source.start_ms)
                    ),
                    h("p", { class: "muted" }, source.excerpt),
                  ),
                ),
              ),
            );
          }
          if (response.unreadable_files) {
            result.append(
              h("p", { class: "muted" }, `Файлов без распознанного текста: ${response.unreadable_files}`),
            );
          }
        } catch (error) {
          result.textContent = friendlyError(error);
        } finally {
          submit.disabled = false;
        }
      },
    },
    h("label", { class: "field" }, h("span", {}, "Ваш вопрос"), input),
    submit,
  );
  return h(
    "section",
    { class: "panel materials-qa" },
    h("h3", {}, "Вопросы по материалам"),
    form,
    result,
  );
}

// ---------- files ----------

async function loadFiles() {
  const id = state.view;
  try {
    const files = await api(`/subjects/${id}/files`);
    if (state.view === id) state.files = files.reverse();
  } catch (error) {
    reportError(error);
  }
}

function uploadZone() {
  const input = h("input", {
    type: "file",
    accept: ".pdf,.mp3,.wav,.m4a,.mp4,.webm",
    multiple: true,
    onchange: () => {
      uploadFiles([...input.files]);
      input.value = "";
    },
  });
  const zone = h(
    "label",
    { class: "dropzone" },
    input,
    h("strong", {}, "Перетащите файл сюда или нажмите, чтобы выбрать"),
    h("span", { class: "muted" }, "PDF до 50 МиБ · MP3, WAV, M4A, MP4 и WebM до 1 ГиБ"),
  );
  zone.addEventListener("dragover", (event) => {
    event.preventDefault();
    zone.classList.add("dragging");
  });
  zone.addEventListener("dragleave", () => zone.classList.remove("dragging"));
  zone.addEventListener("drop", (event) => {
    event.preventDefault();
    zone.classList.remove("dragging");
    uploadFiles([...event.dataTransfer.files]);
  });
  return zone;
}

async function uploadFiles(files) {
  const subjectId = state.view;
  let last = null;
  for (const file of files) {
    if (!/\.(pdf|mp3|wav|m4a|mp4|webm)$/i.test(file.name)) {
      showError(`«${file.name}» неподдерживаемый формат`);
      continue;
    }
    const body = new FormData();
    body.append("file", file);
    try {
      last = await api(withTimeZone(`/subjects/${subjectId}/files`), { method: "POST", body });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) reportError(error);
      else showError(`${file.name}: ${friendlyError(error)}`);
    }
  }
  if (!last || state.view !== subjectId) return;
  await loadFiles();
  await selectFile(last.id);
}

function renderFiles() {
  const panel = $("#files-panel");
  if (!panel) return;
  const body = state.files.length
    ? h(
        "ul",
        { class: "file-list" },
        state.files.map((file) =>
          h(
            "li",
            {},
            h(
              "button",
              {
                class: "file-item" + (file.id === state.selectedFileId ? " selected" : ""),
                onclick: () => selectFile(file.id),
              },
              h("span", { class: "file-name" }, file.filename),
              h(
                "span",
                { class: "badges" },
                pill(FILE_STATUS[file.status] ?? file.status, file.status),
                file.doc_type ? pill(DOC_TYPES[file.doc_type] ?? file.doc_type, "type") : null,
              ),
            ),
          ),
        ),
      )
    : h("p", { class: "empty" }, "В этом предмете пока нет файлов.");
  panel.replaceChildren(h("h3", {}, "Файлы"), body);
}

async function selectFile(id) {
  state.selectedFileId = id;
  state.card = null;
  renderFiles();
  renderCard();
  await loadCard();
  renderCard();
  schedulePoll();
}

async function openFile(subjectId, fileId) {
  if (state.view !== subjectId) await openSubject(subjectId);
  await selectFile(fileId);
}

async function loadCard() {
  const id = state.selectedFileId;
  if (id == null) return;
  try {
    const card = await api(withTimeZone(`/files/${id}`));
    if (state.selectedFileId === id) state.card = card;
  } catch (error) {
    reportError(error);
  }
}

async function reprocess(fileId) {
  try {
    await api(`/files/${fileId}/reprocess`, { method: "POST" });
    await loadFiles();
    await loadCard();
    renderFiles();
    renderCard();
    schedulePoll();
  } catch (error) {
    reportError(error);
  }
}

// ---------- polling ----------

function schedulePoll() {
  clearTimeout(state.pollTimer);
  if (!$("#outage").open && state.files.some((file) => ACTIVE_STATUSES.has(file.status))) {
    state.pollTimer = setTimeout(poll, POLL_INTERVAL_MS);
  }
}

async function poll() {
  const viewId = state.view;
  if (viewId === null || viewId === "calendar") return;
  const selected = state.files.find((file) => file.id === state.selectedFileId);
  const selectedWasActive = Boolean(selected) && ACTIVE_STATUSES.has(selected.status);

  await loadFiles();
  if (state.view !== viewId) return;
  if (selectedWasActive) await loadCard();
  if (state.view !== viewId) return;

  renderFiles();
  if (selectedWasActive) renderPolledCard();
  schedulePoll();
}

function renderPolledCard() {
  const manualDeadline = $("#card-panel .manual-deadline");
  if (!manualDeadline?.open) {
    renderCard();
    return;
  }
  if (manualDeadline.dataset.renderOnClose) return;

  manualDeadline.dataset.renderOnClose = "true";
  manualDeadline.addEventListener("toggle", () => {
    if (manualDeadline.open) return;
    delete manualDeadline.dataset.renderOnClose;
    renderCard();
  });
}

// ---------- file card ----------

function renderCard() {
  const panel = $("#card-panel");
  if (!panel) return;
  const card = state.card;
  if (!card) {
    const text =
      state.selectedFileId == null
        ? "Выберите файл слева, чтобы увидеть конспект и дедлайны."
        : "Загружаю…";
    panel.replaceChildren(h("p", { class: "empty" }, text));
    return;
  }

  const { file, summary, deadlines } = card;
  const active = ACTIVE_STATUSES.has(file.status);
  const existingManualDeadlineForm = panel.querySelector(".manual-deadline");
  const parts = [
    h(
      "div",
      { class: "card-head" },
      h("h3", {}, file.filename),
      h(
        "div",
        { class: "badges" },
        file.doc_type ? pill(DOC_TYPES[file.doc_type] ?? file.doc_type, "type") : null,
        pill(FILE_STATUS[file.status] ?? file.status, file.status),
      ),
      active
        ? null
        : h("button", { class: "btn", onclick: () => reprocess(file.id) }, "Обработать заново"),
    ),
  ];

  if (active) {
    parts.push(h("p", { class: "progress" }, h("span", { class: "spinner" }), "Агент читает файл…"));
  }
  if (["error", "failed"].includes(file.status)) {
    parts.push(h("p", { class: "error-box" }, file.error || "Не удалось обработать файл."));
  }
  if (summary) {
    parts.push(
      h(
        "div",
        { class: "section" },
        h("h4", {}, "Конспект"),
        summary.text.split("\n\n").map((paragraph) => h("p", { class: "summary" }, paragraph)),
        summary.key_terms.length
          ? h("div", { class: "terms" }, summary.key_terms.map((term) => pill(term, "type")))
          : null,
      ),
    );
  }
  parts.push(
    h(
      "div",
      { class: "section" },
      h("h4", {}, "Дедлайны и требования"),
      deadlines.map((d) => deadlineItem(d, onDeadlineSaved)),
      deadlines.length || active ? null : h("p", { class: "muted" }, emptyDeadlinesText(file)),
      existingManualDeadlineForm ||
        manualDeadlineForm({ subjectId: file.subject_id, fileId: file.id, onCreated: onDeadlineSaved }),
    ),
  );
  panel.replaceChildren(...parts);
}

function emptyDeadlinesText(file) {
  return ["error", "failed"].includes(file.status)
    ? "Автоматически извлечь дедлайны не удалось. Добавьте их вручную."
    : "В этом документе дедлайнов не найдено. Если они есть, добавьте их вручную.";
}

async function onDeadlineSaved() {
  await loadCard();
  renderCard();
}

// ---------- deadlines ----------

function materialSourceLink(fileId, page, startMs) {
  if (!fileId) return null;
  let label;
  let fragment;
  if (startMs != null) {
    const seconds = Math.floor(startMs / 1000);
    label = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    fragment = `t=${startMs / 1000}`;
  } else if (page != null) {
    label = `стр. ${page}`;
    fragment = `page=${page}`;
  } else {
    return null;
  }
  return h("a", {
    href: `/api/files/${fileId}/source#${fragment}`, target: "_blank", rel: "noopener",
  }, label);
}

function deadlineItem(deadline, onSaved, { withSubject = false } = {}) {
  const subject = state.subjects.find((s) => s.id === deadline.subject_id);
  return h(
    "article",
    { class: "deadline" },
    h(
      "div",
      { class: "deadline-head" },
      h("h4", {}, deadline.title),
      deadline.due_date ? h("span", { class: "due" }, formatDue(deadline.due_date)) : null,
      pill(DEADLINE_STATUS[deadline.status] ?? deadline.status, deadline.status),
    ),
    withSubject && subject ? h("p", { class: "muted" }, subject.name) : null,
    deadline.date_note ? h("p", { class: "note" }, `В документе: «${deadline.date_note}»`) : null,
    deadline.requirements.length
      ? h("ul", { class: "requirements" }, deadline.requirements.map((req) => h("li", {}, req)))
      : null,
    h(
      "p",
      { class: "source" },
      deadline.is_manual
        ? "Добавлен вручную"
        : ["Источник: ", materialSourceLink(
            deadline.file_id, deadline.source_page, deadline.source_start_ms,
          )],
    ),
    deadline.source_quote ? h("blockquote", {}, deadline.source_quote) : null,
    deadline.related_files.length
      ? h(
          "p",
          { class: "related" },
          "Пригодятся: ",
          deadline.related_files.flatMap((file, index) => [
            index ? ", " : null,
            h(
              "button",
              { class: "link", onclick: () => openFile(file.subject_id, file.id) },
              file.filename,
            ),
          ]),
        )
      : null,
    withSubject && deadline.file_id
      ? h(
          "p",
          {},
          h(
            "button",
            { class: "link", onclick: () => openFile(deadline.subject_id, deadline.file_id) },
            "Открыть материал",
          ),
        )
      : null,
    h(
      "div",
      { class: "deadline-actions" },
      dateEditor(deadline, onSaved),
      h(
        "button",
        { class: "btn danger", onclick: () => removeDeadline(deadline, onSaved) },
        "Удалить",
      ),
    ),
  );
}

async function removeDeadline(deadline, onDeleted) {
  const hint = deadline.is_manual
    ? ""
    : "\nЕсли запустить повторную обработку файла, агент может найти его снова.";
  if (!confirm(`Удалить дедлайн «${deadline.title}»?${hint}`)) return;
  try {
    await api(`/deadlines/${deadline.id}`, { method: "DELETE" });
    await onDeleted();
  } catch (error) {
    reportError(error);
  }
}

function manualDeadlineForm({ subjectId = null, fileId = null, subjects = null, onCreated }) {
  const subjectSelect = subjects
    ? h(
        "select",
        { required: true },
        subjects.map((subject) =>
          h("option", { value: subject.id, selected: subject.id === subjectId }, subject.name),
        ),
      )
    : null;
  const titleInput = h("input", {
    type: "text",
    maxlength: 512,
    placeholder: "Например, Сдать лабораторную №2",
    required: true,
  });
  const dateInput = h("input", { type: "date", required: true });
  const timeInput = h("input", { type: "time" });
  const requirementsInput = h("textarea", {
    rows: 3,
    placeholder: "Требования, по одному на строку (необязательно)",
  });
  const details = h("details", { class: "editor manual-deadline" });

  const form = h(
    "form",
    {
      class: "manual-form",
      onsubmit: async (event) => {
        event.preventDefault();
        const title = titleInput.value.trim();
        if (!title) {
          showError("Укажите название дедлайна");
          return;
        }
        const body = {
          subject_id: subjectSelect ? subjectSelect.value : subjectId,
          file_id: fileId,
          title,
          due_date: dateInput.value + (timeInput.value ? `T${timeInput.value}` : ""),
          requirements: requirementsInput.value
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean),
        };
        setBusy(form, true);
        try {
          await api(withTimeZone("/deadlines"), jsonRequest("POST", body));
          form.reset();
          details.open = false;
          await onCreated();
        } catch (error) {
          reportError(error);
        } finally {
          setBusy(form, false);
        }
      },
    },
    subjectSelect ? h("label", { class: "field-inline" }, h("span", {}, "Предмет"), subjectSelect) : null,
    h("label", { class: "field-inline" }, h("span", {}, "Название"), titleInput),
    h(
      "div",
      { class: "editor-form" },
      h("label", { class: "field-inline" }, h("span", {}, "Дата"), dateInput),
      h("label", { class: "field-inline" }, h("span", {}, "Время"), timeInput),
    ),
    h("label", { class: "field-inline" }, h("span", {}, "Требования"), requirementsInput),
    h("button", { class: "btn primary", type: "submit" }, "Добавить дедлайн"),
  );

  details.append(h("summary", {}, "+ Добавить дедлайн вручную"), form);
  return details;
}

function dateEditor(deadline, onSaved) {
  const due = deadline.due_date;
  const dateInput = h("input", { type: "date", value: due ? dayKey(due) : "" });
  const timeInput = h("input", {
    type: "time",
    value: due && due.includes("T") ? due.slice(11, 16) : "",
  });

  async function save(dueDate) {
    try {
      await api(
        withTimeZone(`/deadlines/${deadline.id}`),
        jsonRequest("PATCH", {
          due_date: dueDate,
          status: dueDate ? "confirmed" : "undefined",
        }),
      );
      await onSaved();
    } catch (error) {
      reportError(error);
    }
  }

  return h(
    "details",
    { class: "editor" },
    h("summary", {}, "Изменить дату"),
    h(
      "form",
      {
        class: "editor-form",
        onsubmit: (event) => {
          event.preventDefault();
          if (!dateInput.value) {
            showError("Укажите дату");
            return;
          }
          save(dateInput.value + (timeInput.value ? `T${timeInput.value}` : ""));
        },
      },
      dateInput,
      timeInput,
      h("button", { class: "btn primary", type: "submit" }, "Сохранить"),
      h("button", { class: "btn", type: "button", onclick: () => save(null) }, "Очистить дату"),
    ),
  );
}

// ---------- calendar ----------

async function openCalendar() {
  clearTimeout(state.pollTimer);
  state.view = "calendar";
  render();
}

function renderCalendar() {
  const filter = state.calendarFilter;
  const select = h(
    "select",
    {
      onchange: (event) => {
        state.calendarFilter = event.target.value;
        renderCalendar();
      },
    },
    h("option", { value: "" }, "Все предметы"),
    state.subjects.map((subject) =>
      h("option", { value: subject.id, selected: String(subject.id) === filter }, subject.name),
    ),
  );
  const exportUrl = withTimeZone(`${API}/calendar.ics${filter ? `?subject_id=${filter}` : ""}`);

  $("#view").replaceChildren(
    h(
      "div",
      { class: "subject-head" },
      h("h2", {}, "Календарь дедлайнов"),
      h("span", { class: "muted" }, browserTimeZone()),
      h(
        "div",
        { class: "head-actions" },
        select,
        h("a", { class: "btn primary", href: exportUrl, download: "studyhub.ics" }, "Экспорт в .ics"),
      ),
    ),
    state.subjects.length
      ? manualDeadlineForm({
          subjects: state.subjects,
          subjectId: filter || state.subjects[0].id,
          onCreated: refreshCalendar,
        })
      : null,
    h("div", { id: "calendar-list" }),
  );
  refreshCalendar();
}

async function refreshCalendar() {
  try {
    const query = state.calendarFilter ? `?subject_id=${state.calendarFilter}` : "";
    const deadlines = await api(withTimeZone(`/deadlines${query}`));
    const box = $("#calendar-list");
    if (state.view !== "calendar" || !box) return;
    box.replaceChildren(...calendarSections(deadlines));
  } catch (error) {
    reportError(error);
  }
}

function calendarSections(deadlines) {
  if (!deadlines.length) {
    return [
      h(
        "p",
        { class: "empty" },
        "Дедлайнов пока нет. Загрузите задания или правила курса, и они появятся здесь, либо добавьте дедлайн вручную.",
      ),
    ];
  }

  const dated = deadlines
    .filter((d) => d.due_date)
    .sort((a, b) => a.due_date.localeCompare(b.due_date));
  const undated = deadlines.filter((d) => !d.due_date);

  const groups = new Map();
  for (const deadline of dated) {
    const key = dayKey(deadline.due_date);
    groups.set(key, [...(groups.get(key) ?? []), deadline]);
  }

  const today = todayKey();
  const sections = [...groups].map(([key, items]) =>
    h(
      "section",
      { class: "day" + (key < today ? " overdue" : key === today ? " today" : "") },
      h(
        "h3",
        {},
        formatDay(key, { weekday: "long", day: "numeric", month: "long", year: "numeric" }),
        key < today ? pill("Просрочено", "error") : null,
        key === today ? pill("Сегодня", "today") : null,
      ),
      items.map((d) => deadlineItem(d, refreshCalendar, { withSubject: true })),
    ),
  );

  if (undated.length) {
    sections.push(
      h(
        "section",
        { class: "day undated" },
        h("h3", {}, "Дата не определена"),
        h(
          "p",
          { class: "muted" },
          "В документах нет точной даты. Уточните её и впишите вручную.",
        ),
        undated.map((d) => deadlineItem(d, refreshCalendar, { withSubject: true })),
      ),
    );
  }
  return sections;
}

// ---------- account access ----------

function hideToken() {
  $("#token-value").value = "";
  $("#token-reveal").classList.add("hidden");
  $("#token-form").classList.remove("hidden");
  $("#token-copy").textContent = "Копировать";
}

async function refreshAccess() {
  const list = $("#token-list");
  try {
    const tokens = await api("/auth/tokens");
    list.replaceChildren();
    if (!tokens.length) list.textContent = "Пока нет токенов.";
    for (const token of tokens) {
      const expires = new Date(token.expires_at);
      const validity = expires <= new Date() ? "Срок истёк" : "До " + expires.toLocaleString("ru-RU");
      const revoke = h("button", { class: "btn danger", type: "button" }, "Отозвать");
      revoke.onclick = async () => {
        if (!confirm("Отозвать токен «" + token.name + "»?")) return;
        revoke.disabled = true;
        try {
          await api("/auth/tokens/" + token.id, { method: "DELETE" });
          hideToken();
          setInlineMessage($("#access-message"), "Доступ отозван.", "success");
          await refreshAccess();
        } catch (error) {
          revoke.disabled = false;
          setInlineMessage($("#access-message"), friendlyError(error));
        }
      };
      list.append(h("div", { class: "access-actions" },
        h("div", {}, h("strong", {}, token.name), h("p", { class: "access-note" }, validity)),
        revoke,
      ));
    }
  } catch (error) {
    setInlineMessage($("#access-message"), friendlyError(error));
  }
}

function setupAccess() {
  const dialog = $("#access-dialog");
  $("#access").onclick = () => {
    setInlineMessage($("#access-message"));
    $("#token-list").textContent = "Загрузка…";
    dialog.showModal();
    refreshAccess();
  };
  $("#access-close").onclick = () => dialog.close();
  dialog.onclose = () => {
    hideToken();
    $("#token-form").reset();
    $("#token-list").replaceChildren();
  };
  $("#token-hide").onclick = hideToken;
  $("#token-copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("#token-value").value);
      $("#token-copy").textContent = "Скопировано";
    } catch {
      $("#token-value").select();
      $("#token-copy").textContent = "Скопируйте выделенный текст";
    }
  };
  $("#token-form").onsubmit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    setInlineMessage($("#access-message"));
    setBusy(form, true);
    try {
      const result = await api("/auth/tokens", jsonRequest("POST", {
        name: $("#token-name").value.trim(), expires_in_days: Number($("#token-days").value),
      }));
      if (!dialog.open) return;
      form.reset();
      form.classList.add("hidden");
      $("#token-reveal").classList.remove("hidden");
      $("#token-value").value = result.token;
      $("#token-value").select();
      await refreshAccess();
    } catch (error) {
      setInlineMessage($("#access-message"), friendlyError(error));
    } finally {
      setBusy(form, false);
    }
  };
}

// ---------- start ----------

async function init() {
  $("#add-subject").addEventListener("submit", addSubject);
  $("#login-tab").addEventListener("click", () => setAuthMode("login"));
  $("#register-tab").addEventListener("click", () => setAuthMode("register"));
  $("#login-form").addEventListener("submit", login);
  $("#register-form").addEventListener("submit", register);
  window.addEventListener("hashchange", verifyEmailFromLink);
  $("#resend-verification").addEventListener("click", resendVerification);
  $("#back-to-login").addEventListener("click", () => showAuth("login"));
  setupAccess();
  $("#logout").addEventListener("click", logout);
  $("#login-email").value = state.accountEmail;
  if (await verifyEmailFromLink()) return;
  try {
    const user = await api("/auth/me");
    await enterApp(user);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) showAuth("login");
    else showAuth("login", friendlyError(error));
  }
}

init();
