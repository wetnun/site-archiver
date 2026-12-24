// Random quote and page load time, which PHP used to render on the server.
(function () {
  "use strict";

  // One quote per line in /quotes.txt. If it cannot be loaded, the quote
  // already in the page stays.
  function randomQuote() {
    var el = document.getElementById("random-quote");
    if (!el) return;
    fetch("/quotes.txt")
      .then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.text();
      })
      .then(function (text) {
        var lines = text.split("\n").filter(function (l) { return l.trim(); });
        if (lines.length) {
          el.textContent = lines[Math.floor(Math.random() * lines.length)].trim();
        }
      })
      .catch(function () {});
  }

  // Seconds from the start of navigation until the page finished loading,
  // in llama heart beats (same formula as the old PHP).
  function loadTime() {
    var el = document.getElementById("load-llamas");
    if (!el) return;
    var nav = performance.getEntriesByType("navigation")[0];
    var ms = nav && nav.loadEventStart > 0 ? nav.loadEventStart : performance.now();
    var run = Math.round((ms / 1000 / 0.857142) * 1e5) / 1e5;
    el.textContent = String(run).substring(0, 5);
  }

  randomQuote();
  if (document.readyState === "complete") loadTime();
  else window.addEventListener("load", loadTime);
})();
