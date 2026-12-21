"use strict";
// Chọn nhiều mục (Ctrl / Shift / kéo khung), sao chép - cắt - dán - xoá hàng loạt, hoàn tác.

const sel = {
  keys: new Set(),   // "d:<id>" thư mục, "f:<id>" file
  anchor: null,      // mốc cho Shift + bấm
  order: [],         // thứ tự đang hiển thị
  items: new Map(),  // key -> { kind, obj, node }
  clip: null,        // { mode: "copy" | "cut", files: [], folders: [], keys: Set }
  undo: null,        // { id, msg, until, timer }
};
const keyOf = (kind, obj) => (kind === "folder" ? "d:" : "f:") + obj.id;

// ---------- gắn vào từng mục khi hiển thị ----------
function decorateItem(node, kind, obj) {
  const key = keyOf(kind, obj);
  node.classList.add("item");
  node.dataset.key = key;
  sel.order.push(key);
  sel.items.set(key, { kind, obj, node });
  const open = () => (kind === "folder" ? openFolder(obj.id) : openViewer(obj));
  node.addEventListener("dblclick", (e) => {
    if (e.target.closest("button, a, input")) return;
    open();
  });
  node.addEventListener("click", (e) => {
    if (e.target.closest("button, a, input")) return;
    if (sel.justDragged) return;
    // điện thoại: chạm để mở, trừ khi đang chọn nhiều
    if (e.pointerType === "touch" && !sel.keys.size) return open();
    clickSelect(key, e);
  });
  node.addEventListener("contextmenu", (e) => {  // nhấn giữ trên điện thoại = chọn
    if (e.pointerType === "touch" || matchMedia("(pointer: coarse)").matches) {
      e.preventDefault(); clickSelect(key, { ctrlKey: true });
    }
  });
  return node;
}

function afterRender() {
  // giữ lựa chọn qua các lần làm mới, bỏ những mục không còn
  for (const k of [...sel.keys]) if (!sel.items.has(k)) sel.keys.delete(k);
  paintSelection();
}

// renderRows gọi decorateItem cho từng mục: xoá danh sách cũ trước khi vẽ lại
const _renderRows = renderRows;
renderRows = function (folders, files) {   // eslint-disable-line no-global-assign
  sel.order = []; sel.items = new Map();
  _renderRows(folders, files);
};

function clickSelect(key, e) {
  if (e.shiftKey && sel.anchor && sel.items.has(sel.anchor)) {
    const a = sel.order.indexOf(sel.anchor), b = sel.order.indexOf(key);
    const range = sel.order.slice(Math.min(a, b), Math.max(a, b) + 1);
    if (!(e.ctrlKey || e.metaKey)) sel.keys.clear();
    range.forEach((k) => sel.keys.add(k));
  } else if (e.ctrlKey || e.metaKey) {
    sel.keys.has(key) ? sel.keys.delete(key) : sel.keys.add(key);
    sel.anchor = key;
  } else {
    sel.keys.clear(); sel.keys.add(key); sel.anchor = key;
  }
  paintSelection();
}

function clearSelection() { sel.keys.clear(); sel.anchor = null; paintSelection(); }

function paintSelection() {
  for (const [k, it] of sel.items) {
    it.node.classList.toggle("sel", sel.keys.has(k));
    it.node.classList.toggle("cut", !!(sel.clip && sel.clip.mode === "cut" && sel.clip.keys.has(k)));
  }
  const n = sel.keys.size;
  const bar = $("#selbar");
  bar.hidden = !n && !sel.clip;
  $("#sel-count").textContent = n ? `Đã chọn ${n}` : "";
  for (const id of ["#sel-copy", "#sel-cut", "#sel-move", "#sel-delete", "#sel-clear"]) $(id).hidden = !n;
  $("#sel-download").hidden = !selected().files.length;
  const one = n === 1 ? selected().objs[0] : null;
  $("#sel-share").hidden = !one || (one.kind === "file" && one.obj.encrypted);
  const paste = $("#sel-paste");
  paste.hidden = !sel.clip;
  if (sel.clip) {
    const c = sel.clip.files.length + sel.clip.folders.length;
    paste.textContent = `📋 Dán ${c} mục${sel.clip.mode === "cut" ? " (cắt)" : ""}`;
    paste.disabled = state.searching;
    paste.title = state.searching ? "Mở một thư mục để dán" : "Dán vào thư mục đang mở (Ctrl+V)";
  }
}

function selected() {
  const files = [], folders = [], objs = [];
  for (const k of sel.order) {
    if (!sel.keys.has(k)) continue;
    const it = sel.items.get(k);
    (it.kind === "folder" ? folders : files).push(it.obj.id);
    objs.push(it);
  }
  return { files, folders, objs };
}

const describe = (files, folders) => {
  const parts = [];
  if (folders.length) parts.push(`${folders.length} thư mục`);
  if (files.length) parts.push(`${files.length} file`);
  return parts.join(" và ");
};

// ---------- kéo khung để chọn ----------
(function marquee() {
  const zone = $("#dropzone");
  let start = null, box = null, base = null;
  zone.addEventListener("mousedown", (e) => {
    if (e.button !== 0 || e.target.closest("button, a, input, select, th")) return;
    e.preventDefault();  // không bôi đen chữ, không kéo ảnh
    const r = zone.getBoundingClientRect();
    start = { x: e.clientX - r.left + zone.scrollLeft, y: e.clientY - r.top + zone.scrollTop, cx: e.clientX, cy: e.clientY };
    base = (e.ctrlKey || e.metaKey) ? new Set(sel.keys) : new Set();
    sel.justDragged = false;
  });
  window.addEventListener("mousemove", (e) => {
    if (!start) return;
    if (!box) {
      if (Math.abs(e.clientX - start.cx) + Math.abs(e.clientY - start.cy) < 5) return;
      box = el("div", { class: "marquee" }); zone.append(box);
    }
    const r = zone.getBoundingClientRect();
    const x = e.clientX - r.left + zone.scrollLeft, y = e.clientY - r.top + zone.scrollTop;
    const L = Math.min(x, start.x), T = Math.min(y, start.y), W = Math.abs(x - start.x), H = Math.abs(y - start.y);
    Object.assign(box.style, { left: L + "px", top: T + "px", width: W + "px", height: H + "px" });
    const sx1 = Math.min(e.clientX, start.cx), sx2 = Math.max(e.clientX, start.cx);
    const sy1 = Math.min(e.clientY, start.cy), sy2 = Math.max(e.clientY, start.cy);
    sel.keys = new Set(base);
    for (const [k, it] of sel.items) {
      const b = it.node.getBoundingClientRect();
      if (b.right >= sx1 && b.left <= sx2 && b.bottom >= sy1 && b.top <= sy2) sel.keys.add(k);
    }
    paintSelection();
  });
  window.addEventListener("mouseup", (e) => {
    if (!start) return;
    const onItem = e.target.closest?.(".item");
    if (box) {
      box.remove(); box = null; sel.justDragged = true;
      setTimeout(() => (sel.justDragged = false), 0);
    } else if (!onItem && !(e.ctrlKey || e.metaKey)) {
      clearSelection();  // bấm vào chỗ trống
    }
    start = null;
  });
})();

// ---------- hoàn tác ----------
const UNDO_FALLBACK = 10;
function offerUndo(id, msg, seconds) {
  if (sel.undo) clearInterval(sel.undo.timer);
  const until = Date.now() + (seconds || UNDO_FALLBACK) * 1000;
  const tick = () => {
    const left = Math.ceil((until - Date.now()) / 1000);
    if (left <= 0) return hideUndo();
    $("#undo-left").textContent = left + "s";
  };
  sel.undo = { id, msg, until, timer: setInterval(tick, 250) };
  $("#undo-msg").textContent = msg;
  $("#undo-toast").hidden = false;
  tick();
}
function hideUndo() {
  if (sel.undo) clearInterval(sel.undo.timer);
  sel.undo = null; $("#undo-toast").hidden = true;
}
async function doUndo() {
  const u = sel.undo;
  if (!u) return;
  hideUndo();
  try { await api("POST", `/api/undo/${u.id}`); toast("Đã hoàn tác"); }
  catch (e) { toast(e.message, true); }
  refresh();
}
$("#undo-btn").addEventListener("click", doUndo);

/** Chạy một thao tác trả về { undo_id } rồi hiện nút Hoàn tác. */
async function undoable(fn, msg) {
  try {
    const r = await fn();
    if (r && r.undo_id) offerUndo(r.undo_id, msg, r.undo_seconds); else toast(msg);
  } catch (e) { toast(e.message, true); }
  refresh();
}

// ---------- thao tác ----------
function deleteItems(files, folders, label) {
  if (!files.length && !folders.length) return;
  clearSelection();
  undoable(() => api("POST", "/api/batch/delete", { files, folders }), `Đã xoá ${label || describe(files, folders)}`);
}

async function pickFolder(title, excludeIds = []) {
  let folders;
  try { folders = await api("GET", "/api/folders/all"); } catch (e) { toast(e.message, true); return undefined; }
  const select = el("select", {}, el("option", { value: "" }, "🏠 Drive (thư mục gốc)"));
  for (const f of folders) {
    if (excludeIds.includes(f.id)) continue;
    select.append(el("option", { value: String(f.id) }, f.path));
  }
  if (state.folderId != null) select.value = String(state.folderId);
  const ok = await dialog({ title, body: [el("label", {}, "Tới thư mục", select)], okText: "Di chuyển" });
  if (!ok) return undefined;
  return select.value === "" ? null : Number(select.value);
}

async function moveItemsTo(files, folders, label) {
  const dest = await pickFolder(`Di chuyển ${label || describe(files, folders)}`, folders);
  if (dest === undefined) return;
  clearSelection();
  undoable(() => api("POST", "/api/batch/move", { files, folders, dest }), `Đã di chuyển ${label || describe(files, folders)}`);
}

function toClipboard(mode) {
  const { files, folders } = selected();
  if (!files.length && !folders.length) return;
  sel.clip = { mode, files, folders, keys: new Set(sel.keys) };
  toast(`${mode === "cut" ? "Đã cắt" : "Đã sao chép"} ${describe(files, folders)} — mở thư mục đích rồi bấm Dán (Ctrl+V)`);
  paintSelection();
}

function paste() {
  const c = sel.clip;
  if (!c) return;
  if (state.searching) return toast("Mở một thư mục để dán", true);
  const body = { files: c.files, folders: c.folders, dest: state.folderId };
  const what = describe(c.files, c.folders);
  if (c.mode === "cut") {
    sel.clip = null;
    undoable(() => api("POST", "/api/batch/move", body), `Đã chuyển ${what} tới đây`);
  } else {
    undoable(() => api("POST", "/api/batch/copy", body), `Đã sao chép ${what} tới đây`);
  }
  clearSelection();
}

function downloadSelected() {
  const { objs } = selected();
  const files = objs.filter((it) => it.kind === "file").map((it) => it.obj);
  if (objs.length > files.length) toast("Chỉ tải về được file; thư mục được bỏ qua");
  (async () => { for (const f of files) await download(f); })();
}

function renameSelected() {
  const { objs } = selected();
  if (objs.length !== 1) return;
  const it = objs[0];
  it.kind === "folder" ? renameFolder(it.obj) : renameFile(it.obj);
}

$("#sel-copy").addEventListener("click", () => toClipboard("copy"));
$("#sel-cut").addEventListener("click", () => toClipboard("cut"));
$("#sel-paste").addEventListener("click", paste);
$("#sel-move").addEventListener("click", () => { const s = selected(); moveItemsTo(s.files, s.folders); });
$("#sel-download").addEventListener("click", downloadSelected);
$("#sel-share").addEventListener("click", () => { const it = selected().objs[0]; if (it) shareItem(it.kind, it.obj); });
$("#sel-delete").addEventListener("click", () => { const s = selected(); deleteItems(s.files, s.folders); });
$("#sel-clear").addEventListener("click", () => {
  if (sel.keys.size) clearSelection(); else { sel.clip = null; paintSelection(); }
});

// ---------- phím tắt ----------
document.addEventListener("keydown", (e) => {
  if ($("#view-drive").hidden || !$("#viewer").hidden || $("#dlg").open) return;
  if (e.target.closest?.("input, textarea, select, [contenteditable]")) return;
  const ctrl = e.ctrlKey || e.metaKey;
  const k = e.key.toLowerCase();
  if (ctrl && k === "a") { e.preventDefault(); sel.order.forEach((x) => sel.keys.add(x)); paintSelection(); }
  else if (ctrl && k === "c") { if (sel.keys.size) { e.preventDefault(); toClipboard("copy"); } }
  else if (ctrl && k === "x") { if (sel.keys.size) { e.preventDefault(); toClipboard("cut"); } }
  else if (ctrl && k === "v") { if (sel.clip) { e.preventDefault(); paste(); } }
  else if (ctrl && k === "z") { if (sel.undo) { e.preventDefault(); doUndo(); } }
  else if (e.key === "Delete") { const s = selected(); if (s.objs.length) { e.preventDefault(); deleteItems(s.files, s.folders); } }
  else if (e.key === "F2") { e.preventDefault(); renameSelected(); }
  else if (e.key === "Enter") {
    const { objs } = selected();
    if (objs.length === 1) { e.preventDefault(); objs[0].kind === "folder" ? openFolder(objs[0].obj.id) : openViewer(objs[0].obj); }
  }
  else if (e.key === "Escape") {
    if (sel.keys.size) clearSelection(); else if (sel.clip) { sel.clip = null; paintSelection(); }
  }
});
