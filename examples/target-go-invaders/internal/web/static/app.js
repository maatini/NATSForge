// Small browser shim around the server-authoritative game.
//
// HTMX turns keydown/keyup events into POSTs to /input/*. This script only
// prevents the browser from scrolling the page for game keys and makes sure a
// held key is released when the tab loses focus, so the ship cannot get stuck.
(function () {
  "use strict";

  var gameKeys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", " "];

  document.addEventListener("keydown", function (event) {
    if (gameKeys.indexOf(event.key) !== -1) {
      event.preventDefault();
    }
  });

  function release() {
    if (!window.fetch) {
      return;
    }
    window.fetch("/input/release", { method: "POST", keepalive: true }).catch(function () {
      // Releasing is best effort; the next key event corrects the state.
    });
  }

  window.addEventListener("blur", release);
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      release();
    }
  });
})();
