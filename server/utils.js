'use strict';

const crypto = require('node:crypto');

function safeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || !a || !b) return false;
  const ha = crypto.createHash('sha256').update(a).digest();
  const hb = crypto.createHash('sha256').update(b).digest();
  return crypto.timingSafeEqual(ha, hb);
}

function safeNextPath(raw) {
  if (typeof raw !== 'string') return '';
  const value = raw.trim();
  if (!value.startsWith('/') || value.startsWith('//') || value.startsWith('/\\')) return '';
  if (/[\r\n\u0000]/.test(value)) return '';
  if (value === '/login' || value.startsWith('/login?') || value === '/logout' || value.startsWith('/logout?')) {
    return '';
  }
  return value;
}

function parseId(raw) {
  if (!/^[1-9]\d{0,12}$/.test(String(raw || ''))) return null;
  const id = Number(raw);
  return Number.isSafeInteger(id) ? id : null;
}

function defaultLandingFor(user) {
  if (user && user.must_change_password) return '/cms/account/password';
  return user && user.role === 'admin' ? '/cms' : '/reader/';
}

function createAuditLogger(store) {
  return function audit(req, action, { targetType = null, targetId = null, details = null, actorEmail = null } = {}) {
    try {
      store.addAudit({
        actorId: req.user ? req.user.id : null,
        actorEmail: actorEmail || (req.user ? req.user.email : null),
        action,
        targetType,
        targetId,
        details,
        ip: req.ip,
        userAgent: req.get('user-agent') || '',
      });
    } catch (err) {
      // Audit tidak boleh menjatuhkan request utama.
      console.error('[audit] gagal mencatat:', err.message);
    }
  };
}

const ACTION_LABELS = {
  login_success: 'Login berhasil',
  login_failed: 'Login gagal',
  login_denied: 'Login ditolak',
  logout: 'Logout',
  'user.created': 'Pengguna ditambahkan',
  'user.updated': 'Pengguna diperbarui',
  'user.password_reset': 'Password direset',
  'user.activated': 'Pengguna diaktifkan',
  'user.deactivated': 'Pengguna dinonaktifkan',
  'user.deleted': 'Pengguna dihapus',
  'page.updated': 'Halaman diperbarui',
  'page.reset': 'Halaman direset',
  'account.profile_updated': 'Profil diperbarui',
  password_changed: 'Password diubah',
  password_change_failed: 'Gagal ubah password',
};

function actionLabel(action) {
  return ACTION_LABELS[action] || action || '-';
}

module.exports = { safeEqual, safeNextPath, parseId, defaultLandingFor, createAuditLogger, actionLabel };
