'use strict';

const fs = require('node:fs');
const path = require('node:path');
const express = require('express');

function createReaderRouter({ store, catalog, outputDir }) {
  const router = express.Router();
  const viewerPath = path.join(outputDir, 'viewer.html');
  const NAV_FALLBACK_RE = /(<script type="application\/json" id="nav-fallback">)([\s\S]*?)(<\/script>)/;
  let viewerTemplate = null;
  let viewerMtimeMs = -1;

  function getViewerTemplate() {
    const stat = fs.statSync(viewerPath);
    if (viewerTemplate === null || stat.mtimeMs !== viewerMtimeMs) {
      viewerTemplate = fs.readFileSync(viewerPath, 'utf8');
      viewerMtimeMs = stat.mtimeMs;
    }
    return viewerTemplate;
  }

  router.use((req, res, next) => {
    res.setHeader('Cache-Control', 'private, no-store');
    next();
  });

  // Indeks sidebar dinamis (judul/grup dari CMS, halaman tersembunyi dihilangkan).
  router.get('/nav_index.json', (req, res) => {
    const nav = catalog.buildNav(store.listPageOverrides());
    res.json(nav);
  });

  // Shell viewer dinamis: fallback nav yang tertanam di viewer.html ikut
  // menerapkan override CMS sehingga tidak membocorkan halaman tersembunyi.
  router.get(['/', '/viewer.html'], (req, res, next) => {
    try {
      const template = getViewerTemplate();
      const navJson = JSON.stringify(catalog.buildNav(store.listPageOverrides())).replace(/</g, '\\u003c');
      let html = NAV_FALLBACK_RE.test(template)
        ? template.replace(NAV_FALLBACK_RE, (match, open, oldJson, close) => open + navJson + close)
        : template;
      const userRole = req.user ? req.user.role : '';
      const roleScript = `<script>window.__USER_ROLE__ = '${userRole}';</script>\n`;
      html = html.replace('</head>', roleScript + '</head>');
      res.type('html').send(html);
    } catch (err) {
      next(err);
    }
  });

  // Halaman yang disembunyikan lewat CMS tidak boleh diakses user biasa,
  // termasuk lewat variasi encoding/path.
  router.use('/pages', (req, res, next) => {
    let decoded;
    try {
      decoded = decodeURIComponent(req.path);
    } catch (err) {
      return res.status(400).type('text/plain').send('Permintaan tidak valid.');
    }
    const normalized = decoded.replace(/\\/g, '/');
    const file = path.posix.basename(normalized).toLowerCase();
    const match = /^(page-\d{4})\.html$/.exec(file);
    if (match && catalog.hasPage(match[1])) {
      const override = store.getPageOverride(match[1]);
      if (override && override.is_hidden && req.user.role !== 'admin') {
        return res.status(404).render('message', {
          title: 'Halaman tidak ditemukan',
          message: 'Halaman yang Anda cari tidak tersedia.',
        });
      }
    }
    return next();
  });

  router.use(express.static(outputDir, {
    index: 'viewer.html',
    dotfiles: 'deny',
    fallthrough: true,
    redirect: true,
    etag: true,
    lastModified: true,
    cacheControl: false,
  }));

  return router;
}

module.exports = { createReaderRouter };
