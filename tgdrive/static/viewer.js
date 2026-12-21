"use strict";
// Trình xem toàn màn hình: ảnh, video, nhạc, PDF, văn bản.
// Dùng chung cho app chính (app.js) và trang chia sẻ (share.js). Trang nạp viewer.js phải có sẵn:
// $, el, state, kindOf, fileIcon, fmtSize, fmtDate, hasThumb, thumbUrl, streamUrl, download, toast.

const viewer = {
  list: [],          // các file trong thư mục lúc mở
  idx: 0,
  token: null,       // link tạm của file mã hoá đang xem (xoá khi rời đi)
  slideTimer: null,
  scale: 1,
  passwords: new Map(), // mật khẩu đã nhập trong lần mở này (chỉ giữ trong bộ nhớ trang)
  loadSeq: 0,
};

function openViewer(f) {
  viewer.list = (state.files || []).slice();
  viewer.idx = Math.max(0, viewer.list.findIndex((x) => x.id === f.id));
  if (!viewer.list.length) viewer.list = [f];
  $("#viewer").hidden = false;
  document.body.style.overflow = "hidden";
  buildStrip();
  showItem(viewer.idx);
}

function closeViewer() {
  stopSlideshow();
  leaveCurrent();
  $("#viewer").hidden = true;
  $("#v-stage").replaceChildren();
  document.body.style.overflow = "";
  viewer.passwords.clear();
}

function leaveCurrent() {
  viewer.loadSeq++;
  for (const m of $("#v-stage").querySelectorAll("video, audio")) { m.pause(); m.removeAttribute("src"); m.load(); }
  if (viewer.token) {
    api("DELETE", `/api/downloads/${viewer.token}`).catch(() => {});
    viewer.token = null;
  }
}

function current() { return viewer.list[viewer.idx]; }

function go(delta) {
  if (viewer.list.length < 2) return;
  showItem((viewer.idx + delta + viewer.list.length) % viewer.list.length);
}

function showItem(i) {
  leaveCurrent();
  viewer.idx = i;
  viewer.scale = 1;
  const f = current();
  $("#v-title").textContent = f.name;
  $("#v-count").textContent = viewer.list.length > 1 ? `${i + 1} / ${viewer.list.length}` : "";
  $("#v-prev").hidden = $("#v-next").hidden = viewer.list.length < 2;
  renderInfo(f);
  markStrip();
  const stage = $("#v-stage");
  stage.className = "v-stage";
  stage.replaceChildren();
  if (f.encrypted) return showEncrypted(f);
  renderMedia(f, streamUrl(f));
}

// ---------- hiển thị theo loại ----------
function renderMedia(f, src) {
  const stage = $("#v-stage");
  const kind = kindOf(f.name);
  if (kind === "image") {
    const img = el("img", { class: "v-img", alt: f.name, src });
    img.addEventListener("click", () => toggleActualSize(img));
    img.addEventListener("error", () => unsupported(f, "Không hiển thị được ảnh này."));
    stage.append(img);
  } else if (kind === "video") {
    const v = el("video", { class: "v-video", controls: "", autoplay: "", playsinline: "", preload: "metadata", src });
    if (!f.encrypted) v.setAttribute("poster", thumbUrl(f));
    v.addEventListener("error", () => unsupported(f,
      "Trình duyệt không phát được video này (thường do mã hoá HEVC hoặc âm thanh AC3/DTS trong file MKV)."));
    stage.append(v);
  } else if (kind === "audio") {
    stage.append(el("div", { class: "v-audio" },
      el("div", { class: "v-audio-icon" }, "🎵"),
      el("div", { class: "v-audio-name" }, f.name),
      el("audio", { controls: "", autoplay: "", src })));
  } else if (kind === "pdf") {
    stage.append(el("iframe", { class: "v-pdf", src, title: f.name }));
  } else if (kind === "text") {
    showText(f, src);
  } else {
    unsupported(f, "Chưa xem trước được loại file này.");
  }
}

async function showText(f, src) {
  const seq = viewer.loadSeq;
  const pre = el("pre", { class: "v-text" }, "Đang tải…");
  $("#v-stage").append(pre);
  try {
    const limit = 1024 * 1024;
    const r = await fetch(src, { headers: { Range: `bytes=0-${limit - 1}` } });
    if (!r.ok) throw new Error(`Lỗi ${r.status}`);
    const buf = await r.arrayBuffer();
    if (seq !== viewer.loadSeq) return;
    let text = new TextDecoder("utf-8").decode(buf);
    if (f.size > limit) text += "\n\n… (chỉ hiện 1 MB đầu, tải về để xem toàn bộ)";
    pre.textContent = text;
  } catch (e) {
    if (seq === viewer.loadSeq) pre.textContent = "Không tải được nội dung: " + e.message;
  }
}

function unsupported(f, msg) {
  const stage = $("#v-stage");
  stage.replaceChildren(el("div", { class: "v-unsupported" },
    el("div", { class: "v-big" }, f.encrypted ? "🔒" : fileIcon(f.name)),
    el("p", {}, msg),
    el("button", { class: "primary", onclick: () => download(f) }, "⬇ Tải về")));
}

function toggleActualSize(img) {
  const stage = $("#v-stage");
  const on = !stage.classList.contains("actual");
  stage.classList.toggle("actual", on);
  viewer.scale = 1; img.style.transform = "";
}

$("#v-stage").addEventListener("wheel", (e) => {
  const img = $("#v-stage .v-img");
  if (!img) return;
  e.preventDefault();
  viewer.scale = Math.min(6, Math.max(1, viewer.scale * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
  img.style.transform = viewer.scale === 1 ? "" : `scale(${viewer.scale})`;
}, { passive: false });

// ---------- file mã hoá ----------
async function showEncrypted(f) {
  const seq = viewer.loadSeq;
  const stage = $("#v-stage");
  const status = el("p", {}, "File này đã được mã hoá.");
  const btn = el("button", { class: "primary" }, "🔑 Nhập mật khẩu để xem");
  stage.replaceChildren(el("div", { class: "v-unsupported" }, el("div", { class: "v-big" }, "🔒"), status, btn));
  const start = async (password) => {
    btn.hidden = true;
    status.textContent = "Đang tải và giải mã… 0%";
    try {
      const { job_id } = await api("POST", `/api/files/${f.id}/prepare`, { password, inline: true });
      while (true) {
        await new Promise((r) => setTimeout(r, 400));
        if (seq !== viewer.loadSeq) return;
        const j = (await api("GET", "/api/jobs")).find((x) => x.id === job_id);
        if (!j) throw new Error("Mất tác vụ");
        if (j.state === "running") {
          status.textContent = `Đang tải và giải mã… ${j.total ? Math.floor((100 * j.done) / j.total) : 0}%`;
          continue;
        }
        if (j.state === "error") throw new Error(j.error);
        if (seq !== viewer.loadSeq) { api("DELETE", `/api/downloads/${j.token}`).catch(() => {}); return; }
        viewer.passwords.set(f.id, password);
        viewer.token = j.token;
        stage.replaceChildren();
        renderMedia(f, `/api/downloads/${j.token}?inline=1`);
        return;
      }
    } catch (e) {
      if (seq !== viewer.loadSeq) return;
      viewer.passwords.delete(f.id);
      status.textContent = e.message;
      btn.hidden = false;
    }
  };
  btn.addEventListener("click", async () => {
    const pw = await askText("File đã mã hoá", "Mật khẩu", "", "password");
    if (pw) start(pw);
  });
  if (viewer.passwords.has(f.id)) start(viewer.passwords.get(f.id));
}

// ---------- thông tin ----------
function renderInfo(f) {
  const where = (state.lastPath || []).map((p) => p.name).join(" / ") || state.rootName || "Drive";
  const rows = [
    ["Tên", f.name], ["Kích thước", fmtSize(f.size)], ["Ngày tải lên", fmtDate(f.created_at)],
    ["Thư mục", where], ["Mã hoá", f.encrypted ? "Có 🔒" : "Không"],
  ];
  $("#v-panel").replaceChildren(el("h3", {}, "Thông tin"),
    ...rows.map(([k, v]) => el("div", { class: "v-row" }, el("span", {}, k), el("b", {}, v))));
}
$("#v-info").addEventListener("click", () => { $("#v-panel").hidden = !$("#v-panel").hidden; });

// ---------- dải ảnh nhỏ ----------
function buildStrip() {
  const strip = $("#v-strip");
  strip.replaceChildren();
  strip.hidden = viewer.list.length < 2;
  viewer.list.forEach((f, i) => {
    const cell = el("button", { class: "v-cell", title: f.name, onclick: () => showItem(i) });
    cell.append(el("span", {}, f.encrypted ? "🔒" : fileIcon(f.name)));
    if (hasThumb(f)) {
      const img = el("img", { loading: "lazy", alt: "", src: thumbUrl(f) });
      img.addEventListener("error", () => img.remove());
      cell.append(img);
    }
    strip.append(cell);
  });
}
function markStrip() {
  const cells = $("#v-strip").children;
  for (let i = 0; i < cells.length; i++) cells[i].classList.toggle("on", i === viewer.idx);
  cells[viewer.idx]?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
}

// ---------- trình chiếu ----------
function startSlideshow() {
  const images = viewer.list.filter((f) => kindOf(f.name) === "image" && !f.encrypted);
  if (!images.length) return toast("Thư mục này không có ảnh để trình chiếu");
  $("#v-slide").textContent = "⏸ Dừng";
  if (kindOf(current().name) !== "image") nextImage();
  viewer.slideTimer = setInterval(nextImage, 4000);
}
function nextImage() {
  for (let k = 1; k <= viewer.list.length; k++) {
    const i = (viewer.idx + k) % viewer.list.length;
    const f = viewer.list[i];
    if (kindOf(f.name) === "image" && !f.encrypted) return showItem(i);
  }
}
function stopSlideshow() {
  clearInterval(viewer.slideTimer); viewer.slideTimer = null;
  $("#v-slide").textContent = "▶ Trình chiếu";
}
$("#v-slide").addEventListener("click", () => (viewer.slideTimer ? stopSlideshow() : startSlideshow()));

// ---------- điều khiển ----------
$("#v-close").addEventListener("click", closeViewer);
$("#v-prev").addEventListener("click", () => { stopSlideshow(); go(-1); });
$("#v-next").addEventListener("click", () => { stopSlideshow(); go(1); });
$("#v-dl").addEventListener("click", () => download(current()));
$("#v-stage").addEventListener("click", (e) => { if (e.target.id === "v-stage") closeViewer(); });

document.addEventListener("keydown", (e) => {
  if ($("#viewer").hidden || $("#dlg")?.open) return;
  const media = e.target.closest?.("video, audio");
  if (e.key === "Escape") closeViewer();
  else if (e.key === "ArrowLeft" && !media) { stopSlideshow(); go(-1); }
  else if (e.key === "ArrowRight" && !media) { stopSlideshow(); go(1); }
  else if (e.key === "i" || e.key === "I") $("#v-info").click();
  else if (e.key === "s" || e.key === "S") $("#v-slide").click();
});

let touchX = null;
$("#v-stage").addEventListener("touchstart", (e) => { touchX = e.touches[0].clientX; }, { passive: true });
$("#v-stage").addEventListener("touchend", (e) => {
  if (touchX === null || viewer.scale > 1) return;
  const dx = e.changedTouches[0].clientX - touchX;
  touchX = null;
  if (Math.abs(dx) > 60) { stopSlideshow(); go(dx > 0 ? -1 : 1); }
});
