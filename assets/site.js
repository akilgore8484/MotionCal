// ---- Settings you may edit -------------------------------------------------
// Your Ko-fi page, for example "https://ko-fi.com/motioncal". Leave "" until it exists:
// the Ko-fi buttons then say the page is coming soon.
var MOTIONCAL_KOFI = "https://ko-fi.com/motioncal";
// Your GitHub Sponsors page, for example "https://github.com/sponsors/akilgore8484".
// Leave "" until GitHub has approved it: the button then says it is coming soon.
var MOTIONCAL_SPONSORS = "";
// ---------------------------------------------------------------------------

// Menu button for narrow screens.
(function () {
  var b = document.querySelector(".menu"), n = document.getElementById("nav");
  if (!b || !n) return;
  b.addEventListener("click", function () {
    var open = n.classList.toggle("open");
    b.setAttribute("aria-expanded", open ? "true" : "false");
  });
})();

// Support buttons: links marked data-kofi or data-sponsors.
(function () {
  function wire(attr, url, soon) {
    var links = document.querySelectorAll("a[" + attr + "]");
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      if (url) {
        a.href = url;
        a.rel = "noopener";
      } else {
        a.removeAttribute("href");
        a.setAttribute("aria-disabled", "true");
        a.textContent = soon;
      }
    }
  }
  wire("data-kofi", MOTIONCAL_KOFI, "Ko-fi page coming soon");
  wire("data-sponsors", MOTIONCAL_SPONSORS, "GitHub Sponsors coming soon");
})();

// Supporters list: read from supporters.json beside the pages (edit that file to add names).
(function () {
  var list = document.getElementById("supporters");
  if (!list || !window.fetch) return;
  var empty = document.getElementById("supporters-empty");
  fetch("supporters.json", { cache: "no-cache" })
    .then(function (r) { return r.ok ? r.json() : []; })
    .then(function (data) {
      var people = (data && data.supporters) || [];
      people.forEach(function (p) {
        if (!p || !p.name) return;
        var li = document.createElement("li");
        li.textContent = p.name;
        if (p.since) {
          var s = document.createElement("small");
          s.textContent = "since " + p.since;
          li.appendChild(s);
        }
        list.appendChild(li);
      });
      if (empty) empty.hidden = list.children.length > 0;
    })
    .catch(function () {});
})();
