(function () {
  'use strict';

  var body = document.body;
  var menuBtn = document.getElementById('cms-menu-btn');
  var backdrop = document.getElementById('cms-backdrop');

  function setSidebar(open) {
    if (!body || !backdrop) return;
    body.classList.toggle('sidebar-open', !!open);
    backdrop.hidden = !open;
    if (menuBtn) menuBtn.setAttribute('aria-expanded', String(!!open));
  }

  if (menuBtn) {
    menuBtn.addEventListener('click', function () {
      setSidebar(!body.classList.contains('sidebar-open'));
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', function () {
      setSidebar(false);
    });
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') setSidebar(false);
  });

  // Konfirmasi untuk aksi destruktif (tombol dengan atribut data-confirm).
  document.addEventListener('click', function (event) {
    var target = event.target;
    var button = target && target.closest ? target.closest('[data-confirm]') : null;
    if (!button) return;
    var message = button.getAttribute('data-confirm');
    if (message && !window.confirm(message)) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);
})();
