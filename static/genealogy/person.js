// Страница человека: вкладки, просмотр и правка, сохранение без перезагрузки, строки «Других сведений»,
// материалы.
//
// Вкладки — это #about / #sources / #memories в адресе: каждое переключение — запись
// в истории браузера, поэтому «Назад» возвращает на прежнюю вкладку, а с первой — к древу.
// Сохранение идёт через fetch: сервер присылает готовый HTML вкладки «О человеке»,
// новых записей в истории не появляется.

const TABS = ["about", "sources", "memories"];
const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const TOUCH_ONLY = "(hover: none) and (pointer: coarse)";       // телефон, планшет: мыши нет

function showTab() {
  const name = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "about";
  document.querySelectorAll("[data-pane]").forEach((pane) => { pane.hidden = pane.dataset.pane !== name; });
  document.querySelectorAll("[data-tab]").forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active);
    // Узкий экран: если вкладки не помещаются, выбранная прокручивается в видимую часть полосы.
    const bar = tab.parentElement;
    if (active && (tab.offsetLeft < bar.scrollLeft
                   || tab.offsetLeft + tab.offsetWidth > bar.scrollLeft + bar.clientWidth)) {
      bar.scrollLeft = tab.offsetLeft - 12;
    }
  });
}
addEventListener("hashchange", showTab);
showTab();

// «О человеке» открывается без #: клик по ней не должен плодить записи «/» и «#about» подряд.
document.querySelector('[data-tab="about"]').addEventListener("click", (e) => {
  if (!location.hash || location.hash === "#about") e.preventDefault();
});

// ---------- «О человеке»: сначала просмотр, правка — по кнопке ----------
// pristine — копия формы в сохранённом виде (для «Отмены»), baseline — та же форма одной строкой:
// если строка нынешней формы другая, есть несохранённые правки.
const aboutPane = document.getElementById("pane-about");
let pristine = null;
let baseline = "";
let leaving = false;          // страницу покидаем сами (человек удалён) — не спрашивать

const aboutBox = () => aboutPane.querySelector(".about");
const editForm = () => aboutPane.querySelector("form.edit");
const formState = (form) => new URLSearchParams(new FormData(form)).toString();

function rememberSaved() {
  const form = editForm();
  if (!form) return;
  pristine = form.cloneNode(true);
  baseline = formState(form);
}

function isDirty() {
  const box = aboutBox(), form = editForm();
  return !!box && !!form && box.dataset.mode === "edit" && formState(form) !== baseline;
}

function setMode(mode) {
  const box = aboutBox();
  box.dataset.mode = mode;
  // ?edit=1 (вход в правку без JS) больше не нужен: обновление страницы не должно открывать форму снова.
  if (location.search) history.replaceState(history.state, "", location.pathname + location.hash);
  if (mode === "edit") {
    const form = editForm();
    form.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
    // Фокус на заголовок, а не на поле: на телефоне поле сразу открыло бы клавиатуру.
    form.querySelector("#edit-title")?.focus({ preventScroll: true });
  } else {
    box.querySelector("[data-edit-start]")?.focus();
  }
}

function cancelEdit() {
  if (isDirty() && !confirm(gettext("Отменить несохранённые изменения?"))) return;
  if (pristine) editForm().replaceWith(pristine.cloneNode(true));
  aboutPane.querySelectorAll(".notice.error").forEach((n) => n.remove());
  setMode("view");
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-edit-start]")) {
    e.preventDefault();
    setMode("edit");
  } else if (e.target.closest("[data-edit-cancel]")) {
    e.preventDefault();
    cancelEdit();
  }
});

// Уход со страницы (к древу, закрытие вкладки, «Назад» с первой вкладки) с несохранёнными правками.
addEventListener("beforeunload", (e) => {
  if (leaving || !isDirty()) return;
  e.preventDefault();
  e.returnValue = "";
});

rememberSaved();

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
    leaving = true;
    location.replace(data.redirect);          // удалённого человека в истории не оставляем
    return;
  }
  if (form.matches(".confirm") || !data.about) {
    const error = form.querySelector(".error") || form.appendChild(document.createElement("p"));
    error.className = "error";
    error.setAttribute("role", "alert");
    error.textContent = data.message;
    error.hidden = false;
    return;
  }
  document.getElementById("person-header").innerHTML = data.header;
  aboutPane.innerHTML = data.about;
  document.title = document.querySelector("#person-header h1").textContent.replace(/\s+/g, " ").trim()
    + " · " + document.title.split(" · ").pop();
  // Сохранено — новая точка отсчёта для «Отмены». Ошибка — форма остаётся открытой с введённым,
  // а «Отмена» по-прежнему вернёт сохранённое.
  if (data.status !== "error") {
    rememberSaved();
    // ?edit=1 больше не нужен: обновление страницы после сохранения не должно открывать форму.
    if (location.search) history.replaceState(history.state, "", location.pathname + location.hash);
  }
  const notice = aboutPane.querySelector(".notice");
  const target = data.status === "error" ? aboutPane.querySelector(".errorlist") || notice : notice;
  notice?.focus({ preventScroll: true });
  target?.scrollIntoView({ block: "center", behavior: reducedMotion() ? "auto" : "smooth" });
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
// Выбранный файл хранится в form.chosenFile: он может прийти из окна выбора, с камеры
// или перетаскиванием — в отправку его кладёт JS.
const IMAGE_EXT = /\.(jpe?g|png|gif|webp|tiff?|bmp)$/i;
const TYPE_EXT = { "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
                   "image/tiff": ".tif", "image/bmp": ".bmp" };

// Имя для сервера: у снимка с камеры расширения может не быть — берём его из типа файла.
function uploadName(file) {
  if (IMAGE_EXT.test(file.name)) return file.name;
  return (file.name || "photo") + (TYPE_EXT[file.type] || "");
}

function resetMaterialForm(form) {
  form.reset();
  form.chosenFile = null;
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

// Выбранный файл: миниатюра, имя, размер. Название по умолчанию — имя файла (его можно поменять),
// у снимка с камеры имя бессмысленное («image.jpg») — тогда «Фото <дата>».
function showChosenFile(form, file, fromCamera = false) {
  const zone = form.querySelector("[data-dropzone]");
  const preview = zone.querySelector(".preview");
  if (preview.src) URL.revokeObjectURL(preview.src);
  preview.removeAttribute("src");
  zone.querySelector(".drop-start").hidden = !!file;
  zone.querySelector(".drop-chosen").hidden = !file;
  if (!file) return;
  preview.hidden = false;
  preview.onerror = () => { preview.hidden = true; };   // TIFF браузер не показывает — останется имя файла
  preview.src = URL.createObjectURL(file);
  zone.querySelector(".file-name").textContent = file.name;
  zone.querySelector(".file-size").textContent = fileSize(file.size);
  const title = form.querySelector("[name=title]");
  if (!title.value.trim()) {
    title.value = fromCamera
      ? interpolate(gettext("Фото %s"), [new Date().toLocaleDateString(document.documentElement.lang || undefined)])
      : file.name.replace(/\.[^.]+$/, "");
  }
}

// Файл из окна выбора, с камеры или перетащенный: только один и только изображение.
function takeFile(form, files, fromCamera = false) {
  if (!files.length) return;
  if (files.length > 1) return materialError(form, gettext("Можно добавить только один файл."));
  if (!IMAGE_EXT.test(uploadName(files[0]))) {
    return materialError(form, gettext("Можно загрузить только изображение: JPG, PNG, GIF, WEBP, TIFF или BMP."));
  }
  form.chosenFile = files[0];
  materialError(form, "");
  showChosenFile(form, files[0], fromCamera);
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-add-material]")) {
    const dialog = e.target.closest("[data-pane]").querySelector("dialog.add-material");
    resetMaterialForm(dialog.querySelector("form"));
    dialog.showModal();
  }
  if (e.target.closest("[data-replace-file]")) {
    const form = e.target.closest("form");
    if (matchMedia(TOUCH_ONLY).matches) {
      // Телефон: снова «Сфотографировать / Выбрать файл».
      form.chosenFile = null;
      form.querySelectorAll("input[type=file]").forEach((input) => { input.value = ""; });
      showChosenFile(form, null);
      form.querySelector(".drop-touch label")?.focus();
    } else {
      form.querySelector("input[type=file][name=file]").click();
    }
  }
  if (e.target.closest("[data-close-dialog]")) e.target.closest("dialog").close();
});

document.addEventListener("change", (e) => {
  if (e.target.matches(".material-form input[type=file]")) {
    takeFile(e.target.form, e.target.files, e.target.matches("[data-camera]"));
  }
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
  const body = new FormData(form);
  body.set("file", form.chosenFile, uploadName(form.chosenFile));
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => resolve(xhr.response ||
      { status: "error", message: gettext("Сервер ответил ошибкой. Материал не добавлен.") });
    xhr.onerror = () => resolve({ status: "error", message: gettext("Сервер не отвечает. Материал не добавлен.") });
    xhr.send(body);
  });
}

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (!form.matches(".material-form")) return;
  e.preventDefault();
  if (!form.chosenFile) {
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
// Мышь: колесо — масштаб к курсору, перетаскивание — сдвиг, двойной щелчок — целиком / крупнее.
// Касание: один палец — сдвиг, два — масштаб вокруг середины между пальцами, двойное касание —
// целиком / крупнее.
const viewer = document.querySelector("dialog.viewer");
if (viewer) {
  const stage = viewer.querySelector(".viewer-stage");
  const img = stage.querySelector("img");
  const status = viewer.querySelector(".viewer-status");
  const view = { scale: 1, x: 0, y: 0, fit: 1 };
  let loading = null;

  const apply = () => { img.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.scale})`; };
  const clampScale = (scale) => Math.min(Math.max(scale, view.fit * 0.5), 8);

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
    const scale = clampScale(view.scale * factor);
    view.x = cx - (cx - view.x) * (scale / view.scale);
    view.y = cy - (cy - view.y) * (scale / view.scale);
    view.scale = scale;
    apply();
  }

  // Двойной щелчок или двойное касание: приближено — показать целиком, иначе — крупнее к этой точке.
  function toggleZoom(cx, cy) {
    if (view.scale > view.fit * 1.05) fit();
    else zoom(Math.max(1, view.fit * 2) / view.scale, cx, cy);
  }

  // Подменить картинку, не сбив масштаб: оригинал крупнее превью, поэтому масштаб пересчитывается.
  function swap(src) {
    const before = img.naturalWidth * view.scale;
    img.onload = () => {
      view.fit = Math.min(stage.clientWidth / img.naturalWidth, stage.clientHeight / img.naturalHeight, 1);
      view.scale = before / img.naturalWidth;
      apply();
      if (pointers.size) startGesture();      // жест продолжается уже с новой картинкой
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

  viewer.addEventListener("close", () => {
    loading = null;
    img.removeAttribute("src");
    pointers.clear();
    startGesture();
  });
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

  // Указатели (мышь, пальцы, перо) — в Map по pointerId, координаты — относительно сцены.
  const pointers = new Map();
  let gesture = null;          // { kind: "pan", … } или { kind: "pinch", … }
  let tap = null;              // касание, которое ещё может оказаться «тапом»
  let lastTap = null;          // прошлый тап — для двойного касания
  let lastTouchZoom = -1e9;    // когда сработало двойное касание (чтобы dblclick не повторил его)

  function local(e) {
    const box = stage.getBoundingClientRect();
    return { x: e.clientX - box.left, y: e.clientY - box.top };
  }

  // Начать жест заново по нынешним пальцам: так нет скачка, когда палец добавился или убран.
  function startGesture() {
    const [a, b] = pointers.values();
    if (a && b) {
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      gesture = { kind: "pinch", dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, scale: view.scale,
                  // точка картинки под серединой между пальцами — она и остаётся под ними
                  px: (mid.x - view.x) / view.scale, py: (mid.y - view.y) / view.scale };
    } else if (a) {
      gesture = { kind: "pan", dx: a.x - view.x, dy: a.y - view.y };
    } else {
      gesture = null;
    }
    stage.classList.toggle("dragging", !!gesture);
  }

  stage.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    stage.setPointerCapture(e.pointerId);
    const point = local(e);
    pointers.set(e.pointerId, point);
    tap = pointers.size === 1 && e.pointerType !== "mouse"
      ? { id: e.pointerId, x: point.x, y: point.y, time: performance.now() } : null;
    startGesture();
  });

  stage.addEventListener("pointermove", (e) => {
    const point = pointers.get(e.pointerId);
    if (!point) return;
    Object.assign(point, local(e));
    if (tap && Math.hypot(point.x - tap.x, point.y - tap.y) > 10) tap = null;     // это сдвиг, а не тап
    if (gesture?.kind === "pinch") {
      const [a, b] = pointers.values();
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      view.scale = clampScale(gesture.scale * Math.hypot(a.x - b.x, a.y - b.y) / gesture.dist);
      view.x = mid.x - gesture.px * view.scale;
      view.y = mid.y - gesture.py * view.scale;
      apply();
    } else if (gesture?.kind === "pan") {
      view.x = point.x - gesture.dx;
      view.y = point.y - gesture.dy;
      apply();
    }
  });

  function release(e) {
    const point = pointers.get(e.pointerId);
    if (!point) return;
    pointers.delete(e.pointerId);
    const now = performance.now();
    if (e.type === "pointerup" && tap?.id === e.pointerId && now - tap.time < 300) {
      if (lastTap && now - lastTap.time < 350 && Math.hypot(point.x - lastTap.x, point.y - lastTap.y) < 30) {
        toggleZoom(point.x, point.y);
        lastTouchZoom = now;
        lastTap = null;
      } else {
        lastTap = { time: now, x: point.x, y: point.y };
      }
    }
    tap = null;
    startGesture();               // оставшийся палец продолжает сдвиг с того же места
  }
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);

  stage.addEventListener("dblclick", (e) => {
    if (performance.now() - lastTouchZoom < 600) return;          // касание уже обработано выше
    const point = local(e);
    toggleZoom(point.x, point.y);
  });
  // Старый Safari на iPhone: свой жест масштаба страницы — не нужен, масштаб делаем сами.
  stage.addEventListener("gesturestart", (e) => e.preventDefault());
  addEventListener("resize", () => viewer.open && fit());
}
