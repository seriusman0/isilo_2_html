/* Runtime kecil yang ikut dimuat di setiap pages/page-XXXX.html.
 * Tugasnya:
 *  - memberi tahu viewer halaman aktif (pageId + anchor) lewat postMessage;
 *  - meneruskan klik tautan lintas-halaman ke viewer;
 *  - tetap bisa dipakai berdiri sendiri (tanpa viewer) dengan pindah file
 *    relatif di dalam folder pages/.
 */
(function () {
  'use strict';

  function postToParent(message) {
    if (window.parent && window.parent !== window) {
      try {
        window.parent.postMessage(message, '*');
      } catch (err) {
        /* abaikan: tetap jalan sebagai halaman mandiri */
      }
    }
  }

  function getPageId() {
    return (document.body && document.body.getAttribute('data-page-id')) || '';
  }

  function getAnchor() {
    var hash = window.location.hash || '';
    if (!hash || hash === '#') return '';
    try {
      return decodeURIComponent(hash.slice(1));
    } catch (err) {
      return hash.slice(1);
    }
  }

  function notify() {
    postToParent({
      type: 'isilo:page',
      pageId: getPageId(),
      anchor: getAnchor()
    });
  }

  document.addEventListener('click', function (event) {
    var target = event.target;
    var link = target && target.closest ? target.closest('a.isilo-link') : null;
    if (!link) return;

    var href = link.getAttribute('href') || '';
    if (href.charAt(0) !== '#' || href.length < 2) return;

    var targetId = href.slice(1);
    if (document.getElementById(targetId)) {
      return; // anchor di halaman ini: biarkan browser menggulir normal
    }

    event.preventDefault();
    if (window.parent && window.parent !== window) {
      postToParent({ type: 'isilo:navigate', targetId: targetId });
      return;
    }

    var match = /^(page-\d{4})/.exec(targetId);
    if (match) {
      window.location.href = match[1] + '.html#' + encodeURIComponent(targetId);
    }
  });

  window.addEventListener('hashchange', notify);
  window.addEventListener('load', notify);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', notify);
  } else {
    notify();
  }
})();
