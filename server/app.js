'use strict';

const crypto = require('node:crypto');
const express = require('express');
const session = require('express-session');
const helmet = require('helmet');

const { SqliteSessionStore } = require('./session-store');
const { PageCatalog } = require('./pages');
const { createAuthMiddleware } = require('./middleware/auth');
const { csrfProtection, ensureCsrfToken } = require('./middleware/csrf');
const { createAuthRouter } = require('./routes/auth');
const { createReaderRouter } = require('./routes/reader');
const { createCmsRouter } = require('./routes/cms');
const { hashPassword } = require('./security/passwords');
const { createAuditLogger, defaultLandingFor, actionLabel } = require('./utils');

function formatDateTime(value) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  try {
    return new Intl.DateTimeFormat('id-ID', {
      dateStyle: 'medium',
      timeStyle: 'short',
      timeZone: 'Asia/Jakarta',
    }).format(date);
  } catch (err) {
    return date.toISOString();
  }
}

async function createApp(config, store) {
  const app = express();
  const catalog = new PageCatalog(config.outputDir);
  const audit = createAuditLogger(store);
  const dummyHash = await hashPassword(crypto.randomBytes(24).toString('hex'));

  app.disable('x-powered-by');
  app.set('trust proxy', config.trustProxy);
  app.set('views', config.viewsDir);
  app.set('view engine', 'ejs');

  // ---------- Security headers ----------
  const cspDirectives = {
    defaultSrc: ["'self'"],
    scriptSrc: ["'self'"],
    styleSrc: ["'self'", "'unsafe-inline'"],
    imgSrc: ["'self'", 'data:'],
    fontSrc: ["'self'", 'data:'],
    connectSrc: ["'self'"],
    frameSrc: ["'self'"],
    objectSrc: ["'none'"],
    baseUri: ["'self'"],
    formAction: ["'self'"],
    frameAncestors: ["'self'"],
  };
  if (!config.isProduction) cspDirectives.upgradeInsecureRequests = null;

  app.use(helmet({
    contentSecurityPolicy: { useDefaults: true, directives: cspDirectives },
    crossOriginEmbedderPolicy: false,
    frameguard: { action: 'sameorigin' },
    referrerPolicy: { policy: 'strict-origin-when-cross-origin' },
    hsts: config.isProduction ? { maxAge: 15552000, includeSubDomains: true } : false,
    crossOriginResourcePolicy: { policy: 'same-origin' },
  }));
  app.use((req, res, next) => {
    res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()');
    res.setHeader('X-Robots-Tag', 'noindex, nofollow');
    res.setHeader('Cache-Control', 'no-store');
    next();
  });

  // ---------- Body & session ----------
  app.use(express.urlencoded({ extended: false, limit: '50kb', parameterLimit: 100 }));

  const sessionStore = new SqliteSessionStore(store, { defaultTtlMs: config.session.maxAgeMs });
  app.use(session({
    name: config.session.cookieName,
    secret: config.session.secret,
    store: sessionStore,
    resave: false,
    saveUninitialized: false,
    rolling: true,
    cookie: {
      httpOnly: true,
      sameSite: 'lax',
      secure: config.session.secureCookie,
      path: '/',
      maxAge: config.session.maxAgeMs,
    },
  }));

  const { loadUser, requireAuth, requirePasswordChanged, requireAdmin } = createAuthMiddleware(store, config);
  app.use(loadUser);

  // Locals + CSRF token + flash.
  app.use((req, res, next) => {
    res.locals.currentUser = req.user || null;
    res.locals.csrfToken = ensureCsrfToken(req);
    res.locals.currentPath = req.path;
    res.locals.flash = null;
    res.locals.formatDateTime = formatDateTime;
    res.locals.actionLabel = actionLabel;
    res.locals.homePath = req.user ? defaultLandingFor(req.user) : '/login';
    req.flash = (type, message) => {
      if (req.session) req.session.flash = { type, message };
    };
    if (req.session && req.session.flash) {
      res.locals.flash = req.session.flash;
      delete req.session.flash;
    }
    next();
  });

  app.use(csrfProtection);

  // ---------- Public routes (allowlist ketat) ----------
  const auth = createAuthRouter({ store, config, audit, dummyHash });
  app.use(auth.publicRouter);

  // ---------- Default deny: semua route lain wajib login ----------
  app.use(requireAuth);

  app.get('/', (req, res) => res.redirect(302, defaultLandingFor(req.user)));
  app.post('/logout', auth.logout);

  // Aset statis CMS (CSS/JS) hanya untuk user yang sudah login.
  app.use('/cms/static', express.static(config.publicDir, {
    index: false,
    dotfiles: 'deny',
    fallthrough: true,
    redirect: false,
    cacheControl: false,
  }));

  // Paksa ganti password sementara sebelum mengakses konten/CMS.
  app.use(requirePasswordChanged);

  // ---------- Reader (terlindungi) ----------
  app.use(
    '/reader',
    (req, res, next) => {
      if (req.originalUrl.split('?')[0] === '/reader') return res.redirect(301, '/reader/');
      return next();
    },
    createReaderRouter({ store, catalog, outputDir: config.outputDir }),
  );

  // ---------- CMS (terlindungi) ----------
  app.use('/cms', createCmsRouter({ store, catalog, audit, requireAuth, requireAdmin }));

  // ---------- 404 ----------
  app.use((req, res) => {
    if (req.path.startsWith('/reader/') || req.path === '/reader') {
      return res.status(404).type('text/plain').send('Halaman tidak ditemukan.');
    }
    return res.status(404).render('message', {
      title: 'Tidak ditemukan',
      message: 'Halaman yang Anda cari tidak ditemukan.',
    });
  });

  // ---------- Error handler ----------
  // eslint-disable-next-line no-unused-vars
  app.use((err, req, res, next) => {
    if (res.headersSent) return next(err);
    const status = Number(err && (err.status || err.statusCode)) || 500;
    if (status >= 500) console.error('[server error]', err && err.stack ? err.stack : err);
    let message = 'Terjadi kesalahan pada server.';
    if (status === 400) message = 'Permintaan tidak valid.';
    else if (status === 413) message = 'Data yang dikirim terlalu besar.';
    else if (status === 404) message = 'Halaman yang Anda cari tidak ditemukan.';
    if (req.path && (req.path.startsWith('/reader/') || req.path === '/reader')) {
      return res.status(status).type('text/plain').send(message);
    }
    return res.status(status).render('message', {
      title: status === 404 ? 'Tidak ditemukan' : 'Terjadi kesalahan',
      message,
    });
  });

  return app;
}

module.exports = { createApp, formatDateTime };
