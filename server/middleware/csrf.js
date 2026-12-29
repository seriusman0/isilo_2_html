'use strict';

const crypto = require('node:crypto');
const { safeEqual } = require('../utils');

const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS']);

function ensureCsrfToken(req) {
  if (!req.session) return '';
  if (!req.session.csrfToken) {
    req.session.csrfToken = crypto.randomBytes(32).toString('hex');
  }
  return req.session.csrfToken;
}

function csrfProtection(req, res, next) {
  if (SAFE_METHODS.has(req.method)) return next();

  const bodyToken = req.body && typeof req.body._csrf === 'string' ? req.body._csrf : '';
  const headerToken = req.get('x-csrf-token') || '';
  const provided = bodyToken || headerToken;
  const expected = req.session && req.session.csrfToken;

  if (!provided || !expected || !safeEqual(provided, expected)) {
    return res.status(403).render('message', {
      title: 'Permintaan ditolak',
      message: 'Token keamanan tidak valid atau sudah kedaluwarsa. Muat ulang halaman lalu coba lagi.',
    });
  }
  return next();
}

module.exports = { ensureCsrfToken, csrfProtection };
