// Shared, page-agnostic behaviour (no inline handlers: CSP forbids them).
(function () {
  // Theme toggle
  document.querySelectorAll("[data-theme-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("mq-theme", next); } catch (e) {}
    });
  });

  // Flash messages fade out
  document.querySelectorAll(".flash").forEach(function (el, i) {
    setTimeout(function () { el.classList.add("flash-out"); }, 4500 + i * 400);
    setTimeout(function () { el.remove(); }, 5200 + i * 400);
  });

  // Confirm destructive forms
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      if (!window.confirm(form.getAttribute("data-confirm"))) e.preventDefault();
    });
  });

  // Password strength meter (indicative only; the server enforces policy)
  document.querySelectorAll("input[data-strength]").forEach(function (input) {
    var bar = input.parentElement.querySelector(".strength-bar");
    if (!bar) return;
    input.addEventListener("input", function () {
      var v = input.value, s = 0;
      if (v.length >= 10) s++;
      if (v.length >= 14) s++;
      if (/[a-z]/.test(v) && /[A-Z]/.test(v)) s++;
      if (/\d/.test(v)) s++;
      if (/[^A-Za-z0-9]/.test(v)) s++;
      bar.style.width = (s / 5) * 100 + "%";
      bar.dataset.level = s <= 1 ? "weak" : s <= 3 ? "ok" : "strong";
    });
  });
})();
