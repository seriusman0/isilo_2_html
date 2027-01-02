'use strict';

const crypto = require('node:crypto');
const express = require('express');
const { rateLimit } = require('express-rate-limit');
const { verifyPassword } = require('../security/passwords');
const { parseEmail } = require('../validation');
const { safeNextPath, defaultLandingFor } = require('../utils');

function regenerateSession(req) {
  return new Promise((resolve, reject) => {
    req.session.regenerate((err) => (err ? reject(err) : resolve()));
  });
}

function saveSession(req) {
  return new Promise((resolve, reject) => {
    req.session.save((err) => (err ? reject(err) : resolve()));
  });
}

function createAuthRouter({ store, config, audit, dummyHash }) {
  const publicRouter = express.Router();

  const loginLimiter = rateLimit({
    windowMs: config.login.ipWindowMs,
    limit: config.login.ipMax,
    standardHeaders: true,
    legacyHeaders: false,
    handler: (req, res) => {
      res.status(429).set('Retry-After', String(Math.ceil(config.login.ipWindowMs / 1000)));
      return res.render('login', {
        title: 'Masuk',
        email: '',
        next: safeNextPath(req.body && req.body.next),
        error: 'Terlalu banyak percobaan login dari alamat ini. Coba lagi beberapa saat lagi.',
      });
    },
  });

  function renderLoginError(res, status, message, email, next) {
    return res.status(status).render('login', {
      title: 'Masuk',
      email: email || '',
      next: next || '',
      error: message,
    });
  }

  publicRouter.get('/login', (req, res) => {
    if (req.user) return res.redirect(302, defaultLandingFor(req.user));
    return res.render('login', {
      title: 'Masuk',
      email: '',
      next: safeNextPath(req.query.next),
      error: null,
    });
  });

  publicRouter.post('/login', loginLimiter, async (req, res) => {
    const emailResult = parseEmail(req.body && req.body.email);
    const password = req.body && typeof req.body.password === 'string' ? req.body.password : '';
    const next = safeNextPath(req.body && req.body.next);
    const emailInput = emailResult.ok ? emailResult.value : String((req.body && req.body.email) || '').trim().slice(0, 254);
    const genericError = 'Email atau password salah.';

    if (!emailResult.ok || !password || password.length > 128) {
      audit(req, 'login_failed', { actorEmail: emailInput, details: { reason: 'invalid_input' } });
      return renderLoginError(res, 401, genericError, emailInput, next);
    }
    const email = emailResult.value;

    const user = store.findUserByEmail(email);
    if (!user) {
      // Tetap jalankan scrypt agar waktu respons tidak membocorkan keberadaan akun.
      await verifyPassword(password, dummyHash);
      audit(req, 'login_failed', { actorEmail: email, details: { reason: 'unknown_account' } });
      return renderLoginError(res, 401, genericError, email, next);
    }

    const now = Date.now();
    if (user.locked_until && new Date(user.locked_until).getTime() > now) {
      audit(req, 'login_failed', {
        actorEmail: email,
        targetType: 'user',
        targetId: user.id,
        details: { reason: 'locked' },
      });
      return renderLoginError(
        res,
        429,
        'Akun sementara dikunci karena terlalu banyak percobaan gagal. Coba lagi beberapa saat lagi.',
        email,
        next,
      );
    }

    const passwordOk = await verifyPassword(password, user.password_hash);
    if (!passwordOk) {
      const result = store.recordFailedLogin(user.id, config.login.accountMaxFailures, config.login.lockMs);
      audit(req, 'login_failed', {
        actorEmail: email,
        targetType: 'user',
        targetId: user.id,
        details: { reason: 'bad_password', attempts: result.attempts, locked: !!result.lockedUntil },
      });
      // Pesan tetap generik; status 429 hanya saat akun baru saja dikunci.
      if (result.lockedUntil) {
        return renderLoginError(
          res,
          429,
          'Akun sementara dikunci karena terlalu banyak percobaan gagal. Coba lagi beberapa saat lagi.',
          email,
          next,
        );
      }
      return renderLoginError(res, 401, genericError, email, next);
    }

    if (!user.is_active) {
      audit(req, 'login_denied', {
        actorEmail: email,
        targetType: 'user',
        targetId: user.id,
        details: { reason: 'inactive' },
      });
      return renderLoginError(res, 403, genericError, email, next);
    }

    store.recordLoginSuccess(user.id, req.ip);

    // Cegah session fixation: buat sesi baru setelah login berhasil.
    await regenerateSession(req);
    req.session.userId = user.id;
    req.session.csrfToken = crypto.randomBytes(32).toString('hex');

    const rememberMe = req.body && (req.body.remember === '1' || req.body.remember === 'on' || req.body.remember === 'true');
    if (rememberMe) {
      const THIRTY_DAYS_MS = 30 * 24 * 60 * 60 * 1000;
      req.session.cookie.maxAge = THIRTY_DAYS_MS;
      req.session.rememberMe = true;
    }

    const fresh = store.findUserById(user.id);
    req.user = fresh;
    req.flash('success', 'Selamat datang, ' + fresh.name + '!');
    await saveSession(req);

    audit(req, 'login_success', { targetType: 'user', targetId: fresh.id });

    if (fresh.must_change_password) return res.redirect(303, '/cms/account/password');
    return res.redirect(303, next || defaultLandingFor(fresh));
  });

  publicRouter.get('/favicon.ico', (req, res) => res.status(204).end());
  publicRouter.get('/healthz', (req, res) => res.json({ ok: true }));

  function logout(req, res) {
    audit(req, 'logout', { targetType: 'user', targetId: req.user.id });
    req.session.destroy(() => {
      res.clearCookie(config.session.cookieName, { path: '/' });
      res.redirect(303, '/login');
    });
  }

  return { publicRouter, logout, loginLimiter };
}

module.exports = { createAuthRouter, regenerateSession, saveSession };
