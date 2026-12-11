// Space Invaders client networking. Opens the WebSocket directly, forwards
// keyboard input to the authoritative engine and hands every JSON snapshot to
// the canvas renderer. Audio blips are triggered from snapshot differences.
(function () {
  "use strict";

  var socket = null;
  var reconnectTimer = null;
  var lastScore = 0;
  var lastLives = 3;
  var wasOver = false;

  var blocked = {
    ArrowLeft: true,
    ArrowRight: true,
    ArrowUp: true,
    ArrowDown: true,
    " ": true
  };

  function tone(name) {
    var audio = window.SpaceAudio;
    if (audio && typeof audio[name] === "function") {
      audio[name]();
    }
  }

  function renderer() {
    return window.SpaceRender || null;
  }

  function send(message) {
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(message));
    }
  }

  function connect() {
    var scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(scheme + "//" + window.location.host + "/ws");

    socket.addEventListener("open", function () {
      tone("resume");
    });

    socket.addEventListener("message", function (event) {
      var snap;
      try {
        snap = JSON.parse(event.data);
      } catch (err) {
        return;
      }
      var view = renderer();
      if (view && typeof view.pushSnapshot === "function") {
        view.pushSnapshot(snap);
      }
      playSnapshotAudio(snap);
    });

    socket.addEventListener("close", function () {
      socket = null;
      if (reconnectTimer === null) {
        reconnectTimer = window.setTimeout(function () {
          reconnectTimer = null;
          connect();
        }, 1000);
      }
    });
  }

  function playSnapshotAudio(snap) {
    if (typeof snap.score === "number") {
      if (snap.score > lastScore) {
        tone("hit");
      }
      lastScore = snap.score;
    }
    if (typeof snap.lives === "number") {
      if (snap.lives < lastLives) {
        tone("lifeLost");
      }
      lastLives = snap.lives;
    }
    if (snap.gameOver && !wasOver) {
      tone("gameOver");
    }
    wasOver = !!snap.gameOver;
  }

  function restart() {
    lastScore = 0;
    lastLives = 3;
    wasOver = false;
    var view = renderer();
    if (view && typeof view.reset === "function") {
      view.reset();
    }
    send({ action: "restart" });
  }

  document.addEventListener("keydown", function (event) {
    if (blocked[event.key]) {
      event.preventDefault();
    }
    tone("resume");
    if (event.key === " ") {
      tone("shoot");
    }
    if (event.repeat) {
      return;
    }
    if (event.key === "r" || event.key === "R") {
      restart();
      return;
    }
    send({ key: event.key, type: "keydown" });
  }, { capture: true });

  document.addEventListener("keyup", function (event) {
    if (blocked[event.key]) {
      event.preventDefault();
    }
    send({ key: event.key, type: "keyup" });
  }, { capture: true });

  function wireRestartButton() {
    var button = document.getElementById("restart");
    if (button) {
      button.addEventListener("click", restart);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wireRestartButton);
  } else {
    wireRestartButton();
  }

  connect();
})();
