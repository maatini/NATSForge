/*
 * Keyboard input bridge: translates keys into HTMX requests.
 *
 * The server owns all movement state. We only report direction changes
 * ("left", "right", "stop") and fire requests, which keeps request volume low.
 */
(function () {
  'use strict';

  var held = { left: false, right: false };
  var lastDirection = 'stop';

  function currentDirection() {
    if (held.left && !held.right) {
      return 'left';
    }
    if (held.right && !held.left) {
      return 'right';
    }
    return 'stop';
  }

  function syncDirection() {
    var direction = currentDirection();
    if (direction === lastDirection) {
      return;
    }
    lastDirection = direction;
    window.htmx.ajax('POST', '/game/input', {
      values: { direction: direction },
      swap: 'none'
    });
  }

  function setHeld(code, down) {
    if (code === 'ArrowLeft' || code === 'KeyA') {
      held.left = down;
      return true;
    }
    if (code === 'ArrowRight' || code === 'KeyD') {
      held.right = down;
      return true;
    }
    return false;
  }

  document.addEventListener('keydown', function (event) {
    if (setHeld(event.code, true)) {
      event.preventDefault();
      syncDirection();
      return;
    }
    if (event.code === 'Space') {
      event.preventDefault();
      if (!event.repeat) {
        window.htmx.ajax('POST', '/game/shoot', { swap: 'none' });
      }
    }
  });

  document.addEventListener('keyup', function (event) {
    if (setHeld(event.code, false)) {
      event.preventDefault();
      syncDirection();
    }
  });

  // Releasing focus must not leave the ship drifting forever.
  window.addEventListener('blur', function () {
    held.left = false;
    held.right = false;
    syncDirection();
  });
})();
