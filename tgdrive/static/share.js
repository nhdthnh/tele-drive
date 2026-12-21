"use strict";
// Trang công khai của link chia sẻ: chỉ xem danh sách và tải xuống, không có gì khác.

const $ = (s) => document.querySelector(s);
const token = decodeURIComponent(location.pathname.split("/").filter(Boolean).pop() || "");
const base = `/api/public/${encodeURIComponent(token)}`;
const state = { folderId: null, view: localStorage.getItem("tgd-share-view") === "list" ? "list" : "grid" };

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
function fmtSize(n) {
  if (n < 1024) return n + " B";
  const u = ["KB", "MB", "GB", "TB"]; let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < u.length - 1);
  return n.toFixed(n < 10 ? 1 : 0) + " " + u[i];
}
const fmtDate = (s) => new Date(s * 1000).toLocaleString("vi-VN", { dateStyle: "short", timeStyle: "short" });
const extOf = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");
const IMAGE = ["jpg", "jpeg", "png", "gif", "webp", "bmp", "avif"], VIDEO = ["mp4", "webm", "mkv", "mov", "m4v"];
function fileIcon(name) {
  const ext = extOf(name);
  if (IMAGE.includes(ext) || ext === "heic") return "🖼";
  if (VIDEO.includes(ext) || ext === "avi") return "🎞";
  if (["mp3", "wav", "flac", "m4a", "ogg"].includes(ext)) return "🎵";
  if (["zip", "rar", "7z", "tar", "gz"].includes(ext)) return "🗜";
  if (ext === "pdf") return "📕";
  return "📄";
}
const dlUrl = (f) => `${base}/files/${f.id}/download`;

// ---- các hàm trình xem (viewer.js) cần ----
const KINDS = {
  image: IMAGE, video: VIDEO, audio: ["mp3", "m4a", "ogg", "opus", "flac", "wav", "aac"], pdf: ["pdf"],
  text: ["txt", "md", "log", "csv", "json", "xml", "yml", "yaml", "ini", "cfg", "py", "js", "ts", "html", "css",
         "sql", "sh", "bat", "ps1", "java", "c", "cpp", "h", "cs", "go", "rs", "php", "rb", "srt", "vtt"],
};
function kindOf(name) {
  const ext = extOf(name);
  for (const [k, exts] of Object.entries(KINDS)) if (exts.includes(ext)) return k;
  return "other";
}
const hasThumb = (f) => kindOf(f.name) === "image" || kindOf(f.name) === "video";
const thumbUrl = (f) => `${base}/files/${f.id}/thumb`;
const streamUrl = (f) => `${base}/files/${f.id}/stream`;
function download(f) {
  const a = el("a", { href: dlUrl(f), download: f.name });
  document.body.append(a); a.click(); a.remove();
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast"; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 3500);
}

function thumbBox(f) {
  const box = el("div", { class: "thumb" });
  const icon = el("span", { class: "big-icon" }, fileIcon(f.name));
  box.append(icon);
  const ext = extOf(f.name);
  if (IMAGE.includes(ext) || VIDEO.includes(ext)) {
    const img = el("img", { loading: "lazy", alt: "", src: `${base}/files/${f.id}/thumb` });
    img.addEventListener("load", () => icon.remove());
    img.addEventListener("error", () => img.remove());
    box.append(img);
  }
  if (VIDEO.includes(ext)) box.append(el("span", { class: "play" }, "▶"));
  return box;
}

const dlButton = (f, text = "⬇") =>
  el("a", { class: "btn-dl", href: dlUrl(f), download: f.name, title: `Tải xuống ${f.name}`,
            onclick: (e) => e.stopPropagation() }, text);

async function load() {
  const url = `${base}/list` + (state.folderId != null ? `?folder_id=${state.folderId}` : "");
  let data;
  try {
    const r = await fetch(url, { credentials: "omit" });
    if (!r.ok) throw new Error(r.status);
    data = await r.json();
  } catch {
    $("#share-main").hidden = true; $("#share-missing").hidden = false;
    document.title = "Link không còn hiệu lực";
    return;
  }
  $("#share-main").hidden = false; $("#share-missing").hidden = true;
  $("#share-title").textContent = data.name;
  document.title = data.name;
  state.data = data;
  state.files = data.files;                       // danh sách cho trình xem (←/→)
  state.lastPath = [{ name: data.name }, ...data.path];
  state.rootName = data.name;
  renderCrumbs(data);
  render();
}

function renderCrumbs(data) {
  const c = $("#crumbs"); c.replaceChildren();
  const icon = data.kind === "folder" ? "📁 " : "";
  c.append(el("a", { href: "#", onclick: (e) => { e.preventDefault(); open(null); } }, icon + data.name));
  for (const p of data.path) {
    c.append(el("span", { class: "sep" }, "›"),
      el("a", { href: "#", onclick: (e) => { e.preventDefault(); open(p.id); } }, p.name));
  }
}

function open(folderId) { state.folderId = folderId; load(); }

function render() {
  const { folders, files } = state.data;
  const grid = state.view === "grid";
  $("#btn-view").textContent = grid ? "☰ Danh sách" : "▦ Lưới";
  $("table.files").hidden = grid; $("#grid").hidden = !grid;
  const rows = $("#rows"); rows.replaceChildren();
  const tiles = $("#grid"); tiles.replaceChildren();
  if (grid) {
    for (const f of folders) {
      tiles.append(el("div", { class: "tile", title: f.name, onclick: () => open(f.id) },
        el("div", { class: "thumb" }, el("span", { class: "big-icon" }, "📁")),
        el("div", { class: "tname" }, f.name)));
    }
    for (const f of files) {
      tiles.append(el("div", { class: "tile", title: `${f.name} · ${fmtSize(f.size)}`, onclick: () => openViewer(f) },
        thumbBox(f), el("div", { class: "tname" }, f.name),
        el("div", { class: "tdl" }, dlButton(f, "⬇ Tải xuống"))));
    }
  } else {
    for (const f of folders) {
      rows.append(el("tr", {},
        el("td", {}, el("div", { class: "name" }, el("span", { class: "icon" }, "📁"),
          el("a", { href: "#", onclick: (e) => { e.preventDefault(); open(f.id); } }, f.name))),
        el("td", { class: "num" }, "—"), el("td", { class: "date" }, ""), el("td", { class: "ops" })));
    }
    for (const f of files) {
      rows.append(el("tr", {},
        el("td", {}, el("div", { class: "name" }, el("span", { class: "icon" }, fileIcon(f.name)),
          el("a", { href: "#", title: "Xem", onclick: (e) => { e.preventDefault(); openViewer(f); } }, f.name))),
        el("td", { class: "num" }, fmtSize(f.size)),
        el("td", { class: "date" }, fmtDate(f.created_at)),
        el("td", { class: "ops" }, dlButton(f))));
    }
  }
  $("#empty").hidden = folders.length + files.length > 0;
}

$("#btn-view").addEventListener("click", () => {
  state.view = state.view === "grid" ? "list" : "grid";
  localStorage.setItem("tgd-share-view", state.view);
  render();
});

load();
