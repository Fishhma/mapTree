// Страница древа: рисует готовую раскладку с сервера, перемещение/масштаб,
// поиск, выделение связей, панель с карточкой человека и «+» для добавления родственников.
// Вся геометрия считается на сервере (tree_engine), здесь только отрисовка.

const NS = "http://www.w3.org/2000/svg";
const $ = (id) => document.getElementById(id);
const svg = $("canvas");
const world = $("world");
const ruler = $("ruler");
const panel = $("panel");
const panelBody = $("panel-body");
const addMenu = $("add-menu");

let data = null;
let view = { x: 0, y: 0, k: 1 };
let selected = null;
const cards = new Map();          // id → <g>
const boxes = new Map();          // id → {x, y}

// ---------- утилиты ----------
function el(tag, attrs = {}, parent = null) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.append(node);
  return node;
}

function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== "") node.append(c);
  return node;
}

const measure = document.createElement("canvas").getContext("2d");
function fit(text, font, width) {
  measure.font = font;
  if (measure.measureText(text).width <= width) return text;
  let s = text;
  while (s.length > 1 && measure.measureText(s + "…").width > width) s = s.slice(0, -1);
  return s + "…";
}

// Поиск без учёта диакритики и алфавита: «ivanov» найдёт «Иванов», «novak» — «Novák».
const CYR = { а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "e", ж: "zh", з: "z", и: "i", й: "y",
  к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f", х: "h",
  ц: "c", ч: "ch", ш: "sh", щ: "sch", ъ: "", ы: "y", ь: "", э: "e", ю: "yu", я: "ya" };
const fold = (s) => s.toLowerCase().replace(/[а-яё]/g, (c) => CYR[c] ?? c)
  .normalize("NFD").replace(/[\u0300-\u036f]/g, "");
const fullName = (p) => [p.given, p.patronymic, p.surname].filter(Boolean).join(" ") || "?";

// ---------- отрисовка древа ----------
function draw() {
  world.replaceChildren();
  cards.clear();
  boxes.clear();
  const { w: W, h: H } = data.card;
  const linesLayer = el("g", {}, world);
  const unionsLayer = el("g", {}, world);
  const cardsLayer = el("g", {}, world);

  for (const line of data.lines) {
    el("path", {
      d: line.d,              // углы скруглены на сервере (render_svg.rounded_path)
      class: `link ${line.kind}`, "data-family": line.family,
    }, linesLayer);
  }
  for (const u of data.unions) {
    el("circle", { cx: u.x, cy: u.y, r: 3.2, class: "union", "data-family": u.id }, unionsLayer);
  }

  for (const b of data.boxes) {
    const p = data.people[b.id];
    boxes.set(b.id, b);
    const left = b.x - W / 2;
    const g = el("g", {
      class: "card" + (b.id === data.root ? " root" : ""), tabindex: "0", role: "button",
      "data-id": b.id, "aria-label": `${fullName(p)} ${p.years}`,
    }, cardsLayer);
    el("rect", { x: left, y: b.y, width: W, height: H, rx: 6, class: "card-bg" }, g);
    const accent = p.sex === "M" ? "var(--male)" : p.sex === "F" ? "var(--female)" : "var(--unknown)";
    el("rect", { x: left, y: b.y, width: W, height: 5, rx: 2, fill: accent }, g);

    const rows = [[p.given || "?", "name", "700 13px PT Sans"]];
    if (p.patronymic) rows.push([p.patronymic, "patr", "400 11px PT Sans"]);
    if (p.surname) rows.push([p.surname, "name", "700 13px PT Sans"]);
    let ty = b.y + 24;
    for (const [text, cls, font] of rows) {
      const t = el("text", { x: b.x, y: ty, "text-anchor": "middle", class: cls }, g);
      t.textContent = fit(text, font, W - 14);
      ty += cls === "patr" ? 15 : 17;
    }
    if (p.years) {
      const t = el("text", { x: b.x, y: b.y + H - 9, "text-anchor": "middle", class: "years" }, g);
      t.textContent = p.years;
    }
    // «+» в правом верхнем углу: добавить родственника. На печать (tree.svg) не попадает.
    const plus = el("g", { class: "card-plus", tabindex: "0", role: "button",
      "aria-label": interpolate(gettext("Добавить родственника: %(name)s"), { name: fullName(p) }, true), "aria-haspopup": "menu" }, g);
    const cx = left + W, cy = b.y;
    // Закон Фиттса: видимый кружок крупнее, а зона нажатия ещё больше (прозрачный круг).
    el("circle", { cx, cy, r: 14, class: "hit" }, plus);
    el("circle", { cx, cy, r: 12 }, plus);
    el("path", { d: `M ${cx - 5} ${cy} H ${cx + 5} M ${cx} ${cy - 5} V ${cy + 5}` }, plus);
    cards.set(b.id, g);
  }
  $("stats").textContent = [
    interpolate(ngettext("%(n)s человек", "%(n)s человек", data.boxes.length), { n: data.boxes.length }, true),
    interpolate(ngettext("%(n)s поколение", "%(n)s поколений", data.rows.length), { n: data.rows.length }, true),
  ].join(" · ");
}

// ---------- вид: перемещение и масштаб ----------
function apply() {
  world.setAttribute("transform", `translate(${view.x} ${view.y}) scale(${view.k})`);
  // На общем виде «+» меньше пальца — прячем; добавить родственника можно из панели человека.
  svg.classList.toggle("far", view.k < 0.45);
  ruler.replaceChildren();
  if (!data) return;            // окно изменило размер, пока древо ещё грузится
  const H = data.card.h;
  const rows = data.rows
    .map((r) => ({ gen: r.gen, y: view.y + (r.y + H / 2) * view.k }))
    .filter((r) => r.y >= 50 && r.y <= innerHeight - 10)
    .sort((a, b) => a.y - b.y);                    // сверху вниз: старшие → младшие
  for (const r of rulerLabels(rows)) {
    ruler.append(h("span", { style: `top:${r.y}px`, title: interpolate(gettext("Поколение %(n)s"), { n: r.gen }, true) }, String(r.gen)));
  }
}

// Номера поколений не налезают друг на друга: если ряды на экране теснее RULER_GAP, остаются
// нижний и верхний и равномерно — промежуточные (например, 1 – 4 – 7 – 10).
const RULER_GAP = 24;
function rulerLabels(rows) {
  if (rows.length < 3) return rows;
  const spacing = (rows[rows.length - 1].y - rows[0].y) / (rows.length - 1);
  if (spacing >= RULER_GAP) return rows;
  const step = Math.ceil(RULER_GAP / spacing);
  const last = rows.length - 1;
  const shown = rows.filter((_r, i) => (last - i) % step === 0);   // считаем от нижнего ряда
  if (shown[0] !== rows[0]) {                                        // верхний — всегда
    if (shown[0].y - rows[0].y < RULER_GAP) shown.shift();
    shown.unshift(rows[0]);
  }
  return shown;
}

let zoomAnchor = null;      // точка экрана, вокруг которой масштабировали в последний раз
let zoomSettleTimer = 0;
function zoomAt(factor, sx, sy) {
  if (!data) return;
  stopMotion();
  const kmin = minScale();
  let k = Math.min(3, view.k * factor);
  // Меньше предела — с сопротивлением (не дальше ¾ предела), после остановки пружинит обратно.
  if (k < kmin) k = kmin * (0.75 + 0.25 * Math.max(0, k / kmin));
  view.x = sx - (sx - view.x) * (k / view.k);
  view.y = sy - (sy - view.y) * (k / view.k);
  view.k = k;
  zoomAnchor = { x: sx, y: sy };
  apply();
  clearTimeout(zoomSettleTimer);
  zoomSettleTimer = setTimeout(settle, 160);    // колесо крутится — ждём, пока остановится
}

// ---------- «резинка»: древо нельзя потерять ни сдвигом, ни масштабом ----------
// Древо всегда занимает хотя бы половину окна (по каждой оси; если оно меньше — видно целиком),
// и его нельзя уменьшить так, чтобы оно стало меньше половины окна. За этими границами
// древо тянется с сопротивлением, а после отпускания мягко возвращается.
const HEADER = 64;
// Телефон: карточка человека — шторка снизу, а не панель справа.
const sheetMode = () => matchMedia("(max-width: 760px)").matches;
const peekHeight = () => Math.round(innerHeight * 0.45);
// Видимая часть древа: справа может быть панель (ПК), снизу — шторка (телефон).
function area() {
  const open = !panel.hidden;
  let w = innerWidth, bottom = innerHeight;
  if (open && !sheetMode()) w = innerWidth - panel.offsetWidth;
  if (open && sheetMode() && sheet === "peek") bottom = innerHeight - peekHeight();
  return { w: Math.max(w, 200), top: HEADER, bottom: Math.max(bottom, HEADER + 120) };
}
const areaWidth = () => area().w;
const areaHeight = () => area().bottom - HEADER;
const areaCenter = () => ({ x: area().w / 2, y: (area().top + area().bottom) / 2 });

// Наименьший масштаб: древо не меньше половины окна по ширине или по высоте.
function minScale() {
  return Math.min(1, 0.5 * Math.min(areaWidth() / data.width, areaHeight() / data.height));
}

function limits(k = view.k) {
  const w = data.width * k, hgt = data.height * k;
  const mx = Math.min(w, areaWidth() * 0.5), my = Math.min(hgt, areaHeight() * 0.5);
  return { xmin: mx - w, xmax: areaWidth() - mx, ymin: HEADER + my - hgt, ymax: area().bottom - my };
}
const RUBBER = 140;
function rubber(value, min, max) {
  if (value < min) return min - RUBBER * (1 - 1 / ((min - value) / RUBBER + 1));
  if (value > max) return max + RUBBER * (1 - 1 / ((value - max) / RUBBER + 1));
  return value;
}
let settleFrame = 0;
function settle() {
  if (!data) return;
  // Сначала масштаб — не меньше предела, вокруг той же точки экрана; потом сдвиг — в границы.
  const k = Math.max(view.k, minScale());
  const a = zoomAnchor || areaCenter();
  let x = a.x - (a.x - view.x) * (k / view.k);
  let y = a.y - (a.y - view.y) * (k / view.k);
  const { xmin, xmax, ymin, ymax } = limits(k);
  x = Math.min(Math.max(x, xmin), xmax);
  y = Math.min(Math.max(y, ymin), ymax);
  const target = { x, y, k };
  if (Math.abs(target.x - view.x) < 0.5 && Math.abs(target.y - view.y) < 0.5 && target.k === view.k) return;
  cancelAnimationFrame(settleFrame);
  const start = { ...view };
  const t0 = performance.now();
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const step = (now) => {
    const t = reduce ? 1 : Math.min(1, (now - t0) / 320);
    const e = 1 - (1 - t) ** 3;
    view = { x: start.x + (target.x - start.x) * e, y: start.y + (target.y - start.y) * e,
             k: start.k + (target.k - start.k) * e };
    apply();
    if (t < 1) settleFrame = requestAnimationFrame(step);
  };
  settleFrame = requestAnimationFrame(step);
}

// Ширина шапки над древом (на телефоне шторка шапку не закрывает).
function visibleWidth() {
  if (sheetMode()) return innerWidth;
  return innerWidth - (document.body.classList.contains("panel-open") ? panel.offsetWidth : 0);
}

let centerFrame = 0;
function stopMotion() {
  cancelAnimationFrame(settleFrame);
  cancelAnimationFrame(centerFrame);
  clearTimeout(zoomSettleTimer);
}

function fitAll() {
  stopMotion();
  const pad = sheetMode() ? 16 : 60;
  const { w, top, bottom } = area();
  const k = Math.min((w - pad * 2) / data.width, (bottom - top - 40) / data.height, 1.2);
  view = { k, x: (w - data.width * k) / 2, y: top + (bottom - top - data.height * k) / 2 };
  apply();
}

function centerOn(id, k = Math.max(view.k, 0.9)) {
  const b = boxes.get(id);
  if (!b) return;
  stopMotion();
  const c = areaCenter();
  const target = { k, x: c.x - b.x * k, y: c.y - (b.y + data.card.h / 2) * k };
  const start = { ...view };
  const t0 = performance.now();
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const step = (now) => {
    const t = reduce ? 1 : Math.min(1, (now - t0) / 380);
    const e = 1 - (1 - t) ** 3;
    view = { x: start.x + (target.x - start.x) * e, y: start.y + (target.y - start.y) * e,
             k: start.k + (target.k - start.k) * e };
    apply();
    if (t < 1) centerFrame = requestAnimationFrame(step);
  };
  centerFrame = requestAnimationFrame(step);
}

// ---------- мышь и пальцы ----------
// Один палец или мышь — сдвиг; два пальца — масштаб вокруг точки между ними;
// двойное касание — приблизить. Короткое нажатие — выбрать карточку или закрыть её на пустом месте.
const touches = new Map();     // pointerId → {x, y}
let pinch = null;
let lastTap = null;
let drag = null;
const pair = () => [...touches.values()].slice(0, 2);
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
const middle = (a, b) => ({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
svg.addEventListener("pointerdown", (e) => {
  closeAddMenu();
  stopMotion();
  touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
  try { svg.setPointerCapture(e.pointerId); } catch { /* указатель уже отпущен — не страшно */ }
  if (touches.size === 2 && data) {
    const [a, b] = pair();
    pinch = { d0: Math.max(distance(a, b), 1), m0: middle(a, b), v0: { ...view } };
    drag = null;
    svg.classList.add("dragging");
    return;
  }
  if (touches.size > 2) return;
  // Палец дрожит сильнее мыши: касание считается нажатием, только если сдвиг меньше 10 px.
  drag = { sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false, t0: performance.now(),
           slop: e.pointerType === "touch" ? 10 : 4 };
});
svg.addEventListener("pointermove", (e) => {
  if (touches.has(e.pointerId)) touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
  if (pinch && touches.size >= 2) {
    const [a, b] = pair();
    const m = middle(a, b);
    const kmin = minScale();
    let k = Math.min(3, pinch.v0.k * distance(a, b) / pinch.d0);
    if (k < kmin) k = kmin * (0.75 + 0.25 * Math.max(0, k / kmin));   // меньше предела — с сопротивлением
    // Точка древа, что была между пальцами, остаётся между ними.
    const wx = (pinch.m0.x - pinch.v0.x) / pinch.v0.k, wy = (pinch.m0.y - pinch.v0.y) / pinch.v0.k;
    view = { k, x: m.x - wx * k, y: m.y - wy * k };
    zoomAnchor = m;
    apply();
    return;
  }
  if (!drag || !data) return;
  const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
  if (!drag.moved && Math.hypot(dx, dy) < drag.slop) return;
  drag.moved = true;
  svg.classList.add("dragging");
  const { xmin, xmax, ymin, ymax } = limits();
  view.x = rubber(drag.vx + dx, xmin, xmax);
  view.y = rubber(drag.vy + dy, ymin, ymax);
  apply();
});
svg.addEventListener("pointercancel", (e) => endPointer(e, true));
svg.addEventListener("pointerup", (e) => endPointer(e, false));
function endPointer(e, cancelled) {
  touches.delete(e.pointerId);
  if (pinch) {
    if (touches.size < 2) {
      pinch = null;
      // Оставшийся палец продолжает сдвигать с того места, где он сейчас, без рывка;
      // границы восстановятся, когда отпустят и его.
      const rest = [...touches.values()][0];
      drag = rest ? { sx: rest.x, sy: rest.y, vx: view.x, vy: view.y, moved: true, t0: 0, slop: 10 } : null;
      if (!rest) { svg.classList.remove("dragging"); settle(); }
    }
    return;
  }
  const wasClick = !cancelled && drag && !drag.moved;
  const quick = drag && performance.now() - drag.t0 < 500;
  drag = null;
  svg.classList.remove("dragging");
  if (!wasClick) { settle(); return; }
  // Двойное касание пальцем — приблизить это место.
  if (e.pointerType === "touch") {
    const now = performance.now();
    if (lastTap && now - lastTap.t < 320 && Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 30) {
      lastTap = null;
      zoomAt(2, e.clientX, e.clientY);
      return;
    }
    lastTap = { t: now, x: e.clientX, y: e.clientY };
  }
  const target = document.elementFromPoint(e.clientX, e.clientY);
  const plus = target?.closest(".card-plus");
  if (plus) { openAddMenu(plus.closest(".card").dataset.id, plus); return; }
  const card = target?.closest(".card");
  if (card) { select(card.dataset.id); return; }
  // Короткое нажатие на пустое место — закрыть карточку и снять акцент. Но не форму «+»:
  // там может быть уже введённый текст.
  if (quick && selected && !panelBody.querySelector(".add-form")) closePanel();
}
svg.addEventListener("wheel", (e) => {
  e.preventDefault();
  closeAddMenu();
  zoomAt(Math.exp(-e.deltaY * 0.0015), e.clientX, e.clientY);
}, { passive: false });
svg.addEventListener("keydown", (e) => {
  const plus = e.target.closest?.(".card-plus");
  if (plus && (e.key === "Enter" || e.key === " ")) {
    e.preventDefault();
    openAddMenu(plus.closest(".card").dataset.id, plus);
    return;
  }
  const card = e.target.closest?.(".card");
  if (card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(card.dataset.id); }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !addMenu.hidden) { closeAddMenu({ focusBack: true }); return; }
  if (e.target.matches("input, select, textarea")) return;
  if (e.key === "+" || e.key === "=") zoomAt(1.25, areaCenter().x, areaCenter().y);
  if (e.key === "-") zoomAt(0.8, areaCenter().x, areaCenter().y);
  if (e.key === "0") fitAll();
  if (e.key === "Escape") closePanel();
});
$("zoom-in").onclick = () => zoomAt(1.25, areaCenter().x, areaCenter().y);
$("zoom-out").onclick = () => zoomAt(0.8, areaCenter().x, areaCenter().y);
$("fit").onclick = fitAll;

// ---------- «Скачать древо» ----------
const downloadDialog = $("download");
const downloadForm = downloadDialog.querySelector("form");
$("download-open").onclick = () => downloadDialog.showModal();
downloadDialog.querySelector("[data-close-download]").onclick = () => downloadDialog.close();
// Для SVG размер листа не нужен — он векторный и без полей.
downloadForm.addEventListener("change", () => {
  downloadForm.paper.disabled = downloadForm.format.value === "svg";
});
downloadForm.addEventListener("submit", () => setTimeout(() => downloadDialog.close(), 300));
$("to-root").onclick = () => data?.root && select(data.root);
addEventListener("resize", () => {
  panel.style.setProperty("--peek", `${peekHeight()}px`);
  apply();
  updateSearchMode();
  clearTimeout(zoomSettleTimer);
  zoomSettleTimer = setTimeout(settle, 200);     // окно стало другим — границы тоже
});

// Ссылка вида /#P0005, вставленная в уже открытую страницу, тоже открывает человека.
addEventListener("hashchange", () => {
  const found = data && Object.entries(data.people).find(([, p]) => "#" + p.code === location.hash);
  if (found && found[0] !== selected) select(found[0]);
});

// ---------- выделение ----------
// Выбранный человек и его родные — родители, братья и сёстры, супруги, дети — остаются яркими,
// остальное древо приглушается: в древе на сотни людей так видно, где чья семья.
function highlight(id) {
  world.querySelectorAll(".hl, .near").forEach((n) => n.classList.remove("hl", "near"));
  world.querySelectorAll(".card.selected").forEach((n) => n.classList.remove("selected"));
  world.classList.toggle("focus", Boolean(id));
  if (!id) return;
  cards.get(id)?.classList.add("selected");
  const p = data.people[id];
  const fams = [...p.families, p.parent_family].filter(Boolean);
  const near = new Set([id]);
  for (const f of fams) {
    world.querySelectorAll(`[data-family="${CSS.escape(f)}"]`).forEach((n) => n.classList.add("hl"));
    for (const pid of [...data.families[f].partners, ...data.families[f].children]) near.add(pid);
  }
  for (const pid of near) cards.get(pid)?.classList.add("near");
}

// Ответ сервера → JSON; при ошибке — исключение с понятным текстом от сервера (например,
// «Вы вышли из аккаунта…» при истёкшем входе), если он есть.
async function readJSON(res) {
  const body = await res.json().catch(() => null);
  if (!res.ok || !body) throw new ServerError(body?.error, res.status);
  return body;
}

class ServerError extends Error {
  constructor(message, status) {
    super(message || "");
    this.fromServer = Boolean(message);
    this.status = status;
  }
}

// Каждое новое содержимое панели получает номер: запоздавший ответ на старый запрос
// (например, карточка, пока уже открыта форма «+») ничего не затирает.
let panelTicket = 0;

async function select(id, { center = true } = {}) {
  if (!data.people[id]) return;
  selected = id;
  const ticket = ++panelTicket;
  highlight(id);
  rememberInHistory(id);
  openPanel();
  if (center) centerOn(id);
  showPanelSkeleton(id);
  try {
    const person = await readJSON(await fetch(`/api/people/${id}/`));
    if (ticket === panelTicket) { renderPanel(person); panel.removeAttribute("aria-busy"); }
  } catch (err) {
    if (ticket !== panelTicket) return;
    panel.removeAttribute("aria-busy");
    panelBody.replaceChildren(h("div", { class: "p-error" },
      h("p", {}, err.fromServer ? err.message : gettext("Не удалось загрузить карточку.")),
      err.status === 401 ? null
        : h("button", { type: "button", onclick: () => select(id, { center: false }) }, gettext("Повторить"))));
  }
}

// Заглушка карточки: имя и годы уже известны из древа, остальное — серые полосы,
// которые сменяются содержимым, как только оно придёт.
function showPanelSkeleton(id) {
  const p = data.people[id];
  panel.setAttribute("aria-busy", "true");
  const bars = (n) => Array.from({ length: n }, (_x, i) => h("span", { class: "sk-bar", style: `width:${88 - (i % 3) * 18}%` }));
  panelBody.replaceChildren(
    h("div", { class: "p-head" }, h("span", { class: `p-sex ${p.sex}` }),
      h("div", {}, h("h2", { class: "p-name" }, fullName(p)),
        h("p", { class: "p-meta" }, [p.code, p.years].filter(Boolean).join(" · ")))),
    h("div", { class: "skeleton" }, h("span", { class: "visually-hidden" }, gettext("Загрузка…")),
      h("span", { class: "sk-title" }), bars(4), h("span", { class: "sk-title" }), bars(5), h("span", { class: "sk-title" }), bars(3)));
}

// Открытая карточка — отдельный шаг в истории браузера: кнопка «Назад» (на телефоне — главная
// кнопка «закрыть») закрывает карточку, а не уходит с сайта. Переход между людьми шаг не добавляет.
function rememberInHistory(id) {
  const url = `${location.pathname}${location.search}#${data.people[id].code}`;
  if (history.state?.panel) history.replaceState({ panel: true }, "", url);
  else history.pushState({ panel: true }, "", url);
}
addEventListener("popstate", () => {
  if (history.state?.panel || panel.hidden) return;
  if (addFormDirty() && !confirm(gettext("Отменить несохранённые изменения?"))) {
    history.pushState({ panel: true }, "", `${location.pathname}${location.search}#${data.people[selected].code}`);
    return;
  }
  closePanel({ viaHistory: true });
});
// В форме «+» уже что-то введено (кроме выбора по умолчанию)?
function addFormDirty() {
  const form = panelBody.querySelector(".add-form");
  if (!form) return false;
  return [...form.querySelectorAll("input[type=text], input:not([type]), input[name]")].some(
    (i) => (i.type === "checkbox" ? i.checked : i.type !== "radio" && i.value.trim() !== ""));
}

function openPanel() {
  if (panel.hidden && sheetMode()) setSheet("peek");
  panel.hidden = false;
  document.body.classList.add("panel-open");
  updateSearchMode();
}
function closePanel({ viaHistory = false } = {}) {
  const wasOpen = !panel.hidden;
  panel.hidden = true;
  panel.removeAttribute("aria-busy");
  document.body.classList.remove("panel-open");
  updateSearchMode();
  selected = null;
  highlight(null);
  if (viaHistory) return;
  if (wasOpen && history.state?.panel) history.back();          // убрать свой шаг из истории
  else history.replaceState(null, "", location.pathname + location.search);
}
$("panel-close").onclick = () => closePanel();

// ---------- шторка на телефоне ----------
// Сначала карточка занимает нижнюю часть экрана (древо с родными видно над ней), потянуть
// вверх — на весь экран, вниз — свернуть или закрыть. Нажатие на ручку переключает.
let sheet = "peek";
const sheetHandle = $("sheet-handle");
function setSheet(state) {
  sheet = state;
  panel.dataset.sheet = state;
  panel.style.setProperty("--peek", `${peekHeight()}px`);     // та же высота, что в area()
  sheetHandle.setAttribute("aria-expanded", String(state === "full"));
  sheetHandle.setAttribute("aria-label", state === "full" ? gettext("Свернуть карточку") : gettext("Развернуть карточку"));
}
setSheet("peek");
let sheetDrag = null;
let sheetDragged = false;     // после перетаскивания «щелчок» по ручке не переключает
sheetHandle.addEventListener("click", () => {
  if (sheetDragged) { sheetDragged = false; return; }
  if (sheetMode()) setSheet(sheet === "full" ? "peek" : "full");
});
sheetHandle.addEventListener("pointerdown", (e) => {
  if (!sheetMode()) return;
  const offset = sheet === "full" ? 0 : panel.offsetHeight - peekHeight();
  sheetDrag = { y0: e.clientY, t0: performance.now(), offset, moved: false };
  sheetHandle.setPointerCapture(e.pointerId);
  panel.classList.add("sheet-dragging");
});
sheetHandle.addEventListener("pointermove", (e) => {
  if (!sheetDrag) return;
  const dy = e.clientY - sheetDrag.y0;
  if (Math.abs(dy) > 6) sheetDrag.moved = true;
  const y = Math.min(Math.max(sheetDrag.offset + dy, 0), panel.offsetHeight);
  panel.style.transform = `translateY(${y}px)`;
});
function endSheetDrag(e, cancelled = false) {
  if (!sheetDrag) return;
  const dy = e.clientY - sheetDrag.y0;
  const speed = dy / Math.max(performance.now() - sheetDrag.t0, 1);    // px/мс, вниз — плюс
  const y = sheetDrag.offset + dy;
  const peekY = panel.offsetHeight - peekHeight();
  const moved = sheetDrag.moved;
  sheetDrag = null;
  panel.classList.remove("sheet-dragging");
  panel.style.transform = "";
  sheetDragged = moved;
  if (cancelled || !moved) return;            // простое нажатие переключит обработчик click
  if ((speed > 0.6 || y > peekY + peekHeight() * 0.35) && (sheet === "peek" || y > peekY)) {
    if (panelBody.querySelector(".add-form")) setSheet("peek");     // форму с текстом не закрываем
    else closePanel();
  } else if (speed > 0.6 && sheet === "full") setSheet("peek");     // резкий бросок вниз — свернуть
  else if (speed < -0.6 || y < peekY / 2) setSheet("full");
  else setSheet("peek");
}
sheetHandle.addEventListener("pointerup", (e) => endSheetDrag(e));
sheetHandle.addEventListener("pointercancel", (e) => endSheetDrag(e, true));

// ---------- панель человека ----------
function personRow(p) {
  return h("li", {}, h("button", { type: "button", onclick: () => select(p.id) },
    h("span", { class: `dot ${p.sex}` }), h("span", {}, p.name), h("span", { class: "yrs" }, p.years)));
}

function section(title, ...content) {
  return h("section", { class: "p-section" }, h("h3", {}, title), ...content);
}

function eventList(items, emptyText) {
  if (!items.length) return h("p", { class: "p-empty" }, emptyText);
  return h("dl", { class: "facts" }, items.flatMap((e) => [
    h("dt", {}, e.label),
    h("dd", {}, [e.value, e.date].filter(Boolean).join(", ") || "—",
      e.place ? h("span", { class: "place" }, e.place) : null,
      e.description ? h("span", { class: "place" }, e.description) : null),
  ]));
}

function renderPanel(p) {
  const nodes = [
    h("div", { class: "p-head" },
      h("span", { class: `p-sex ${p.sex}` }),
      h("div", {},
        h("h2", { class: "p-name" }, p.given || "?",
          p.patronymic ? h("span", { class: "patr" }, p.patronymic) : null,
          p.surname ? h("span", {}, " ", p.surname) : null),
        h("p", { class: "p-meta" }, [p.code, p.years, p.sex_label].filter(Boolean).join(" · ")))),
    // Правка и удаление — только на отдельной странице человека (защита от случайных изменений).
    h("div", { class: "p-actions" },
      h("a", { href: `${p.details_url}?edit=1` }, gettext("Изменить")),
      h("button", { type: "button", class: "p-add", "aria-haspopup": "menu",
        onclick: (e) => openAddMenu(String(p.id), e.currentTarget) }, gettext("Добавить родственника"))),
    section(gettext("Ключевые сведения"), h("dl", { class: "facts" }, p.key.flatMap((e) => [
      h("dt", {}, e.label),
      h("dd", {}, e.date || (e.place ? "" : "—"), e.place ? h("span", { class: "place" }, e.place) : null),
    ]))),
    section(gettext("Семья"),
      h("h4", {}, gettext("Родители")),
      p.parents.length ? h("ul", { class: "people" }, p.parents.map(personRow)) : h("p", { class: "p-empty" }, gettext("Не указаны")),
      h("h4", {}, p.families.length > 1 ? gettext("Браки и дети") : gettext("Супруг(а) и дети")),
      p.families.length ? p.families.map((f) => h("div", { class: "union-block" },
        h("ul", { class: "people" }, f.spouse ? personRow(f.spouse) : h("li", { class: "p-empty" }, gettext("Партнёр неизвестен"))),
        f.events.length ? eventList(f.events, "") : null,
        f.children.length ? h("ul", { class: "people kids" }, f.children.map(personRow)) : null))
        : h("p", { class: "p-empty" }, gettext("Нет")),
      p.siblings.length ? [h("h4", {}, gettext("Братья и сёстры")), h("ul", { class: "people" }, p.siblings.map(personRow))] : null),
    section(gettext("События"), eventList(p.events, gettext("Пока нет"))),
    section(gettext("Факты"), eventList(p.facts, gettext("Пока нет"))),
    section(gettext("Варианты имени"), p.names.length
      ? h("ul", { class: "people" }, p.names.map((n) => h("li", {}, `${n.name} — ${n.kind.toLowerCase()}`,
        n.date ? `, ${n.date}` : "", n.note ? ` (${n.note})` : "")))
      : h("p", { class: "p-empty" }, gettext("Пока нет"))),
    section(interpolate(gettext("Источники (%(n)s)"), { n: p.sources.length }, true), p.sources.length ? p.sources.map((s) => h("div", { class: "source" },
      h("strong", {}, h("a", { href: s.url }, s.title)),
      h("span", { class: "meta" }, [s.kind, s.date, s.event, s.detail].filter(Boolean).join(" · ")),
      s.repository ? h("div", { class: "meta" }, s.repository, s.reference ? `, ${s.reference}` : "") : null,
      s.files.length ? h("div", { class: "thumbs" }, s.files.map((f) => h("a", { href: f.url, target: "_blank", title: f.caption },
        f.is_image && f.thumb ? h("img", { src: f.thumb, alt: f.caption, loading: "lazy" }) : f.caption))) : null))
      : h("p", { class: "p-empty" }, gettext("Пока нет"))),
    p.notes ? section(gettext("Жизнеописание"), h("p", { class: "notes" }, p.notes)) : null,
  ];
  panelBody.replaceChildren(...nodes.flat().filter(Boolean));
}

// ---------- «+»: добавление родственника ----------
const RELATIONS = {
  child: { menu: gettext("Добавить ребёнка"), title: gettext("Новый ребёнок") },
  spouse: { menu: gettext("Добавить супруга(у)"), title: gettext("Новый супруг(а)") },
  parent: { menu: gettext("Добавить родителя"), title: gettext("Новый родитель") },
  sibling: { menu: gettext("Добавить родного брата или сестру"), title: gettext("Новый брат или сестра") },
};
const UNKNOWN_PARTNER = gettext("Второй родитель неизвестен");
let menuAnchor = null;

const parentsOf = (id) => {
  const fam = data.families[data.people[id].parent_family];
  return fam ? fam.partners : [];
};

function openAddMenu(id, anchor) {
  const items = Object.entries(RELATIONS)
    .filter(([rel]) => rel !== "parent" || parentsOf(id).length < 2)
    .map(([rel, r]) => h("button", { type: "button", role: "menuitem",
      onclick: () => { closeAddMenu(); showAddForm(id, rel); } }, r.menu));
  addMenu.replaceChildren(...items);
  addMenu.hidden = false;
  menuAnchor = anchor;
  const a = anchor.getBoundingClientRect();
  const m = addMenu.getBoundingClientRect();
  const left = Math.min(a.right + 6, innerWidth - m.width - 8);
  const top = Math.min(a.top, innerHeight - m.height - 8);
  addMenu.style.left = `${Math.max(8, left)}px`;
  addMenu.style.top = `${Math.max(8, top)}px`;
  items[0].focus();
}

function closeAddMenu({ focusBack = false } = {}) {
  if (addMenu.hidden) return;
  addMenu.hidden = true;
  if (focusBack) menuAnchor?.focus();
  menuAnchor = null;
}

addMenu.addEventListener("keydown", (e) => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  e.preventDefault();
  const items = [...addMenu.querySelectorAll("button")];
  const i = items.indexOf(document.activeElement);
  items[(i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
});
document.addEventListener("pointerdown", (e) => {
  if (!addMenu.contains(e.target) && !svg.contains(e.target)) closeAddMenu();
});

function field(label, input) {
  return h("label", { class: "f-field" }, h("span", {}, label), input);
}

// Варианты «второго родителя» для ребёнка: каждый союз человека + союз с неизвестным партнёром.
function unionChoices(id) {
  const choices = data.people[id].families.map((fid) => {
    const other = data.families[fid].partners.find((pid) => pid !== id);
    return { value: fid, label: other ? fullName(data.people[other]) : UNKNOWN_PARTNER };
  });
  if (!choices.some((c) => c.label === UNKNOWN_PARTNER)) choices.push({ value: "", label: UNKNOWN_PARTNER });
  return choices;
}

// Для супруга: семьи этого человека с детьми, где второй родитель неизвестен.
// Новый супруг может встать на это место — тогда он родитель этих детей.
function spouseChoices(id) {
  const kids = (fid) => data.families[fid].children.map((c) => fullName(data.people[c]));
  const choices = data.people[id].families
    .filter((fid) => data.families[fid].partners.length === 1 && data.families[fid].children.length)
    .map((fid) => {
      const names = kids(fid);
      const shown = names.length > 3
        ? interpolate(gettext("%(names)s и ещё %(n)s"), { names: names.slice(0, 3).join(", "), n: names.length - 3 }, true)
        : names.join(", ");
      return { value: fid, label: interpolate(gettext("Второй родитель детей: %(names)s"), { names: shown }, true) };
    });
  if (choices.length) choices.push({ value: "", label: gettext("Новый брак (без общих детей)") });
  return choices;
}

function showAddForm(id, relation) {
  selected = id;
  panelTicket++;
  panel.removeAttribute("aria-busy");
  rememberInHistory(id);                    // «Назад» закрывает форму, а не уходит с сайта
  highlight(id);
  openPanel();
  if (sheetMode()) setSheet("full");        // форма с клавиатурой — на весь экран
  const person = data.people[id];
  const places = [...new Set(Object.values(data.people).map((p) => p.birth_place).filter(Boolean))].sort();
  const error = h("p", { class: "f-error", role: "alert", hidden: true });
  const save = h("button", { type: "submit", class: "primary" }, gettext("Сохранить"));

  let unions = null;
  if (relation === "child") {
    unions = h("fieldset", { class: "f-unions" }, h("legend", {}, gettext("Второй родитель")),
      unionChoices(id).map((c, i) => h("label", {},
        h("input", { type: "radio", name: "family", value: c.value, checked: i === 0 }), " ", c.label)));
  }
  const spouseOptions = relation === "spouse" ? spouseChoices(id) : [];
  if (spouseOptions.length) {
    // Без выбора по умолчанию: ошибиться здесь — значит молча сделать человека не тем родителем.
    unions = h("fieldset", { class: "f-unions" }, h("legend", {}, gettext("Кем приходится новый супруг(а)")),
      spouseOptions.map((c) => h("label", {},
        h("input", { type: "radio", name: "family", value: c.value }), " ", c.label)));
  }

  const form = h("form", { class: "add-form", novalidate: true },
    unions,
    field(gettext("Имя"), h("input", { name: "given_name", autocomplete: "off" })),
    field(gettext("Отчество"), h("input", { name: "patronymic", autocomplete: "off" })),
    field(gettext("Фамилия при рождении"), h("input", { name: "birth_surname", autocomplete: "off" })),
    field(gettext("Пол"), h("select", { name: "sex" },
      h("option", { value: "U" }, gettext("Неизвестен")), h("option", { value: "M" }, gettext("Мужской")),
      h("option", { value: "F" }, gettext("Женский")))),
    field(gettext("Дата рождения"), h("input", { name: "birth_date", autocomplete: "off",
      placeholder: gettext("10.08.1962 · около 1850 · 1850/51") })),
    field(gettext("Место рождения"), h("input", { name: "birth_place", autocomplete: "off", list: "places" })),
    h("label", { class: "f-check" }, h("input", { type: "checkbox", name: "is_living" }), " ", gettext("Жив(а)")),
    h("datalist", { id: "places" }, places.map((pl) => h("option", { value: pl }))),
    h("p", { class: "f-hint" }, gettext("Все поля необязательны.")),
    error,
    h("div", { class: "p-actions" }, save,
      h("button", { type: "button", onclick: () => select(id, { center: false }) }, gettext("Отмена"))));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    body.relation = relation;
    if (spouseOptions.length && !("family" in body)) {
      error.textContent = gettext("Выберите, кем приходится новый супруг(а).");
      error.hidden = false;
      return;
    }
    save.disabled = true;
    error.hidden = true;
    let answer = null;
    try {
      answer = await readJSON(await fetch(`/api/people/${id}/add/`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify(body),
      }));
      await loadTree();
      select(answer.id);
    } catch (err) {
      if (answer) {
        // Человек уже сохранён — повторное «Сохранить» создало бы его второй раз.
        error.textContent = gettext("Человек сохранён, но древо не обновилось. Обновите страницу.");
      } else {
        error.textContent = err instanceof TypeError ? gettext("Сервер не отвечает.")
          : err.fromServer ? err.message : gettext("Не удалось сохранить.");
        save.disabled = false;
      }
      error.hidden = false;
    }
  });

  panelBody.replaceChildren(
    h("div", { class: "p-head" }, h("span", { class: "p-sex" }),
      h("div", {}, h("h2", { class: "p-name" }, RELATIONS[relation].title),
        h("p", { class: "p-meta" }, interpolate(gettext("для: %(name)s"), { name: fullName(person) }, true)))),
    form);
  form.querySelector("input[name=given_name]").focus();
}

function csrfToken() {
  return document.cookie.split("; ").find((c) => c.startsWith("csrftoken="))?.split("=")[1] ?? "";
}

// ---------- поиск ----------
const searchInput = $("search");
const results = $("search-results");
let active = -1;
function runSearch({ list = true } = {}) {
  const q = fold(searchInput.value.trim());
  world.querySelectorAll(".card.found").forEach((n) => n.classList.remove("found"));
  results.replaceChildren();
  active = -1;
  if (q.length < 2) { results.hidden = true; return; }
  const rank = (p) => {
    const words = fold(`${fullName(p)} ${p.code}`).split(/\s+/);
    if (words.some((w) => w === q)) return 0;
    if (words.some((w) => w.startsWith(q))) return 1;
    return words.join(" ").includes(q) ? 2 : 3;
  };
  const hits = Object.entries(data.people)
    .map(([id, p]) => [id, p, rank(p)])
    .filter(([, , r]) => r < 3)
    .sort((a, b) => a[2] - b[2])
    .slice(0, 12);
  for (const [id] of hits) cards.get(id)?.classList.add("found");
  for (const [id, p] of hits) {
    results.append(h("li", { onmousedown: (e) => { e.preventDefault(); pick(id); } },
      h("span", {}, fullName(p)), h("small", {}, [p.years, p.code].filter(Boolean).join(" · "))));
  }
  if (!hits.length) results.append(h("li", {}, h("small", {}, gettext("Никого не найдено"))));
  results.hidden = !list;
}
function pick(id) {
  results.hidden = true;
  searchInput.blur();
  if (searchBox.classList.contains("compact")) setSearchOpen(false);   // узкое окно: поле не закрывает шапку
  select(id);
}
searchInput.addEventListener("input", runSearch);
searchInput.addEventListener("blur", () => setTimeout(() => (results.hidden = true), 100));
searchInput.addEventListener("keydown", (e) => {
  const items = [...results.querySelectorAll("li")];
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    active = (active + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items.forEach((li, i) => li.classList.toggle("active", i === active));
  } else if (e.key === "Enter") {
    const li = items[Math.max(active, 0)];
    li?.dispatchEvent(new MouseEvent("mousedown"));
  } else if (e.key === "Escape") {
    searchInput.value = "";
    runSearch();
  }
});

// ---------- запуск ----------
// Древо, показанное в прошлый раз, хранится в браузере (у каждого пользователя своё; при выходе
// стирается). При открытии оно рисуется сразу, а свежее с сервера подменяет его, если что-то изменилось.
const CACHE_KEY = `maptree:tree:${document.body.dataset.user}`;
let shownText = null;
let viewReady = false;      // вид ещё ни разу не подгоняли под древо (на экране ничего или пустое древо)
let treeRequest = 0;        // номер последнего запроса древа
let shownRequest = -1;      // номер запроса, чей ответ сейчас на экране (сохранённое в браузере — 0)

function readCache() {
  try { return localStorage.getItem(CACHE_KEY); } catch { return null; }
}
function writeCache(text) {
  try { localStorage.setItem(CACHE_KEY, text); } catch { /* места нет или запрещено — не страшно */ }
}

async function fetchTree() {
  const res = await fetch("/api/tree/");
  const text = await res.text();
  let body = null;
  try { body = JSON.parse(text); } catch { /* не JSON — ниже ошибка */ }
  if (!res.ok || !body) throw new ServerError(body?.error, res.status);
  return { text, body };
}

// Нарисовать древо, сохранив, куда пользователь смотрит и кто выбран.
function show(text, body) {
  data = body;
  shownText = text;
  draw();
  $("loading").hidden = true;
  $("message").hidden = true;
  if (selected && data.people[selected]) highlight(selected);
  else if (selected) closePanel();
  if (searchInput.value.trim()) runSearch({ list: document.activeElement === searchInput });
  if (!data.boxes.length) showMessage(gettext("Древо пока пустое."));
  else if (!viewReady) { viewReady = true; firstView(); }   // например, после первого входа: было пустое древо
  else apply();
  showProblems(data.problems);
  for (const w of data.warnings) console.warn("Древо:", w);
}

function firstView() {
  const fromHash = Object.entries(data.people).find(([, p]) => "#" + p.code === location.hash);
  if (fromHash) {
    if (!history.state?.panel) history.replaceState(null, "", location.pathname + location.search);
    openPanel();
    fitAll();
    select(fromHash[0]);
  } else {
    fitAll();
  }
}

// Ответы могут прийти не по порядку (запрос при открытии ещё идёт, а форма «+» уже запросила
// свежее древо): запоздавший старый ответ не подменяет более новый и не попадает в сохранённое.
async function loadTree() {
  const request = ++treeRequest;
  const { text, body } = await fetchTree();
  if (request < shownRequest) return;
  shownRequest = request;
  writeCache(text);
  if (text !== shownText) show(text, body);
}

async function init() {
  const cached = data ? null : readCache();
  if (cached) {
    try {
      show(cached, JSON.parse(cached));
      shownRequest = 0;
    } catch {
      // сохранённое повреждено или от старой версии — забыть и ждать свежее
      try { localStorage.removeItem(CACHE_KEY); } catch { /* нет доступа — не страшно */ }
      data = null; shownText = null; viewReady = false;
      world.replaceChildren();
      $("loading").hidden = false;
    }
  }
  try {
    await loadTree();
    hideStatus();
  } catch (err) {
    $("loading").hidden = true;
    const text = err.fromServer ? err.message : gettext("Не удалось загрузить древо. Проверьте, что сервер запущен.");
    const retry = err.status === 401 ? null : init;
    if (data) showStatus(gettext("Показано сохранённое древо: свежее не загрузилось."), retry);
    else showMessage(text, retry);
  }
}

// Ошибки в данных (например, цикл в предках): древо показано без ошибочной связи, а здесь — где искать.
let dismissedProblems = null;
function showProblems(problems) {
  const box = $("problems");
  const key = JSON.stringify(problems || []);
  box.hidden = !problems?.length || key === dismissedProblems;
  if (box.hidden) return;
  box.replaceChildren(
    h("strong", {}, gettext("Ошибки в данных")),
    h("ul", {}, problems.map((p) => h("li", {}, p))),
    h("button", { type: "button", class: "problems-close", "aria-label": gettext("Скрыть"),
      onclick: () => { box.hidden = true; dismissedProblems = key; } }, "×"));
}

function retryButton(retry) {
  return h("button", { type: "button", class: "retry", onclick: () => { hideStatus(); $("message").hidden = true;
    if (!data) $("loading").hidden = false; retry(); } }, gettext("Повторить"));
}

function showMessage(text, retry = null) {
  const m = $("message");
  m.replaceChildren(h("span", {}, text), retry ? retryButton(retry) : null);
  m.hidden = false;
  return m;
}

// Небольшая строка состояния внизу: древо на экране есть, но с сервером что-то не так.
function showStatus(text, retry = null) {
  const s = $("status");
  s.replaceChildren(h("span", {}, text), retry ? retryButton(retry) : null);
  s.hidden = false;
}
function hideStatus() {
  $("status").hidden = true;
}

// ---------- поиск в узком окне: лупа вместо поля ----------
// Если поле поиска не помещается рядом с кнопками, вместо него — значок; по нажатию поле
// разворачивается поверх шапки, а когда пустое и без фокуса — сворачивается обратно.
const searchBox = $("search-box");
const searchToggle = $("search-toggle");
function updateSearchMode() {
  const controls = document.querySelector(".controls");
  const phone = matchMedia("(max-width: 760px)").matches;
  const title = document.querySelector(".title").offsetWidth;
  const need = 56 + title + 16 + 260 + 24 + (phone ? 0 : controls.offsetWidth + 16);
  const compact = need > visibleWidth();
  searchBox.classList.toggle("compact", compact);
  if (!compact) setSearchOpen(false);
}
function setSearchOpen(open) {
  searchBox.classList.toggle("open", open);
  document.body.classList.toggle("search-open", open);
  searchToggle.setAttribute("aria-expanded", String(open));
  if (open) { searchInput.focus(); searchInput.select(); }
}
searchToggle.addEventListener("click", () => setSearchOpen(!searchBox.classList.contains("open")));
searchInput.addEventListener("blur", () => setTimeout(() => {
  if (searchBox.classList.contains("compact") && !searchInput.value.trim()) setSearchOpen(false);
}, 150));
searchInput.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && searchBox.classList.contains("compact")) { setSearchOpen(false); searchToggle.focus(); }
});
new ResizeObserver(updateSearchMode).observe(document.querySelector(".controls"));
updateSearchMode();

init();
