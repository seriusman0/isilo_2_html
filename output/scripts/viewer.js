/* Viewer iSilo parity: sidebar dari nav_index.json, satu halaman aktif saja.
 *
 * Mode muat:
 *  - http/https : fetch() fragmen <article> dari pages/page-XXXX.html;
 *                 bila gagal, fallback ke iframe.
 *  - file://    : langsung iframe (aman dari CORS file lokal).
 *  - nav_index.json di-fetch saat http/https; saat file:// memakai salinan
 *    JSON ringan yang tertanam di viewer.html (#nav-fallback).
 */
(function () {
  'use strict';

  var app = document.getElementById('app');
  var scroll = document.getElementById('reader-scroll');
  var frame = document.getElementById('page-frame');
  var host = document.getElementById('page-host');
  var toggle = document.getElementById('sidebar-toggle');
  var sidebarClose = document.getElementById('sidebar-close');
  var backdrop = document.getElementById('sidebar-backdrop');
  var filter = document.getElementById('page-filter');
  var pageList = document.getElementById('page-list');
  var prevBtn = document.getElementById('prev-page');
  var nextBtn = document.getElementById('next-page');
  var position = document.getElementById('reader-position');
  var openStandalone = document.getElementById('open-standalone');
  var mobile = window.matchMedia('(max-width: 900px)');

  var nav = null;
  var pages = [];
  var pageById = {};
  var stubIds = {};
  var itemByPage = {};
  var pageItems = [];
  var currentPageId = null;
  var currentAnchor = null;
  var loadToken = 0;

  var canFetch = (window.location.protocol === 'http:' || window.location.protocol === 'https:') &&
    typeof window.fetch === 'function' && typeof window.DOMParser === 'function';

  function isCollapsed() {
    return app.classList.contains('sidebar-collapsed');
  }

  function setCollapsed(collapsed) {
    app.classList.toggle('sidebar-collapsed', !!collapsed);
    if (toggle) toggle.setAttribute('aria-expanded', String(!collapsed));
  }

  function closeSidebarOnMobile() {
    if (mobile.matches) setCollapsed(true);
  }

  if (mobile.matches) setCollapsed(true);

  if (toggle) {
    toggle.addEventListener('click', function () {
      setCollapsed(!isCollapsed());
    });
  }
  if (sidebarClose) {
    sidebarClose.addEventListener('click', function () {
      setCollapsed(true);
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', function () {
      setCollapsed(true);
    });
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && mobile.matches) setCollapsed(true);
  });

  function pagePath(pageId) {
    if (!/^page-\d{4}$/.test(pageId || '')) return '';
    return 'pages/' + pageId + '.html';
  }

  function pageExists(pageId) {
    return !!(pageId && (pageById[pageId] || stubIds[pageId]));
  }

  function fallbackNav() {
    var el = document.getElementById('nav-fallback');
    if (!el) return { pages: [] };
    try {
      return JSON.parse(el.textContent || '{}');
    } catch (err) {
      return { pages: [] };
    }
  }

  function loadNav() {
    if (!canFetch) return Promise.resolve(fallbackNav());
    return fetch('nav_index.json', { cache: 'no-store' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
      })
      .catch(function () {
        return fallbackNav();
      });
  }

  function parseHash() {
    var raw = (window.location.hash || '').replace(/^#/, '');
    if (!raw) return { pageId: null, anchor: null };
    try {
      raw = decodeURIComponent(raw);
    } catch (err) {
      /* pakai raw */
    }
    if (/^page-\d{4}$/.test(raw)) return { pageId: raw, anchor: null };
    var match = /^(page-\d{4})/.exec(raw);
    if (match) return { pageId: match[1], anchor: raw };
    return { pageId: null, anchor: null };
  }

  function setHash(pageId, anchor) {
    var value = '#' + encodeURIComponent(anchor || pageId);
    if (window.location.hash === value) return;
    if (window.history && window.history.replaceState) {
      try {
        window.history.replaceState(null, '', value);
        return;
      } catch (err) {
        /* lanjut ke fallback */
      }
    }
    window.location.hash = value;
  }

  function setMode(mode) {
    if (!scroll || !frame || !host) return;
    if (mode === 'frame') {
      scroll.classList.remove('mode-fetch');
      scroll.classList.add('mode-frame');
      frame.hidden = false;
      host.hidden = true;
    } else {
      scroll.classList.remove('mode-frame');
      scroll.classList.add('mode-fetch');
      frame.hidden = true;
      host.hidden = false;
    }
  }

  function showError(message) {
    setMode('fetch');
    if (frame) frame.removeAttribute('src');
    if (host) {
      host.innerHTML = '';
      var box = document.createElement('div');
      box.className = 'viewer-error';
      var text = document.createElement('p');
      text.textContent = message;
      box.appendChild(text);
      if (currentPageId && pagePath(currentPageId)) {
        var link = document.createElement('a');
        link.href = pagePath(currentPageId);
        link.target = '_blank';
        link.rel = 'noopener';
        link.textContent = 'Buka halaman ini langsung';
        box.appendChild(link);
      }
      host.appendChild(box);
    }
  }

  function setActive(pageId, anchor) {
    currentPageId = pageId;
    currentAnchor = anchor || null;

    pageItems.forEach(function (item) {
      var active = item.getAttribute('data-page-target') === pageId;
      item.classList.toggle('active', active);
      if (active) {
        item.setAttribute('aria-current', 'page');
        if (item.scrollIntoView) {
          try {
            item.scrollIntoView({ block: 'nearest' });
          } catch (err) {
            /* abaikan */
          }
        }
      } else {
        item.removeAttribute('aria-current');
      }
    });

    var entry = pageById[pageId] || null;
    var index = entry ? pages.indexOf(entry) : -1;
    if (position) {
      position.innerHTML = '';
      var strong = document.createElement('strong');
      var number = entry ? String(entry.index).padStart(4, '0') : (pageId || '').replace(/^page-/, '');
      strong.textContent = 'Halaman ' + number;
      position.appendChild(strong);
      if (entry && entry.title) {
        position.appendChild(document.createTextNode(' \u00b7 ' + entry.title));
      } else if (!entry) {
        position.appendChild(document.createTextNode(' \u00b7 Target tautan tidak tersedia'));
      }
      if (index >= 0) {
        position.appendChild(document.createTextNode(' \u00b7 ' + (index + 1) + '/' + pages.length));
      }
    }

    if (prevBtn) prevBtn.disabled = index <= 0;
    if (nextBtn) nextBtn.disabled = index < 0 || index >= pages.length - 1;
    if (openStandalone) {
      var path = pagePath(pageId);
      if (path) {
        openStandalone.href = path;
        openStandalone.classList.remove('is-disabled');
        openStandalone.removeAttribute('aria-disabled');
      } else {
        openStandalone.href = '#';
        openStandalone.classList.add('is-disabled');
        openStandalone.setAttribute('aria-disabled', 'true');
      }
    }
  }

  function loadViaFrame(pageId, anchor, token) {
    setMode('frame');
    if (host) host.innerHTML = '';
    var src = pagePath(pageId);
    if (!src) {
      showError('Halaman tidak ditemukan.');
      return;
    }
    if (anchor) src += '#' + encodeURIComponent(anchor);
    if (frame) frame.src = src;
  }

  function rewriteFragmentPaths(article) {
    var nodes = article.querySelectorAll('[src], [href]');
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      var value = node.getAttribute('src');
      if (value && value.indexOf('../') === 0) {
        node.setAttribute('src', value.slice(3));
      }
      var href = node.getAttribute('href');
      if (href && href.indexOf('../') === 0) {
        node.setAttribute('href', href.slice(3));
      }
    }
    var scripts = article.querySelectorAll('script');
    for (var j = 0; j < scripts.length; j++) scripts[j].remove();
  }

  function loadViaFetch(pageId, anchor, token) {
    var src = pagePath(pageId);
    if (!src) {
      showError('Halaman tidak ditemukan.');
      return;
    }
    fetch(src, { cache: 'no-store' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.text();
      })
      .then(function (text) {
        if (token !== loadToken) return;
        var doc = new DOMParser().parseFromString(text, 'text/html');
        var article = doc.querySelector('article.page-section, article.page-stub');
        if (!article) throw new Error('Fragmen halaman tidak ditemukan');
        rewriteFragmentPaths(article);
        setMode('fetch');
        if (frame) frame.removeAttribute('src');
        if (host) {
          host.innerHTML = '';
          host.appendChild(document.importNode(article, true));
        }
        if (scroll) scroll.scrollTop = 0;
        if (anchor) {
          var target = document.getElementById(anchor);
          if (target && target.scrollIntoView) target.scrollIntoView({ block: 'start' });
        }
      })
      .catch(function () {
        if (token !== loadToken) return;
        loadViaFrame(pageId, anchor, token);
      });
  }

  function navigate(pageId, anchor, options) {
    options = options || {};
    if (!pageExists(pageId)) {
      showError('Halaman ' + pageId + ' tidak tersedia di output ini.');
      return;
    }
    loadToken += 1;
    var token = loadToken;
    setActive(pageId, anchor);
    if (!options.fromHash) setHash(pageId, anchor);
    if (canFetch) loadViaFetch(pageId, anchor, token);
    else loadViaFrame(pageId, anchor, token);
  }

  function navigateToTarget(targetId) {
    if (!targetId) return;
    var match = /^(page-\d{4})/.exec(targetId);
    var pageId = match ? match[1] : '';
    if (!pageId) return;
    var anchor = targetId === pageId ? null : targetId;
    navigate(pageId, anchor);
  }

  function handleFragmentClick(event) {
    var target = event.target;
    var link = target && target.closest ? target.closest('a.isilo-link') : null;
    if (!link) return;
    var href = link.getAttribute('href') || '';
    if (href.charAt(0) !== '#' || href.length < 2) return;
    var targetId = href.slice(1);
    event.preventDefault();
    if (document.getElementById(targetId)) {
      var el = document.getElementById(targetId);
      if (el && el.scrollIntoView) el.scrollIntoView({ block: 'start' });
      currentAnchor = targetId;
      setActive(currentPageId, currentAnchor);
      setHash(currentPageId, currentAnchor);
      return;
    }
    navigateToTarget(targetId);
  }

  function buildSidebar() {
    if (!pageList) return;
    pageList.innerHTML = '';
    pageItems = [];
    itemByPage = {};
    pages.forEach(function (entry) {
      var item = document.createElement('a');
      item.className = 'page-item';
      item.href = entry.path || pagePath(entry.id);
      item.setAttribute('data-page-target', entry.id);
      item.setAttribute('data-page-index', String(entry.index));
      // Tambahkan title asli ke item agar search bisa mengaksesnya
      item.setAttribute('data-page-title', entry.title || '');
      
      var num = document.createElement('span');
      num.className = 'page-item-num';
      num.textContent = String(entry.index).padStart(4, '0');
      var title = document.createElement('span');
      title.className = 'page-item-title';
      title.textContent = entry.title || ('Halaman ' + entry.index);
      item.appendChild(num);
      item.appendChild(title);
      item.addEventListener('click', function (event) {
        event.preventDefault();
        navigate(entry.id, null);
        closeSidebarOnMobile();
      });
      pageList.appendChild(item);
      pageItems.push(item);
      itemByPage[entry.id] = item;
    });
  }

  if (filter) {
    filter.addEventListener('input', function () {
      var query = (filter.value || '').toLowerCase().trim();
      if (query === '') {
        pageItems.forEach(function(item) { item.hidden = false; });
        return;
      }
      
      // Scanning realtime ke setiap halaman
      pageItems.forEach(function (item) {
        var pageId = item.getAttribute('data-page-target');
        var haystack = ((item.getAttribute('data-page-index') || '') + ' ' +
          (item.getAttribute('data-page-title') || '')).toLowerCase();
        
        // Cek apakah sudah di-cache/dimuat?
        // Untuk real-time full scan, kita fetch semua konten jika perlu.
        // Namun untuk efisiensi, kita bisa scan hanya jika judul tidak match.
        if (haystack.indexOf(query) !== -1) {
          item.hidden = false;
        } else {
          // Fallback: Scan isi file page-XXXX.html
          item.hidden = true; // Sembunyikan dulu
          var src = pagePath(pageId);
          fetch(src).then(function(r) { return r.text(); }).then(function(text) {
             if (text.toLowerCase().indexOf(query) !== -1) {
               item.hidden = false;
             }
          });
        }
      });
    });
  }

  if (prevBtn) {
    prevBtn.addEventListener('click', function () {
      var entry = pageById[currentPageId];
      var index = entry ? pages.indexOf(entry) : -1;
      if (index > 0) navigate(pages[index - 1].id, null);
    });
  }
  if (nextBtn) {
    nextBtn.addEventListener('click', function () {
      var entry = pageById[currentPageId];
      var index = entry ? pages.indexOf(entry) : -1;
      if (index >= 0 && index < pages.length - 1) navigate(pages[index + 1].id, null);
    });
  }

  if (host) host.addEventListener('click', handleFragmentClick);

  window.addEventListener('message', function (event) {
    var data = event.data;
    if (!data || typeof data !== 'object') return;
    if (data.type === 'isilo:navigate' && data.targetId) {
      navigateToTarget(String(data.targetId));
      return;
    }
    if (data.type === 'isilo:page' && data.pageId) {
      var pageId = String(data.pageId);
      var anchor = data.anchor ? String(data.anchor) : null;
      if (pageId !== currentPageId || anchor !== currentAnchor) {
        if (pageExists(pageId)) {
          currentPageId = pageId;
          currentAnchor = anchor;
          setActive(pageId, anchor);
          setHash(pageId, anchor);
        }
      }
    }
  });

  window.addEventListener('hashchange', function () {
    var parsed = parseHash();
    if (!parsed.pageId) return;
    if (parsed.pageId === currentPageId && (parsed.anchor || null) === (currentAnchor || null)) return;
    navigate(parsed.pageId, parsed.anchor, { fromHash: true });
  });

  loadNav().then(function (data) {
    nav = data || { pages: [] };
    pages = Array.isArray(nav.pages) ? nav.pages : [];
    pageById = {};
    pages.forEach(function (entry) {
      pageById[entry.id] = entry;
    });
    stubIds = {};
    (Array.isArray(nav.stub_ids) ? nav.stub_ids : []).forEach(function (id) {
      stubIds[id] = true;
    });
    buildSidebar();

    var parsed = parseHash();
    var defaultId = nav.default_page || (pages[0] && pages[0].id) || 'page-0001';
    var pageId = parsed.pageId && pageExists(parsed.pageId) ? parsed.pageId : defaultId;
    if (!pageExists(pageId)) {
      showError('Tidak ada halaman yang dapat ditampilkan.');
      return;
    }
    navigate(pageId, parsed.pageId ? parsed.anchor : null, { fromHash: true });
  }).catch(function () {
    showError('Gagal memuat indeks navigasi.');
  });

  var downloadTxtBtn = document.getElementById('download-txt');
  var downloadPdfBtn = document.getElementById('download-pdf');
  var editPageBtn = document.getElementById('edit-page-btn');

  if (window.__USER_ROLE__ === 'admin' && editPageBtn) {
    editPageBtn.style.display = 'inline-block';
  }

  if (downloadTxtBtn) {
    downloadTxtBtn.addEventListener('click', function () {
      if (!currentPageId) return;
      var src = pagePath(currentPageId);
      fetch(src, { cache: 'no-store' })
        .then(function (res) { return res.text(); })
        .then(function (text) {
          var parser = new DOMParser();
          var doc = parser.parseFromString(text, 'text/html');
          var article = doc.querySelector('article');
          var content = article ? article.textContent : doc.body.textContent;
          content = content.replace(/\n\s*\n/g, '\n\n').trim();
          var blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
          var url = URL.createObjectURL(blob);
          var a = document.createElement('a');
          a.href = url;
          a.download = currentPageId + '.txt';
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
          URL.revokeObjectURL(url);
        })
        .catch(function () { alert('Gagal mengunduh file TXT.'); });
    });
  }

  if (downloadPdfBtn) {
    downloadPdfBtn.addEventListener('click', function () {
      if (!currentPageId) return;
      var src = pagePath(currentPageId);
      var win = window.open(src, '_blank');
      if (win) {
        win.addEventListener('load', function () {
          try { win.print(); } catch (err) {}
        }, { once: true });
      }
    });
  }

  function updatePageButtons(pageId) {
    if (editPageBtn && window.__USER_ROLE__ === 'admin') {
      editPageBtn.href = '/cms/pages/' + pageId + '/edit';
    }
  }

  window.addEventListener('message', function (event) {
    var data = event.data;
    if (data && data.type === 'isilo:page' && data.pageId) {
      updatePageButtons(data.pageId);
    }
  });

})();
