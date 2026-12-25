"use strict";

const $ = (s) => document.querySelector(s);
const state = { folderId: null, searching: false, pollTimer: null, seenJobs: new Set(), refreshOnDone: new Set() };

// ---------- helpers ----------
async function api(method, url, body, isForm = false) {
  const opts = { method, headers: { "X-TGDrive": "1" } };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  }
  const r = await fetch(url, opts);
  let data = null;
  try { data = await r.json(); } catch { /* không phải JSON */ }
  if (!r.ok) {
    const msg = data && data.detail ? (typeof data.detail === "string" ? data.detail : "Dữ liệu không hợp lệ") : `Lỗi ${r.status}`;
    const err = new Error(msg); err.status = r.status; throw err;
  }
  return data;
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (isError ? " error" : ""); t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), isError ? 9000 : 3500);
}

function fmtSize(n) {
  if (n < 1024) return n + " B";
  const u = ["KB", "MB", "GB", "TB"]; let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return n.toFixed(n < 10 ? 1 : 0) + " " + u[i];
}
const fmtDate = (s) => new Date(s * 1000).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" });

function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "class") e.className = v;
    else e.setAttribute(k, v);
  }
  for (const c of children) e.append(c);
  return e;
}

function fileIcon(name) {
  const ext = name.split(".").pop().toLowerCase();
  if (["jpg", "jpeg", "png", "gif", "webp", "heic", "bmp"].includes(ext)) return "🖼";
  if (["mp4", "mkv", "mov", "avi", "webm"].includes(ext)) return "🎞";
  if (["mp3", "wav", "flac", "m4a", "ogg"].includes(ext)) return "🎵";
  if (["zip", "rar", "7z", "tar", "gz"].includes(ext)) return "🗜";
  if (["pdf"].includes(ext)) return "📕";
  return "📄";
}

// ---------- dialog ----------
function dialog({ title, body = [], okText = "OK", danger = false }) {
  return new Promise((resolve) => {
    const d = $("#dlg");
    $("#dlg-title").textContent = title;
    const b = $("#dlg-body"); b.replaceChildren(...body);
    const ok = $("#dlg-ok"); ok.textContent = okText;
    ok.style.background = danger ? "var(--danger)" : ""; ok.style.borderColor = danger ? "var(--danger)" : "";
    d.onclose = () => resolve(d.returnValue === "ok");
    d.returnValue = "";
    d.showModal();
    const first = b.querySelector("input, select"); if (first) { first.focus(); first.select?.(); }
  });
}

async function askText(title, label, value = "", type = "text") {
  const input = el("input", { type, value, required: "" });
  const ok = await dialog({ title, body: [el("label", {}, label, input)] });
  return ok ? input.value : null;
}

// ---------- views ----------
function show(view) {
  for (const v of ["auth", "setup", "login", "drive"]) $("#view-" + v).hidden = v !== view;
  $("#search").hidden = view !== "drive";
  $("#storage").hidden = view !== "drive";
  $("#btn-settings").hidden = view !== "drive";
}

async function boot() {
  try {
    const a = await api("GET", "/api/auth/status");
    state.remote = a.remote;
    $("#btn-logout").hidden = !(a.remote && a.logged_in);
    if (a.remote && !a.logged_in) { showAuthStep("pass"); return show("auth"); }
    const s = await api("GET", "/api/status");
    if (!s.configured) return show("setup");
    if (!s.authorized) { showLoginStep(s.stage); return show("login"); }
    show("drive");
    await refresh();
    pollJobs();
  } catch (e) {
    toast(e.message, true);
  }
}

// ---------- đăng nhập trang web (chế độ máy chủ) ----------
let authChallenge = null;
function showAuthStep(step) {
  $("#form-auth-pass").hidden = step !== "pass";
  $("#form-auth-code").hidden = step !== "code";
  setTimeout(() => $(step === "pass" ? "#form-auth-pass input" : "#form-auth-code input").focus(), 0);
}
$("#form-auth-pass").addEventListener("submit", (ev) => {
  ev.preventDefault();
  withBusy(ev.target, async () => {
    const password = new FormData(ev.target).get("password");
    ev.target.reset();  // xoá ô mật khẩu sau mỗi lần thử, đúng hay sai
    const r = await api("POST", "/api/auth/password", { password });
    authChallenge = r.challenge;
    showAuthStep("code");
    toast("Đã gửi mã vào Tin nhắn đã lưu trong Telegram.");
  });
});
$("#form-auth-code").addEventListener("submit", (ev) => {
  ev.preventDefault();
  withBusy(ev.target, async () => {
    try {
      await api("POST", "/api/auth/code", { challenge: authChallenge, code: new FormData(ev.target).get("code") });
    } catch (e) {
      if (/hết hạn|quá nhiều/.test(e.message)) { ev.target.reset(); showAuthStep("pass"); }
      throw e;
    }
    ev.target.reset();
    boot();
  });
});
$("#btn-auth-back").addEventListener("click", () => showAuthStep("pass"));
$("#btn-logout").addEventListener("click", async () => {
  try { await api("POST", "/api/auth/logout"); } catch { /* bỏ qua */ }
  location.reload();
});

$("#form-setup").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    await api("POST", "/api/config", { api_id: Number(f.get("api_id")), api_hash: f.get("api_hash") });
    boot();
  } catch (e) { toast(e.message, true); }
});

async function withBusy(form, fn) {
  const btn = form.querySelector("button"); btn.disabled = true;
  try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
}

function showLoginStep(stage) {
  const step = stage === "code" || stage === "password" ? stage : "phone";
  $("#form-phone").hidden = step !== "phone";
  $("#form-code").hidden = step !== "code";
  $("#form-2fa").hidden = step !== "password";
  const input = { phone: "#form-phone input", code: "#form-code input", password: "#form-2fa input" }[step];
  setTimeout(() => $(input).focus(), 0);
}

let lastPhone = "";
$("#form-phone").addEventListener("submit", (ev) => {
  ev.preventDefault();
  withBusy(ev.target, async () => {
    lastPhone = new FormData(ev.target).get("phone");
    await api("POST", "/api/login/send-code", { phone: lastPhone });
    showLoginStep("code");
    toast("Đã gửi mã. Kiểm tra ứng dụng Telegram của bạn.");
  });
});

$("#btn-resend").addEventListener("click", async (ev) => {
  const phone = lastPhone || $("#form-phone input").value;
  if (!phone) return showLoginStep("phone");
  ev.target.disabled = true;
  try {
    await api("POST", "/api/login/send-code", { phone, force: true });
    toast("Đã gửi lại mã.");
  } catch (e) { toast(e.message, true); } finally { ev.target.disabled = false; }
});
$("#btn-change-phone").addEventListener("click", () => showLoginStep("phone"));

$("#form-code").addEventListener("submit", (ev) => {
  ev.preventDefault();
  withBusy(ev.target, async () => {
    const r = await api("POST", "/api/login/code", { code: new FormData(ev.target).get("code") });
    if (r.result === "password_needed") showLoginStep("password");
    else boot();
  });
});

$("#form-2fa").addEventListener("submit", (ev) => {
  ev.preventDefault();
  withBusy(ev.target, async () => {
    await api("POST", "/api/login/password", { password: new FormData(ev.target).get("password") });
    ev.target.reset();
    boot();
  });
});

// ---------- listing ----------
async function refresh() {
  const q = $("#search").value.trim();
  state.searching = !!q;
  try {
    if (q) {
      const files = await api("GET", "/api/search?q=" + encodeURIComponent(q));
      renderCrumbs([], true);
      renderRows([], files);
    } else {
      const url = "/api/list" + (state.folderId != null ? "?folder_id=" + state.folderId : "");
      const data = await api("GET", url);
      state.lastPath = data.path;
      renderCrumbs(data.path);
      renderRows(data.folders, data.files);
    }
    loadUsage();
  } catch (e) {
    if (e.status === 404 && state.folderId != null) { state.folderId = null; return refresh(); }
    if (e.status === 401) return boot();
    toast(e.message, true);
  }
}

// ---------- dung lượng ----------
async function loadUsage() {
  try { state.usage = await api("GET", "/api/usage"); } catch { return; }
  renderUsage(state.usage);
}

function renderUsage(u) {
  const fill = $("#st-fill"), pct = $("#st-pct"), text = $("#st-text");
  if (u.quota) {
    const p = Math.min(100, u.percent);
    fill.style.width = Math.max(p, u.used ? 1 : 0) + "%";
    fill.className = p >= 90 ? "full" : p >= 75 ? "warn" : "";
    pct.textContent = u.percent + "%";
    text.textContent = `Đã dùng ${fmtSize(u.used)} / ${fmtSize(u.quota)}`;
  } else {
    fill.style.width = "100%"; fill.className = "unlimited";
    pct.textContent = "∞";
    text.textContent = `Đã dùng ${fmtSize(u.used)} · không giới hạn`;
  }
}

async function usageDialog() {
  await loadUsage();
  const u = state.usage; if (!u) return;
  const row = (k, v) => el("tr", {}, el("td", { class: "muted" }, k), el("td", { class: "num" }, v));
  const table = el("table", { class: "usage-table" },
    row("Đã dùng trên Telegram", fmtSize(u.used)),
    row("Giới hạn", u.quota ? fmtSize(u.quota) : "Không giới hạn"),
    row("Phần trăm", u.quota ? u.percent + "%" : "—"),
    row("Còn lại", u.quota ? fmtSize(u.remaining) : "Không giới hạn"),
    row("Tổng kích thước file (kể cả bản sao)", fmtSize(u.logical)),
    row("Số file / thư mục", `${u.files} / ${u.folders}`),
    row("Ổ đĩa máy chạy app còn trống", `${fmtSize(u.disk_free)} / ${fmtSize(u.disk_total)}`));
  const input = el("input", { type: "number", min: "0", step: "any",
    value: u.quota ? String(+(u.quota / 1024 ** 3).toPrecision(6)) : "", placeholder: "Để trống = không giới hạn" });
  const ok = await dialog({ title: "Dung lượng", okText: "Lưu giới hạn", body: [table,
    el("p", { class: "muted" }, "Telegram không giới hạn tổng dung lượng. Bạn có thể tự đặt một mức (GB) để theo dõi như thanh dung lượng Google Drive. Bản sao không tốn thêm dung lượng."),
    el("label", {}, "Giới hạn (GB)", input)] });
  if (!ok) return;
  const gb = input.value.trim() === "" ? 0 : Number(input.value);
  try { state.usage = await api("PUT", "/api/usage/quota", { gb }); renderUsage(state.usage); toast("Đã lưu giới hạn"); }
  catch (e) { toast(e.message, true); }
}
$("#storage").addEventListener("click", usageDialog);

// ---------- cài đặt: khoá API Telegram ----------
async function settingsDialog() {
  let cfg = null, remoteMsg = null;
  try { cfg = await api("GET", "/api/config"); }
  catch (e) { if (e.status === 403) remoteMsg = e.message; else return toast(e.message, true); }

  const info = el("div", { class: "settings-sec" }, el("h4", {}, "Khoá API Telegram"));
  if (remoteMsg || cfg.source === "env") {
    info.append(el("p", { class: "muted" }, remoteMsg
      ? "App đang chạy ở chế độ có mật khẩu, nên trang web không đọc hay sửa được khoá API. Trên Render: đổi ở Environment (TG_API_ID, TG_API_HASH, TG_SESSION). Trên máy nhà (serve-lan): tắt nó, chạy python -m tgdrive rồi đổi trong ⚙ ngay trên máy đó."
      : `Đang dùng api_id ${cfg.api_id}, api_hash ${cfg.api_hash_hint}, lấy từ biến môi trường hệ thống. Đổi ở đó rồi khởi động lại app.`));
    return dialog({ title: "⚙ Cài đặt", okText: "Đóng", body: [info] });
  }

  const id = el("input", { inputmode: "numeric", required: "", autocomplete: "off", placeholder: "Ví dụ 1234567" });
  const hash = el("input", { type: "password", required: "", autocomplete: "new-password", spellcheck: "false",
    placeholder: "32 ký tự 0-9, a-f", pattern: "[0-9a-fA-F]{32}", maxlength: "32" });
  const agree = el("input", { type: "checkbox", required: "" });
  info.append(
    el("p", { class: "muted" }, `Đang dùng: api_id ${cfg.api_id ?? "—"} · api_hash ${cfg.api_hash_hint ?? "—"} (file .env trên máy này). api_hash không bao giờ được gửi ngược ra trình duyệt.`),
    el("h4", {}, "Đổi sang khoá khác"),
    el("label", {}, "api_id mới", id),
    el("label", {}, "api_hash mới", hash),
    el("div", { class: "warnbox" }, "Khi đổi: app sao lưu danh mục, ", el("b", {}, "đăng xuất và thu hồi phiên Telegram hiện tại"),
      ", xoá file phiên, lưu khoá mới rồi yêu cầu đăng nhập lại bằng số điện thoại + mã Telegram. File của bạn không mất."),
    el("label", { class: "check" }, agree, "Tôi hiểu và muốn đổi khoá API"));
  const ok = await dialog({ title: "⚙ Cài đặt", okText: "Đổi khoá và đăng nhập lại", danger: true, body: [info] });
  const newHash = hash.value; hash.value = "";
  if (!ok) return;
  try {
    await api("POST", "/api/config/change", { api_id: Number(id.value), api_hash: newHash, confirm: agree.checked });
    toast("Đã đổi khoá API. Hãy đăng nhập lại Telegram.");
    boot();
  } catch (e) { toast(e.message, true); }
}
$("#btn-settings").addEventListener("click", settingsDialog);

function renderCrumbs(path, searching = false) {
  const c = $("#crumbs"); c.replaceChildren();
  c.append(el("a", { href: "#", onclick: (e) => { e.preventDefault(); $("#search").value = ""; openFolder(null); } }, "🏠 Drive"));
  if (searching) { c.append(el("span", { class: "sep" }, "›"), el("span", {}, "Kết quả tìm kiếm")); return; }
  for (const p of path) {
    c.append(el("span", { class: "sep" }, "›"),
      el("a", { href: "#", onclick: (e) => { e.preventDefault(); openFolder(p.id); } }, p.name));
  }
}

function openFolder(id) { state.folderId = id; clearSelection(); refresh(); }

// ---------- loại file ----------
const KINDS = {
  image: ["jpg", "jpeg", "png", "gif", "webp", "bmp", "svg", "avif"],
  video: ["mp4", "webm", "mkv", "mov", "m4v"],
  audio: ["mp3", "m4a", "ogg", "opus", "flac", "wav", "aac"],
  pdf: ["pdf"],
  text: ["txt", "md", "log", "csv", "json", "xml", "yml", "yaml", "ini", "cfg", "py", "js", "ts", "html", "css",
         "sql", "sh", "bat", "ps1", "java", "c", "cpp", "h", "cs", "go", "rs", "php", "rb", "srt", "vtt"],
};
function kindOf(name) {
  const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
  for (const [k, exts] of Object.entries(KINDS)) if (exts.includes(ext)) return k;
  return "other";
}
const hasThumb = (f) => !f.encrypted && (kindOf(f.name) === "image" || kindOf(f.name) === "video");
const thumbUrl = (f) => `/api/files/${f.id}/thumb`;
const streamUrl = (f) => `/api/files/${f.id}/stream`;

// ---------- chế độ xem ----------
state.view = localStorage.getItem("tgd-view") === "grid" ? "grid" : "list";
function setView(v) {
  state.view = v; localStorage.setItem("tgd-view", v);
  $("#btn-view").textContent = v === "grid" ? "☰ Danh sách" : "▦ Lưới";
  renderRows(state.folders || [], state.files || []);
}

function fileOps(f) {
  return [
    el("button", { class: "link", title: "Tải về", onclick: (e) => { e.stopPropagation(); download(f); } }, "⬇"),
    ...(f.encrypted ? [] : [el("button", { class: "link", title: "Chia sẻ link công khai", onclick: (e) => { e.stopPropagation(); shareItem("file", f); } }, "🔗")]),
    el("button", { class: "link", title: "Đổi tên", onclick: (e) => { e.stopPropagation(); renameFile(f); } }, "✏️"),
    el("button", { class: "link", title: "Di chuyển", onclick: (e) => { e.stopPropagation(); moveItem("file", f); } }, "📂"),
    el("button", { class: "link danger", title: "Xoá", onclick: (e) => { e.stopPropagation(); deleteFile(f); } }, "🗑"),
  ];
}
function folderOps(f) {
  return [
    el("button", { class: "link", title: "Chia sẻ link công khai", onclick: (e) => { e.stopPropagation(); shareItem("folder", f); } }, "🔗"),
    el("button", { class: "link", title: "Đổi tên", onclick: (e) => { e.stopPropagation(); renameFolder(f); } }, "✏️"),
    el("button", { class: "link", title: "Di chuyển", onclick: (e) => { e.stopPropagation(); moveItem("folder", f); } }, "📂"),
    el("button", { class: "link danger", title: "Xoá", onclick: (e) => { e.stopPropagation(); deleteFolder(f); } }, "🗑"),
  ];
}

function thumbBox(f) {
  const box = el("div", { class: "thumb" });
  const icon = el("span", { class: "big-icon" }, f.encrypted ? "🔒" : fileIcon(f.name));
  box.append(icon);
  if (hasThumb(f)) {
    const img = el("img", { loading: "lazy", alt: "", src: thumbUrl(f) });
    img.addEventListener("load", () => icon.remove());
    img.addEventListener("error", () => img.remove());
    box.append(img);
  }
  if (kindOf(f.name) === "video" && !f.encrypted) box.append(el("span", { class: "play" }, "▶"));
  return box;
}

function renderRows(folders, files) {
  state.folders = folders; state.files = files;
  const grid = state.view === "grid";
  $("table.files").hidden = grid; $("#grid").hidden = !grid;
  const rows = $("#rows"); rows.replaceChildren();
  const tiles = $("#grid"); tiles.replaceChildren();
  if (grid) {
    for (const f of folders) {
      tiles.append(decorateItem(el("div", { class: "tile", title: f.name },
        el("div", { class: "thumb" }, el("span", { class: "big-icon" }, "📁")),
        el("div", { class: "tname" }, f.name),
        el("div", { class: "tops" }, ...folderOps(f))), "folder", f));
    }
    for (const f of files) {
      tiles.append(decorateItem(el("div", { class: "tile", title: `${f.name} · ${fmtSize(f.size)}` },
        thumbBox(f),
        el("div", { class: "tname" }, f.name),
        el("div", { class: "tops" }, ...fileOps(f))), "file", f));
    }
  } else {
    for (const f of folders) {
      rows.append(decorateItem(el("tr", {},
        el("td", {}, el("div", { class: "name" }, el("span", { class: "icon" }, "📁"),
          el("a", { href: "#", onclick: (e) => { e.preventDefault(); openFolder(f.id); } }, f.name))),
        el("td", { class: "num" }, "—"), el("td", { class: "date" }, ""),
        el("td", { class: "ops" }, ...folderOps(f))), "folder", f));
    }
    for (const f of files) {
      const name = el("div", { class: "name" }, el("span", { class: "icon" }, fileIcon(f.name)),
        el("a", { href: "#", title: "Xem", onclick: (e) => { e.preventDefault(); openViewer(f); } }, f.name));
      if (f.encrypted) name.append(el("span", { class: "lock", title: "Đã mã hoá" }, "🔒"));
      rows.append(decorateItem(el("tr", {},
        el("td", {}, name),
        el("td", { class: "num" }, fmtSize(f.size)),
        el("td", { class: "date" }, fmtDate(f.created_at)),
        el("td", { class: "ops" }, ...fileOps(f))), "file", f));
    }
  }
  afterRender();
  $("#empty").hidden = folders.length + files.length > 0;
  $("#empty").textContent = state.searching ? "Không tìm thấy file nào." : "Thư mục trống. Kéo thả file vào đây để tải lên.";
}

$("#btn-view").addEventListener("click", () => setView(state.view === "grid" ? "list" : "grid"));
$("#btn-view").textContent = state.view === "grid" ? "☰ Danh sách" : "▦ Lưới";

let searchTimer;
$("#search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(refresh, 250); });

// ---------- actions ----------
async function run(fn, okMsg) {
  try { await fn(); if (okMsg) toast(okMsg); } catch (e) { toast(e.message, true); }
  refresh();
}

$("#btn-newfolder").addEventListener("click", async () => {
  const name = await askText("Thư mục mới", "Tên thư mục");
  if (name) run(() => api("POST", "/api/folders", { name, parent_id: state.folderId }));
});

async function renameFolder(f) {
  const name = await askText("Đổi tên thư mục", "Tên mới", f.name);
  if (name && name !== f.name) undoable(() => api("PATCH", `/api/folders/${f.id}`, { name }), `Đã đổi tên “${f.name}”`);
}
async function renameFile(f) {
  const name = await askText("Đổi tên file", "Tên mới", f.name);
  if (name && name !== f.name) undoable(() => api("PATCH", `/api/files/${f.id}`, { name }), `Đã đổi tên “${f.name}”`);
}

async function moveItem(kind, item) {
  moveItemsTo(kind === "file" ? [item.id] : [], kind === "folder" ? [item.id] : [], `“${item.name}”`);
}
function deleteFolder(f) { deleteItems([], [f.id], `“${f.name}”`); }
function deleteFile(f) { deleteItems([f.id], [], `“${f.name}”`); }

async function download(f) {
  let password = null;
  if (f.encrypted) {
    password = await askText("File đã mã hoá", "Nhập mật khẩu để giải mã", "", "password");
    if (!password) return;
  }
  try {
    const { job_id } = await api("POST", `/api/files/${f.id}/prepare`, { password });
    state.seenJobs.add(job_id);
    pollJobs(true);
  } catch (e) { toast(e.message, true); }
}

// ---------- chia sẻ link công khai ----------
const shareUrl = (path) => location.origin + path;

function linkBox(url) {
  const input = el("input", { value: url, readonly: "" });
  const copy = el("button", { type: "button", onclick: async () => {
    try { await navigator.clipboard.writeText(url); copy.textContent = "✓ Đã chép"; }
    catch { input.select(); document.execCommand("copy"); copy.textContent = "✓ Đã chép"; }
  } }, "Chép link");
  return el("div", { class: "share-link" }, input, copy);
}

async function shareItem(kind, item) {
  const exp = el("select", {},
    el("option", { value: "" }, "Không hết hạn"), el("option", { value: "1" }, "1 ngày"),
    el("option", { value: "7" }, "7 ngày"), el("option", { value: "30" }, "30 ngày"));
  const note = state.remote ? [] : [el("p", { class: "muted" },
    "App đang chạy trên máy bạn, nên link chỉ mở được trên máy này. Dùng bản trên Render để người khác mở được.")];
  const ok = await dialog({ title: `Chia sẻ “${item.name}”`, okText: "Tạo link", body: [
    el("p", {}, kind === "folder"
      ? "Ai có link đều xem và tải được mọi file trong thư mục này (cả thư mục con), trừ file mã hoá. Họ không thấy gì khác trong Drive của bạn."
      : "Ai có link đều xem và tải được file này. Họ không thấy gì khác trong Drive của bạn."),
    el("label", {}, "Hết hạn", exp), ...note] });
  if (!ok) return;
  let r;
  try { r = await api("POST", "/api/shares", { kind, id: item.id, days: exp.value ? Number(exp.value) : null }); }
  catch (e) { return toast(e.message, true); }
  await dialog({ title: "Link chia sẻ", okText: "Xong", body: [linkBox(shareUrl(r.path)),
    el("p", { class: "muted" }, "Thu hồi bất cứ lúc nào ở nút 🔗 Đã chia sẻ trên thanh công cụ.")] });
}

$("#btn-shares").addEventListener("click", async () => {
  let shares;
  try { shares = await api("GET", "/api/shares"); } catch (e) { return toast(e.message, true); }
  const list = el("ul", { class: "share-list" });
  if (!shares.length) list.append(el("li", { class: "muted" }, "Chưa chia sẻ gì."));
  for (const s of shares) {
    const exp = s.expires ? `hết hạn ${fmtDate(s.expires)}` : "không hết hạn";
    const li = el("li", {},
      el("span", { class: "n", title: s.name }, (s.kind === "folder" ? "📁 " : "📄 ") + s.name),
      el("span", { class: "muted" }, exp),
      el("button", { type: "button", class: "link", title: "Chép link", onclick: async (e) => {
        await navigator.clipboard.writeText(shareUrl(`/s/${s.token}`)).catch(() => {});
        e.target.textContent = "✓";
      } }, "📋"),
      el("button", { type: "button", class: "link danger", title: "Thu hồi link", onclick: async () => {
        try { await api("DELETE", `/api/shares/${s.token}`); li.remove(); toast("Đã thu hồi link"); }
        catch (err) { toast(err.message, true); }
      } }, "Thu hồi"));
    list.append(li);
  }
  await dialog({ title: "Link đã chia sẻ", okText: "Đóng", body: [list] });
});

// ---------- đồng bộ từ kênh Telegram ----------
$("#btn-sync").addEventListener("click", async (ev) => {
  const btn = ev.currentTarget; btn.disabled = true;
  try {
    const { imported } = await api("POST", "/api/sync");
    toast(imported ? `Đã thêm ${imported} file từ Telegram vào thư mục “Từ Telegram”` : "Không có file mới trong kênh");
    refresh();
  } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
});

// Server tự đồng bộ mỗi 60 giây; trang tự làm mới danh sách để hiện file mới.
setInterval(() => {
  if (!$("#view-drive").hidden && !document.hidden && !$("#dlg").open && !state.searching && $("#viewer").hidden) refresh();
}, 30000);

// ---------- upload ----------
$("#btn-upload").addEventListener("click", () => $("#file-input").click());
$("#file-input").addEventListener("change", (ev) => { uploadFiles([...ev.target.files]); ev.target.value = ""; });

async function uploadFiles(files) {
  if (!files.length) return;
  let password = null;
  if ($("#chk-encrypt").checked) {
    const p1 = el("input", { type: "password", required: "" });
    const p2 = el("input", { type: "password", required: "" });
    const ok = await dialog({ title: "Mật khẩu mã hoá", okText: "Tải lên", body: [
      el("p", { class: "muted" }, "Mật khẩu không được lưu ở đâu cả. Quên mật khẩu là mất file."),
      el("label", {}, "Mật khẩu", p1), el("label", {}, "Nhập lại", p2)] });
    if (!ok) return;
    if (p1.value !== p2.value) return toast("Hai mật khẩu không khớp", true);
    password = p1.value;
  }
  const folderId = state.folderId;
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file, file.name);
    if (folderId != null) fd.append("folder_id", String(folderId));
    if (password) fd.append("password", password);
    const row = showLocalUpload(file);
    try {
      const { job_id } = await uploadWithProgress(fd, row);
      state.seenJobs.add(job_id); state.refreshOnDone.add(job_id);
      pollJobs(true);
    } catch (e) {
      if (e.name !== "AbortError") toast(`${file.name}: ${e.message}`, true);
      else toast(`Đã huỷ tải lên ${file.name}`);
    } finally { hideLocalUpload(file); }
  }
}

// ---------- tiến độ ----------
function fmtDuration(s) {
  if (!isFinite(s) || s < 0) return "";
  s = Math.round(s);
  if (s < 60) return s + " giây";
  if (s < 3600) return Math.floor(s / 60) + " phút " + (s % 60 ? (s % 60) + " giây" : "");
  return Math.floor(s / 3600) + " giờ " + Math.round((s % 3600) / 60) + " phút";
}

// Đo tốc độ trung bình trượt (~5 giây gần nhất) để số liệu không nhảy loạn.
function makeMeter() {
  const samples = [];
  return (done, total) => {
    const now = performance.now();
    samples.push([now, done]);
    while (samples.length > 2 && now - samples[0][0] > 5000) samples.shift();
    const [t0, d0] = samples[0];
    const speed = now - t0 > 300 ? ((done - d0) * 1000) / (now - t0) : 0;
    const pct = total ? Math.min(100, (100 * done) / total) : 0;
    const eta = speed > 0 ? (total - done) / speed : NaN;
    return { pct, speed, eta };
  };
}

function progressText(done, total, m) {
  const parts = [`${fmtSize(done)} / ${fmtSize(total)}`];
  if (m.speed > 0) parts.push(fmtSize(m.speed) + "/s");
  const left = fmtDuration(m.eta);
  return [parts.join(" · "), left ? "còn " + left : ""];
}

// fetch() không báo tiến độ gửi lên, nên dùng XMLHttpRequest.
function uploadWithProgress(fd, row) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    row.abort = () => xhr.abort();
    const meter = makeMeter();
    xhr.open("POST", "/api/upload");
    xhr.setRequestHeader("X-TGDrive", "1");
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const m = meter(e.loaded, e.total);
      if (e.loaded >= e.total) row.set("Máy chủ đang nhận file…", 100, `${fmtSize(e.total)}`, "");
      else row.set(Math.floor(m.pct) + "%", m.pct, ...progressText(e.loaded, e.total, m));
    };
    xhr.onload = () => {
      let data = null; try { data = JSON.parse(xhr.responseText); } catch { /* không phải JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(data);
      const err = new Error(data && typeof data.detail === "string" ? data.detail : `Lỗi ${xhr.status}`);
      err.status = xhr.status; reject(err);
    };
    xhr.onerror = () => reject(new Error("Mất kết nối tới máy chủ"));
    xhr.onabort = () => { const e = new Error("Đã huỷ"); e.name = "AbortError"; reject(e); };
    xhr.send(fd);
  });
}

const localUploads = new Map();
function showLocalUpload(file) {
  const state_ = el("span", { class: "state" }, "Đang chờ…");
  const bar = el("progress", { max: "100", value: "0" });
  const left = el("span"), right = el("span");
  const cancel = el("button", { class: "link jcancel", title: "Huỷ tải lên", type: "button" }, "✕");
  const li = el("li", { class: "job running" },
    el("div", { class: "phase" }, "Bước 1/2 · Gửi lên máy chủ"),
    el("div", { class: "row" }, el("span", { class: "jname", title: file.name }, "⬆ " + file.name),
      el("span", {}, state_, cancel)),
    bar, el("div", { class: "meta" }, left, right));
  li.dataset.local = "1";
  const row = { li, set(label, pct, l = "", r = "") {
    state_.textContent = label; bar.value = pct; left.textContent = l; right.textContent = r;
  } };
  cancel.addEventListener("click", () => row.abort?.());
  localUploads.set(file, row); $("#job-list").prepend(li); $("#jobs").hidden = false;
  return row;
}
function hideLocalUpload(file) { localUploads.get(file)?.li.remove(); localUploads.delete(file); }

const dz = $("#dropzone");
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
dz.addEventListener("dragleave", (e) => { if (!dz.contains(e.relatedTarget)) dz.classList.remove("over"); });
dz.addEventListener("drop", (e) => {
  e.preventDefault(); dz.classList.remove("over");
  uploadFiles([...e.dataTransfer.files].filter((f) => f.size > 0 || f.type !== ""));
});

// ---------- jobs ----------
const jobDone = new Set();
const jobMeters = new Map();
async function pollJobs(force = false) {
  clearTimeout(state.pollTimer);
  let jobs = [];
  try { jobs = await api("GET", "/api/jobs"); } catch { /* bỏ qua, thử lại sau */ }
  const list = $("#job-list");
  for (const li of [...list.children]) if (!li.dataset.local && li.dataset.id) li.remove();
  const mine = jobs.filter((j) => state.seenJobs.has(j.id));
  for (const j of mine) {
    const label = j.state === "running" ? (j.total ? Math.floor((100 * j.done) / j.total) + "%" : "…")
      : j.state === "done" ? "Xong" : "Lỗi: " + j.error;
    const li = el("li", { class: "job " + j.state });
    if (j.state === "running") li.append(el("div", { class: "phase" },
      j.kind === "upload" ? "Bước 2/2 · Đẩy lên Telegram" : "Đang lấy từ Telegram"));
    li.append(el("div", { class: "row" },
      el("span", { class: "jname", title: j.name }, (j.kind === "upload" ? "⬆ " : "⬇ ") + j.name),
      el("span", { class: "state" }, label)));
    if (j.state === "running") {
      if (!jobMeters.has(j.id)) jobMeters.set(j.id, makeMeter());
      const m = jobMeters.get(j.id)(j.done, j.total);
      const [l, r] = j.total ? progressText(j.done, j.total, m) : ["", ""];
      li.append(el("progress", { max: String(j.total || 1), value: String(j.done) }),
        el("div", { class: "meta" }, el("span", {}, l), el("span", {}, r)));
    } else jobMeters.delete(j.id);
    li.dataset.id = j.id;
    list.append(li);
    if (j.state !== "running" && !jobDone.has(j.id)) {
      jobDone.add(j.id);
      if (j.kind === "download" && j.state === "done" && j.token) window.location.href = "/api/downloads/" + j.token;
      if (j.kind === "download" && j.state === "error") toast(`${j.name}: ${j.error}`, true);
      if (state.refreshOnDone.has(j.id)) refresh();
    }
  }
  $("#jobs").hidden = list.children.length === 0;
  const running = mine.some((j) => j.state === "running");
  state.pollTimer = setTimeout(pollJobs, running || force ? 700 : 3000);
}

window.addEventListener("beforeunload", (e) => {
  if (localUploads.size) { e.preventDefault(); e.returnValue = ""; }
});

boot();
