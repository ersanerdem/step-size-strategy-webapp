/* Shared page behaviour: light / dark theme switch, language hint, copy buttons. */
(function () {
  "use strict";

  var root = document.documentElement;
  var toggle = document.getElementById("theme-toggle");

  function setTheme(theme) {
    root.setAttribute("data-bs-theme", theme);
    try { window.localStorage.setItem("theme", theme); } catch (e) { /* storage may be blocked */ }
    document.dispatchEvent(new CustomEvent("themechange", { detail: { theme: theme } }));
  }

  if (toggle) {
    toggle.addEventListener("click", function () {
      setTheme(root.getAttribute("data-bs-theme") === "dark" ? "light" : "dark");
    });
  }

  /* Suggest the Turkish page to visitors whose browser prefers Turkish (no automatic redirect:
     search engines and people who chose English keep the English page). */
  var hint = document.getElementById("lang-hint");
  if (hint) {
    var wanted = hint.getAttribute("data-suggest");
    var languages = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""];
    var prefersWanted = String(languages[0] || "").toLowerCase().indexOf(wanted) === 0;
    var dismissed = false;
    try { dismissed = window.localStorage.getItem("langHintDismissed") === "1"; } catch (e) {}
    if (prefersWanted && !dismissed) { hint.classList.remove("d-none"); }
    var close = document.getElementById("lang-hint-close");
    if (close) {
      close.addEventListener("click", function () {
        hint.classList.add("d-none");
        try { window.localStorage.setItem("langHintDismissed", "1"); } catch (e) {}
      });
    }
  }

  /* Anonymous usage counter: siteCount("csv", "hatanalizicl") adds one to today's count of that
     event on that page. Nothing about the visitor is sent or stored. */
  var countUrl = document.body.getAttribute("data-count-url");
  window.siteCount = function (event, page) {
    if (!countUrl) { return; }
    var data = new FormData();
    data.append("event", event);
    data.append("page", page || "");
    try {
      if (navigator.sendBeacon && navigator.sendBeacon(countUrl, data)) { return; }
      fetch(countUrl, { method: "POST", body: data, credentials: "omit", keepalive: true }).catch(function () {});
    } catch (e) { /* counting must never break the page */ }
  };

  /* Copy buttons: <button class="code-copy" data-copy-target="#id" data-copied="Copied"> with an
     icon and a <span> label. Falls back to selecting the text when the browser cannot copy. */
  function copyText(value) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(value).catch(function () { return copyWithSelection(value); });
    }
    return copyWithSelection(value);
  }

  window.siteCopy = copyText; /* used by the solver page (Colab button) */

  function copyWithSelection(value) {
    return new Promise(function (resolve, reject) { /* older browsers, plain http, blocked clipboard */
      var area = document.createElement("textarea");
      area.value = value;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      document.body.removeChild(area);
      if (ok) { resolve(); } else { reject(new Error("copy")); }
    });
  }

  function selectContents(node) {
    var range = document.createRange();
    range.selectNodeContents(node);
    var selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-copy-target]") : null;
    if (!button) { return; }
    var source = document.querySelector(button.getAttribute("data-copy-target"));
    if (!source) { return; }
    var label = button.querySelector("span");
    var icon = button.querySelector(".bi");
    var original = label ? label.textContent : "";
    copyText(source.textContent).then(function () {
      if (button.getAttribute("data-count")) {
        window.siteCount(button.getAttribute("data-count"), button.getAttribute("data-count-page"));
      }
      if (label) { label.textContent = button.getAttribute("data-copied") || original; }
      if (icon) { icon.className = "bi bi-check2"; }
      window.setTimeout(function () {
        if (label) { label.textContent = original; }
        if (icon) { icon.className = "bi bi-clipboard"; }
      }, 1800);
    }).catch(function () { selectContents(source); });
  });
})();
