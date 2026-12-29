'use strict';

const crypto = require('node:crypto');
const express = require('express');
const { hashPassword, verifyPassword } = require('../security/passwords');
const { parseEmail, parseName, validatePassword } = require('../validation');
const { regenerateSession, saveSession } = require('./auth');

function createAccountRouter({ store, audit }) {
  const router = express.Router();

  router.get('/', (req, res) => {
    res.render('cms/account', {
      title: 'Akun Saya',
      pageId: 'account',
      errors: [],
      values: { name: req.user.name, email: req.user.email },
    });
  });

  router.post('/', (req, res) => {
    const errors = [];
    const nameResult = parseName(req.body.name);
    const emailResult = parseEmail(req.body.email);
    if (!nameResult.ok) errors.push(...nameResult.errors);
    if (!emailResult.ok) errors.push(...emailResult.errors);

    if (errors.length === 0) {
      const existing = store.findUserByEmail(emailResult.value);
      if (existing && existing.id !== req.user.id) {
        errors.push('Email sudah digunakan oleh akun lain.');
      }
    }

    const values = {
      name: String(req.body.name || '').trim().slice(0, 80),
      email: String(req.body.email || '').trim().toLowerCase().slice(0, 254),
    };

    if (errors.length) {
      return res.status(400).render('cms/account', {
        title: 'Akun Saya',
        pageId: 'account',
        errors,
        values,
      });
    }

    const updated = store.updateUserProfile(req.user.id, {
      name: nameResult.value,
      email: emailResult.value,
    });
    req.user = updated;
    audit(req, 'account.profile_updated', { targetType: 'user', targetId: updated.id });
    req.flash('success', 'Profil berhasil diperbarui.');
    return res.redirect(303, '/cms/account');
  });

  router.get('/password', (req, res) => {
    res.render('cms/account_password', {
      title: 'Ubah Password',
      pageId: 'account',
      errors: [],
      mustChange: !!req.user.must_change_password,
    });
  });

  router.post('/password', async (req, res) => {
    const currentPassword = typeof req.body.current_password === 'string' ? req.body.current_password : '';
    const newPassword = typeof req.body.new_password === 'string' ? req.body.new_password : '';
    const confirmPassword = typeof req.body.confirm_password === 'string' ? req.body.confirm_password : '';
    const errors = [];

    if (!currentPassword) errors.push('Password saat ini wajib diisi.');
    if (newPassword.length > 128) errors.push('Password baru maksimal 128 karakter.');
    const policyError = validatePassword(newPassword, 'Password baru');
    if (policyError) errors.push(policyError);
    else if (newPassword !== confirmPassword) errors.push('Konfirmasi password baru tidak cocok.');
    else if (newPassword === currentPassword) errors.push('Password baru harus berbeda dari password saat ini.');

    if (errors.length) {
      audit(req, 'password_change_failed', { targetType: 'user', targetId: req.user.id });
      return res.status(400).render('cms/account_password', {
        title: 'Ubah Password',
        pageId: 'account',
        errors,
        mustChange: !!req.user.must_change_password,
      });
    }

    const currentOk = await verifyPassword(currentPassword, req.user.password_hash);
    if (!currentOk) {
      audit(req, 'password_change_failed', { targetType: 'user', targetId: req.user.id });
      return res.status(400).render('cms/account_password', {
        title: 'Ubah Password',
        pageId: 'account',
        errors: ['Password saat ini salah.'],
        mustChange: !!req.user.must_change_password,
      });
    }

    const passwordHash = await hashPassword(newPassword);
    const userId = req.user.id;
    store.updatePassword(userId, passwordHash, false);

    // Cabut semua sesi lama, lalu buat sesi baru (cegah session fixation).
    store.destroyUserSessions(userId);
    audit(req, 'password_changed', { targetType: 'user', targetId: userId });

    await regenerateSession(req);
    req.session.userId = userId;
    req.session.csrfToken = crypto.randomBytes(32).toString('hex');
    req.flash('success', 'Password berhasil diubah.');
    await saveSession(req);

    const fresh = store.findUserById(userId);
    return res.redirect(303, fresh.role === 'admin' ? '/cms' : '/reader/');
  });

  return router;
}

module.exports = { createAccountRouter };
