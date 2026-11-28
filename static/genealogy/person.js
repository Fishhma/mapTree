// Страница человека: вкладки, сохранение без перезагрузки, строки «Других сведений», материалы.
//
// Вкладки — это #about / #sources / #memories в адресе: каждое переключение — запись
// в истории браузера, поэтому «Назад» возвращает на прежнюю вкладку, а с первой — к древу.
// Сохранение идёт через fetch: сервер присылает готовый HTML вкладки «О человеке»,
// новых записей в истории не появляется.

const TABS = ["about", "sources", "memories"];

function showTab() {
  const name = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "about";
  document.querySelectorAll("[data-pane]").forEach((pane) => { pane.hidden = pane.dataset.pane !== name; });
  document.querySelectorAll("[data-tab]").forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active);
  });
}
addEventListener("hashchange", showTab);
showTab();

// «О человеке» открывается без #: клик по ней не должен плодить записи «/» и «#about» подряд.
document.querySelector('[data-tab="about"]').addEventListener("click", (e) => {
  if (!location.hash || location.hash === "#about") e.preventDefault();
});

// ---------- сохранение и удаление ----------
document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!form.matches("form.edit, form.confirm")) return;
  e.preventDefault();
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  let data;
  try {
    const res = await fetch(location.pathname, {
      method: "POST", body: new FormData(form), headers: { "X-Requested-With": "fetch" },
    });
    data = await res.json();
  } catch {
    data = { status: "error", message: gettext("Сервер не отвечает. Изменения не сохранены.") };
  }
  button.disabled = false;

  if (data.status === "deleted") {
    location.replace(data.redirect);          // удалённого человека в истории не оставляем
    return;
  }
  if (form.matches(".confirm") || !data.about) {
    const error = form.querySelector(".error") || form.appendChild(document.createElement("p"));
    error.className = "error";
    error.textContent = data.message;
    error.hidden = false;
    return;
  }
  document.getElementById("person-header").innerHTML = data.header;
  document.getElementById("pane-about").innerHTML = data.about;
  document.title = document.querySelector("#person-header h1").textContent.replace(/\s+/g, " ").trim()
    + " · " + document.title.split(" · ").pop();
  const notice = document.querySelector("#pane-about .notice");
  if (notice) {
    notice.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    notice.focus({ preventScroll: true });
  }
});

// ---------- «Другие сведения»: добавление строки ----------
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-add-row]");
  if (!button) return;
  const box = button.closest("[data-formset]");
  const prefix = box.dataset.formset;
  const total = box.querySelector(`input[name="${prefix}-TOTAL_FORMS"]`);
  const html = box.querySelector("template").innerHTML.replaceAll("__prefix__", total.value);
  total.value = Number(total.value) + 1;
  box.querySelector(".rows-empty")?.remove();
  box.querySelector(".rows-list").insertAdjacentHTML("beforeend", html);
  box.querySelector(".rows-list .row:last-child select, .rows-list .row:last-child input:not([type=hidden])")?.focus();
});

// ---------- «Добавить» в «Источниках» и «Воспоминаниях» ----------
const IMAGE_EXT = /\.(jpe?g|png|gif|webp|tiff?|bmp)$/i;

function resetMaterialForm(form) {
  form.reset();
  showChosenFile(form, null);
  form.querySelector(".error").hidden = true;
  form.querySelector(".upload-progress").hidden = true;
}

function materialError(form, text) {
  const error = form.querySelector(".error");
  error.textContent = text;
  error.hidden = !text;
}

function fileSize(bytes) {
  const number = (n) => n.toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: 1 });
  return bytes >= 1048576
    ? interpolate(gettext("%s МБ"), [number(bytes / 1048576)])
    : interpolate(gettext("%s КБ"), [number(Math.max(1, Math.round(bytes / 1024)))]);
}

// Выбранный файл: миниатюра, имя, размер. Название по умолчанию — имя файла (его можно поменять).
function showChosenFile(form, file) {
  const zone = form.querySelector("[data-dropzone]");
  const preview = zone.querySelector(".preview");
  if (preview.src) URL.revokeObjectURL(preview.src);
  preview.removeAttribute("src");
  zone.querySelector(".drop-empty").hidden = !!file;
  zone.querySelector(".drop-chosen").hidden = !file;
  if (!file) return;
  preview.hidden = false;
  preview.onerror = () => { preview.hidden = true; };   // TIFF браузер не показывает — останется имя файла
  preview.src = URL.createObjectURL(file);
  zone.querySelector(".file-name").textContent = file.name;
  zone.querySelector(".file-size").textContent = fileSize(file.size);
  const title = form.querySelector("[name=title]");
  if (!title.value.trim()) title.value = file.name.replace(/\.[^.]+$/, "");
}

// Файл из окна выбора или перетащенный: только один и только изображение.
function takeFile(form, files) {
  if (!files.length) return;
  if (files.length > 1) return materialError(form, gettext("Можно добавить только один файл."));
  if (!IMAGE_EXT.test(files[0].name)) {
    return materialError(form, gettext("Можно загрузить только изображение: JPG, PNG, GIF, WEBP, TIFF или BMP."));
  }
  const input = form.querySelector("input[type=file]");
  if (input.files[0] !== files[0]) {
    const transfer = new DataTransfer();
    transfer.items.add(files[0]);
    input.files = transfer.files;
  }
  materialError(form, "");
  showChosenFile(form, files[0]);
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-add-material]")) {
    const dialog = e.target.closest("[data-pane]").querySelector("dialog.add-material");
    resetMaterialForm(dialog.querySelector("form"));
    dialog.showModal();
  }
  if (e.target.closest("[data-replace-file]")) e.target.closest("form").querySelector("input[type=file]").click();
  if (e.target.closest("[data-close-dialog]")) e.target.closest("dialog").close();
});

document.addEventListener("change", (e) => {
  if (e.target.matches(".material-form input[type=file]")) takeFile(e.target.form, e.target.files);
});

// Перетаскивание: файл можно бросить на зону или на всё окно добавления.
for (const type of ["dragenter", "dragover", "dragleave", "drop"]) {
  document.addEventListener(type, (e) => {
    const dialog = e.target.closest?.("dialog.add-material");
    if (!dialog || !e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    const zone = dialog.querySelector("[data-dropzone]");
    if (type === "dragenter" || type === "dragover") {
      e.dataTransfer.dropEffect = "copy";
      zone.classList.add("dragover");
    } else if (type === "drop" || !dialog.contains(e.relatedTarget)) {
      zone.classList.remove("dragover");
    }
    if (type === "drop") takeFile(dialog.querySelector("form"), e.dataTransfer.files);
  });
}

// Отправка с полосой загрузки: большие сканы грузятся заметное время (fetch прогресс не сообщает).
function upload(form, onProgress) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => resolve(xhr.response ||
      { status: "error", message: gettext("Сервер ответил ошибкой. Материал не добавлен.") });
    xhr.onerror = () => resolve({ status: "error", message: gettext("Сервер не отвечает. Материал не добавлен.") });
    xhr.send(new FormData(form));
  });
}

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!form.matches(".material-form")) return;
  e.preventDefault();
  if (!form.querySelector("input[type=file]").files.length) {
    return materialError(form, gettext("Выберите изображение."));
  }
  const button = form.querySelector("button[type=submit]");
  const progress = form.querySelector(".upload-progress");
  const bar = progress.querySelector(".bar");
  button.disabled = true;
  materialError(form, "");
  bar.style.width = "0";
  progress.hidden = false;
  const data = await upload(form, (part) => { bar.style.width = `${Math.round(part * 100)}%`; });
  button.disabled = false;
  progress.hidden = true;
  if (data.status !== "success") return materialError(form, data.message);
  form.closest("dialog").close();
  const pane = document.getElementById(`pane-${data.tab}`);
  pane.innerHTML = data.html;
  document.querySelector(`[data-count="${data.tab}"]`).textContent = data.count;
  pane.querySelector(".notice")?.focus();
});

// ---------- Удаление материала с карточки ----------
// Одно окно на страницу: название и «есть ещё у…» подставляются из кнопки на карточке.
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-delete-material]");
  if (!button) return;
  const dialog = document.querySelector("dialog.delete-material");
  const form = dialog.querySelector("form");
  form.action = button.dataset.url;
  form.dataset.shared = button.dataset.others ? "yes" : "no";
  form.querySelector(".material-name").textContent = button.dataset.title;
  form.querySelector(".others").textContent = button.dataset.others;
  materialError(form, "");
  dialog.showModal();
  form.querySelector(button.dataset.others ? "button.primary" : "[data-close-dialog]").focus();
});

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!form.matches(".delete-material-form")) return;
  e.preventDefault();
  const buttons = form.querySelectorAll("button");
  buttons.forEach((b) => { b.disabled = true; });
  let data;
  try {
    const res = await fetch(form.action, {
      method: "POST", body: new FormData(form, e.submitter), headers: { "X-Requested-With": "fetch" },
    });
    data = await res.json();
  } catch {
    data = { status: "error", message: gettext("Сервер не отвечает. Материал не удалён.") };
  }
  buttons.forEach((b) => { b.disabled = false; });
  if (data.status !== "success") return materialError(form, data.message);
  form.closest("dialog").close();
  const pane = document.getElementById(`pane-${data.tab}`);
  pane.innerHTML = data.html;
  document.querySelector(`[data-count="${data.tab}"]`).textContent = data.count;
  pane.querySelector(".notice")?.focus();
});

// ---------- Просмотр материала ----------
// Сразу показывается превью (оно уже загружено), поверх него — оригинал, когда догрузится.
// Колесо — масштаб к курсору, перетаскивание — сдвиг, двойной щелчок — целиком / 100 %.
const viewer = document.querySelector("dialog.viewer");
if (viewer) {
  const stage = viewer.querySelector(".viewer-stage");
  const img = stage.querySelector("img");
  const status = viewer.querySelector(".viewer-status");
  const view = { scale: 1, x: 0, y: 0, fit: 1 };
  let loading = null;

  const apply = () => { img.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})`; };

  function fit() {
    const w = img.naturalWidth, h = img.naturalHeight;
    if (!w || !h) return;
    view.fit = Math.min(stage.clientWidth / w, stage.clientHeight / h, 1);
    view.scale = view.fit;
    view.x = (stage.clientWidth - w * view.scale) / 2;
    view.y = (stage.clientHeight - h * view.scale) / 2;
    apply();
  }

  function zoom(factor, cx = stage.clientWidth / 2, cy = stage.clientHeight / 2) {
    const scale = Math.min(Math.max(view.scale * factor, view.fit * 0.5), 8);
    view.x = cx - (cx - view.x) * (scale / view.scale);
    view.y = cy - (cy - view.y) * (scale / view.scale);
    view.scale = scale;
    apply();
  }

  // Подменить картинку, не сбив масштаб: оригинал крупнее превью, поэтому масштаб пересчитывается.
  function swap(src) {
    const before = img.naturalWidth * view.scale;
    img.onload = () => {
      view.fit = Math.min(stage.clientWidth / img.naturalWidth, stage.clientHeight / img.naturalHeight, 1);
      view.scale = before / img.naturalWidth;
      apply();
    };
    img.src = src;
  }

  document.addEventListener("click", (e) => {
    const link = e.target.closest(".material-img[data-view]");
    if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    const preview = link.querySelector("img");
    viewer.querySelector("#viewer-title").textContent = link.dataset.title;
    viewer.querySelector("[data-original]").href = link.href;
    img.alt = link.dataset.title;
    viewer.showModal();
    img.onload = fit;
    img.src = preview.currentSrc || preview.src;
    if (img.complete) fit();
    status.textContent = gettext("Загрузка оригинала…");
    const full = new Image();
    loading = full;
    full.onload = () => {
      if (loading !== full) return;
      swap(full.src);
      status.textContent = interpolate(gettext("%s × %s пикс."), [full.naturalWidth, full.naturalHeight]);
    };
    full.onerror = () => { if (loading === full) status.textContent = gettext("Оригинал не загрузился."); };
    full.src = link.dataset.view;
  });

  viewer.addEventListener("close", () => { loading = null; img.removeAttribute("src"); });
  viewer.addEventListener("click", (e) => {
    const button = e.target.closest("[data-zoom]");
    if (!button) return;
    if (button.dataset.zoom === "fit") fit();
    else zoom(button.dataset.zoom === "in" ? 1.4 : 1 / 1.4);
  });
  viewer.addEventListener("keydown", (e) => {
    if (e.key === "+" || e.key === "=") zoom(1.4);
    else if (e.key === "-") zoom(1 / 1.4);
    else if (e.key === "0") fit();
  });
  stage.addEventListener("wheel", (e) => {
    e.preventDefault();
    const box = stage.getBoundingClientRect();
    zoom(Math.exp(-e.deltaY * 0.0015), e.clientX - box.left, e.clientY - box.top);
  }, { passive: false });
  stage.addEventListener("dblclick", (e) => {
    const box = stage.getBoundingClientRect();
    if (view.scale > view.fit * 1.05) fit();
    else zoom(Math.max(1, view.fit * 2) / view.scale, e.clientX - box.left, e.clientY - box.top);
  });

  let drag = null;
  stage.addEventListener("pointerdown", (e) => {
    drag = { x: e.clientX - view.x, y: e.clientY - view.y };
    stage.setPointerCapture(e.pointerId);
    stage.classList.add("dragging");
  });
  stage.addEventListener("pointermove", (e) => {
    if (!drag) return;
    view.x = e.clientX - drag.x;
    view.y = e.clientY - drag.y;
    apply();
  });
  const stop = () => { drag = null; stage.classList.remove("dragging"); };
  stage.addEventListener("pointerup", stop);
  stage.addEventListener("pointercancel", stop);
  addEventListener("resize", () => viewer.open && fit());
}
