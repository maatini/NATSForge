// Space Invaders audio: short square-wave blips generated with the WebAudio
// API. The audio context is created lazily and resumed on the first keypress,
// as browsers require a user gesture before audio may play.
(function () {
  "use strict";

  var ctx = null;

  function context() {
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) {
      return null;
    }
    if (!ctx) {
      ctx = new AC();
    }
    if (ctx.state === "suspended") {
      ctx.resume();
    }
    return ctx;
  }

  function beep(frequency, duration, type, volume) {
    var audio = context();
    if (!audio) {
      return;
    }
    var osc = audio.createOscillator();
    var gain = audio.createGain();
    osc.type = type || "square";
    osc.frequency.setValueAtTime(frequency, audio.currentTime);
    gain.gain.setValueAtTime(volume || 0.05, audio.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + duration);
    osc.connect(gain).connect(audio.destination);
    osc.start();
    osc.stop(audio.currentTime + duration);
  }

  window.SpaceAudio = {
    resume: function () {
      context();
    },
    shoot: function () {
      beep(880, 0.06, "square", 0.04);
    },
    hit: function () {
      beep(220, 0.12, "sawtooth", 0.06);
    },
    lifeLost: function () {
      beep(140, 0.3, "square", 0.07);
    },
    gameOver: function () {
      beep(110, 0.5, "triangle", 0.08);
    }
  };
})();
