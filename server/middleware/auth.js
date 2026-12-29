'use strict';

function createAuthMiddleware(store, config) {
  function loadUser(req, res, next) {
    const userId = req.session && req.session.userId;
    if (!userId) return next();

    const user = store.findUserById(userId);
    if (!user || !user.is_active) {
      // Sesi milik user yang dinonaktifkan/dihapus langsung dibatalkan.
      return req.session.destroy(() => {
        res.clearCookie(config.session.cookieName, { path: '/' });
        next();
      });
    }
    req.user = user;
    return next();
  }

  function requireAuth(req, res, next) {
    if (req.user) return next();
    if (req.method === 'GET' || req.method === 'HEAD') {
      const target = req.originalUrl && req.originalUrl.startsWith('/') && !req.originalUrl.startsWith('//')
        ? req.originalUrl
        : '/reader/';
      return res.redirect(302, '/login?next=' + encodeURIComponent(target));
    }
    return res.status(401).type('text/plain').send('Autentikasi diperlukan.');
  }

  function requirePasswordChanged(req, res, next) {
    if (!req.user || !req.user.must_change_password) return next();
    const allowed = req.path === '/cms/account/password' || req.path === '/logout' || req.path === '/';
    if (allowed) return next();
    if (req.method === 'GET' || req.method === 'HEAD') {
      return res.redirect(302, '/cms/account/password');
    }
    return res.status(403).render('message', {
      title: 'Ubah password terlebih dahulu',
      message: 'Anda harus mengganti password sementara sebelum melanjutkan.',
    });
  }

  function requireAdmin(req, res, next) {
    if (req.user && req.user.role === 'admin') return next();
    return res.status(403).render('message', {
      title: 'Akses ditolak',
      message: 'Halaman ini hanya dapat diakses oleh administrator.',
    });
  }

  return { loadUser, requireAuth, requirePasswordChanged, requireAdmin };
}

module.exports = { createAuthMiddleware };
