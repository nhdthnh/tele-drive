"use strict";
// Chế độ sáng / tối. Nạp trong <head> để đặt màu trước khi trang hiện (không nháy trắng).
// "auto" theo cài đặt của hệ điều hành; lựa chọn được nhớ trong trình duyệt.
(function () {
  const KEY = "tgd-theme";
  const ORDER = ["auto", "light", "dark"];
  const LABEL = { auto: "◐ Tự động", light: "☀ Sáng", dark: "☾ Tối" };
  const get = () => { try { return localStorage.getItem(KEY) || "auto"; } catch { return "auto"; } };

  function apply(mode) {
    if (mode === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", mode);
    for (const b of document.querySelectorAll("[data-theme-toggle]")) {
      const icon = document.createElement("span"), text = document.createElement("span");
      icon.textContent = LABEL[mode].slice(0, 1); text.className = "theme-label"; text.textContent = " " + LABEL[mode].slice(2);
      b.replaceChildren(icon, text);
      b.title = "Giao diện: " + LABEL[mode].slice(2) + " (bấm để đổi)";
    }
  }

  apply(get());
  window.addEventListener("DOMContentLoaded", () => {
    apply(get());
    for (const b of document.querySelectorAll("[data-theme-toggle]")) {
      b.addEventListener("click", () => {
        const next = ORDER[(ORDER.indexOf(get()) + 1) % ORDER.length];
        try { localStorage.setItem(KEY, next); } catch { /* trình duyệt chặn lưu: vẫn đổi trong lần này */ }
        apply(next);
      });
    }
  });
  window.addEventListener("storage", (e) => { if (e.key === KEY) apply(get()); });  // đồng bộ giữa các tab
})();
