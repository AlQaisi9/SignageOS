(function () {
  function getViewportMeta() {
    var meta = document.querySelector('meta[name="viewport"]');
    if (!meta) {
      meta = document.createElement('meta');
      meta.name = 'viewport';
      document.head.appendChild(meta);
    }
    return meta;
  }

  function looksLikeTouchDevice() {
    return (
      ('ontouchstart' in window) ||
      (navigator.maxTouchPoints || 0) > 0 ||
      (window.matchMedia && window.matchMedia('(pointer: coarse)').matches)
    );
  }

  function looksLikeMobileUserAgent() {
    var ua = navigator.userAgent || '';
    return /Android|iPhone|iPad|iPod|Mobile|Windows Phone/i.test(ua);
  }

  function looksLikeDesktopRequestOnSmallDevice() {
    var shortestSide = Math.min(window.screen.width || 0, window.screen.height || 0);
    if (!looksLikeTouchDevice()) {
      return false;
    }
    if (looksLikeMobileUserAgent()) {
      return false;
    }
    return shortestSide > 0 && shortestSide <= 1024;
  }

  function applyViewportMode() {
    var meta = getViewportMeta();
    if (looksLikeDesktopRequestOnSmallDevice()) {
      document.documentElement.setAttribute('data-browser-desktop-request', '1');
      meta.setAttribute('content', 'width=1366, initial-scale=0.28, viewport-fit=cover');
      return;
    }
    document.documentElement.removeAttribute('data-browser-desktop-request');
    meta.setAttribute('content', 'width=device-width, initial-scale=1, viewport-fit=cover');
  }

  applyViewportMode();
})();
