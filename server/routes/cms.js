'use strict';

const express = require('express');
const { hashPassword } = require('../security/passwords');
const {
  parseEmail,
  parseName,
  parseRole,
  parseTitle,
  parseGroup,
  validatePassword,
} = require('../validation');
const { parseId } = require('../utils');
const { createAccountRouter } = require('./account');

const PAGE_SIZE = 50;

function createCmsRouter({ store, catalog, audit, requireAuth, requireAdmin }) {
  const router = express.Router();

  // Akun sendiri dapat diakses semua user yang sudah login.
  router.use('/account', requireAuth, createAccountRouter({ store, audit }));

  // Semua route CMS lainnya khusus admin.
  router.use(requireAdmin);

  function notFound(res) {
    return res.status(404).render('message', {
      title: 'Tidak ditemukan',
      message: 'Data yang Anda cari tidak ditemukan.',
    });
  }

  function flashAndRedirect(req, res, type, message, target) {
    req.flash(type, message);
    return res.redirect(303, target);
  }

  // ---------- Dashboard ----------

  router.get('/', (req, res) => {
    const overrides = store.listPageOverrides();
    const hiddenPages = overrides.filter((o) => o.is_hidden).length;
    res.render('cms/dashboard', {
      title: 'Dashboard',
      pageId: 'dashboard',
      stats: {
        totalUsers: store.countUsers(),
        activeUsers: store.countActiveUsers(),
        activeAdmins: store.countActiveAdmins(),
        activeSessions: store.countActiveSessions(),
        totalPages: catalog.totalPages(),
        hiddenPages,
        editedPages: overrides.length,
        auditCount: store.countAudit(),
      },
      recentAudit: store.listAudit(8, 0),
    });
  });

  // ---------- Users ----------

  router.get('/users', (req, res) => {
    res.render('cms/users', {
      title: 'Pengguna',
      pageId: 'users',
      users: store.listUsers(),
    });
  });

  function renderUserForm(res, { status = 200, mode, target = null, values, errors = [] }) {
    return res.status(status).render('cms/user_form', {
      title: mode === 'create' ? 'Tambah Pengguna' : 'Ubah Pengguna',
      pageId: 'users',
      mode,
      target,
      values,
      errors,
    });
  }

  router.get('/users/new', (req, res) => {
    renderUserForm(res, {
      mode: 'create',
      values: { name: '', email: '', role: 'member', mustChange: true },
    });
  });

  router.post('/users', async (req, res) => {
    const errors = [];
    const values = {
      name: String(req.body.name || '').trim().slice(0, 80),
      email: String(req.body.email || '').trim().toLowerCase().slice(0, 254),
      role: String(req.body.role || 'member'),
      mustChange: req.body.must_change_password === '1',
    };
    const nameResult = parseName(req.body.name);
    const emailResult = parseEmail(req.body.email);
    const roleResult = parseRole(req.body.role || 'member');
    const password = typeof req.body.password === 'string' ? req.body.password : '';
    const confirm = typeof req.body.confirm_password === 'string' ? req.body.confirm_password : '';

    if (!nameResult.ok) errors.push(...nameResult.errors);
    if (!emailResult.ok) errors.push(...emailResult.errors);
    if (!roleResult.ok) errors.push(...roleResult.errors);
    const policyError = validatePassword(password, 'Password awal');
    if (policyError) errors.push(policyError);
    else if (password !== confirm) errors.push('Konfirmasi password tidak cocok.');
    if (emailResult.ok && store.findUserByEmail(emailResult.value)) {
      errors.push('Email sudah terdaftar.');
    }

    if (errors.length) {
      return renderUserForm(res, { status: 400, mode: 'create', values, errors });
    }

    const passwordHash = await hashPassword(password);
    const created = store.createUser({
      name: nameResult.value,
      email: emailResult.value,
      passwordHash,
      role: roleResult.value,
      isActive: true,
      mustChangePassword: values.mustChange,
    });
    audit(req, 'user.created', {
      targetType: 'user',
      targetId: created.id,
      details: { email: created.email, role: created.role },
    });
    return flashAndRedirect(req, res, 'success', 'Pengguna berhasil ditambahkan.', '/cms/users');
  });

  router.get('/users/:id/edit', (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);
    return renderUserForm(res, {
      mode: 'edit',
      target,
      values: { name: target.name, email: target.email, role: target.role },
    });
  });

  router.post('/users/:id/edit', (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);

    const errors = [];
    const values = {
      name: String(req.body.name || '').trim().slice(0, 80),
      email: String(req.body.email || '').trim().toLowerCase().slice(0, 254),
      role: String(req.body.role || target.role),
    };
    const nameResult = parseName(req.body.name);
    const emailResult = parseEmail(req.body.email);
    const roleResult = parseRole(req.body.role || target.role);
    if (!nameResult.ok) errors.push(...nameResult.errors);
    if (!emailResult.ok) errors.push(...emailResult.errors);
    if (!roleResult.ok) errors.push(...roleResult.errors);

    if (emailResult.ok) {
      const existing = store.findUserByEmail(emailResult.value);
      if (existing && existing.id !== target.id) errors.push('Email sudah digunakan oleh akun lain.');
    }
    if (roleResult.ok && target.id === req.user.id && roleResult.value !== target.role) {
      errors.push('Anda tidak dapat mengubah peran akun sendiri.');
    }
    if (
      roleResult.ok &&
      target.role === 'admin' &&
      target.is_active &&
      roleResult.value !== 'admin' &&
      store.countActiveAdmins() <= 1
    ) {
      errors.push('Tidak dapat menurunkan peran administrator aktif terakhir.');
    }

    if (errors.length) {
      return renderUserForm(res, { status: 400, mode: 'edit', target, values, errors });
    }

    store.updateUser(target.id, {
      name: nameResult.value,
      email: emailResult.value,
      role: roleResult.value,
      isActive: !!target.is_active,
    });
    if (target.id === req.user.id) req.user = store.findUserById(target.id);
    audit(req, 'user.updated', {
      targetType: 'user',
      targetId: target.id,
      details: { email: emailResult.value, role: roleResult.value },
    });
    return flashAndRedirect(req, res, 'success', 'Pengguna berhasil diperbarui.', '/cms/users');
  });

  router.get('/users/:id/password', (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);
    if (target.id === req.user.id) {
      return flashAndRedirect(req, res, 'info', 'Gunakan halaman Akun Saya untuk mengganti password sendiri.', '/cms/account/password');
    }
    return res.render('cms/user_password', {
      title: 'Reset Password',
      pageId: 'users',
      target,
      errors: [],
    });
  });

  router.post('/users/:id/password', async (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);
    if (target.id === req.user.id) {
      return flashAndRedirect(req, res, 'info', 'Gunakan halaman Akun Saya untuk mengganti password sendiri.', '/cms/account/password');
    }

    const password = typeof req.body.password === 'string' ? req.body.password : '';
    const confirm = typeof req.body.confirm_password === 'string' ? req.body.confirm_password : '';
    const errors = [];
    const policyError = validatePassword(password, 'Password baru');
    if (policyError) errors.push(policyError);
    else if (password !== confirm) errors.push('Konfirmasi password tidak cocok.');

    if (errors.length) {
      return res.status(400).render('cms/user_password', {
        title: 'Reset Password',
        pageId: 'users',
        target,
        errors,
      });
    }

    const passwordHash = await hashPassword(password);
    store.updatePassword(target.id, passwordHash, req.body.must_change_password === '1');
    store.destroyUserSessions(target.id);
    audit(req, 'user.password_reset', { targetType: 'user', targetId: target.id, details: { email: target.email } });
    return flashAndRedirect(req, res, 'success', 'Password pengguna berhasil direset. Semua sesi pengguna tersebut telah dikeluarkan.', '/cms/users');
  });

  router.post('/users/:id/toggle', (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);
    if (target.id === req.user.id) {
      return flashAndRedirect(req, res, 'error', 'Anda tidak dapat menonaktifkan akun sendiri.', '/cms/users');
    }
    const nextActive = !target.is_active;
    if (!nextActive && target.role === 'admin' && target.is_active && store.countActiveAdmins() <= 1) {
      return flashAndRedirect(req, res, 'error', 'Tidak dapat menonaktifkan administrator aktif terakhir.', '/cms/users');
    }
    store.setUserActive(target.id, nextActive);
    if (!nextActive) store.destroyUserSessions(target.id);
    audit(req, nextActive ? 'user.activated' : 'user.deactivated', {
      targetType: 'user',
      targetId: target.id,
      details: { email: target.email },
    });
    return flashAndRedirect(
      req,
      res,
      'success',
      nextActive ? 'Pengguna berhasil diaktifkan.' : 'Pengguna berhasil dinonaktifkan dan sesinya dicabut.',
      '/cms/users',
    );
  });

  router.post('/users/:id/delete', (req, res) => {
    const id = parseId(req.params.id);
    const target = id ? store.findUserById(id) : null;
    if (!target) return notFound(res);
    if (target.id === req.user.id) {
      return flashAndRedirect(req, res, 'error', 'Anda tidak dapat menghapus akun sendiri.', '/cms/users');
    }
    if (target.role === 'admin' && target.is_active && store.countActiveAdmins() <= 1) {
      return flashAndRedirect(req, res, 'error', 'Tidak dapat menghapus administrator aktif terakhir.', '/cms/users');
    }
    store.destroyUserSessions(target.id);
    store.deleteUser(target.id);
    audit(req, 'user.deleted', {
      targetType: 'user',
      targetId: target.id,
      details: { email: target.email, name: target.name, role: target.role },
    });
    return flashAndRedirect(req, res, 'success', 'Pengguna berhasil dihapus.', '/cms/users');
  });

  // ---------- Pages ----------

  router.get('/pages', (req, res) => {
    const overrides = store.listPageOverrides();
    const all = catalog.listForCms(overrides);
    const q = String(req.query.q || '').trim().slice(0, 100);
    const needle = q.toLowerCase();
    const filtered = needle
      ? all.filter((p) => (
        p.id.toLowerCase().includes(needle) ||
        p.title.toLowerCase().includes(needle) ||
        p.group.toLowerCase().includes(needle)
      ))
      : all;

    const totalFiltered = filtered.length;
    const totalPages = Math.max(1, Math.ceil(totalFiltered / PAGE_SIZE));
    let page = Number.parseInt(req.query.page, 10);
    if (!Number.isFinite(page) || page < 1) page = 1;
    if (page > totalPages) page = totalPages;
    const offset = (page - 1) * PAGE_SIZE;

    res.render('cms/pages', {
      title: 'Halaman',
      pageId: 'pages',
      items: filtered.slice(offset, offset + PAGE_SIZE),
      q,
      page,
      totalPages,
      totalFiltered,
      totalAll: all.length,
      hiddenCount: all.filter((p) => p.hidden).length,
    });
  });

  router.get('/pages/:id/edit', (req, res) => {
    const pageId = String(req.params.id || '');
    const base = /^page-\d{4}$/.test(pageId) ? catalog.getBasePage(pageId) : null;
    if (!base) return notFound(res);
    const override = store.getPageOverride(pageId);
    return res.render('cms/page_edit', {
      title: 'Ubah Halaman',
      pageId: 'pages',
      base,
      override,
      values: {
        title: override && override.title ? override.title : base.title,
        group: override && override.group_name ? override.group_name : base.group,
        hidden: !!(override && override.is_hidden),
      },
      errors: [],
    });
  });

  router.post('/pages/:id/edit', (req, res) => {
    const pageId = String(req.params.id || '');
    const base = /^page-\d{4}$/.test(pageId) ? catalog.getBasePage(pageId) : null;
    if (!base) return notFound(res);

    const errors = [];
    const values = {
      title: String(req.body.title || '').trim().slice(0, 200),
      group: String(req.body.group || '').trim().slice(0, 80),
      hidden: req.body.is_hidden === '1',
    };
    const titleResult = parseTitle(req.body.title);
    const groupResult = parseGroup(req.body.group);
    if (!titleResult.ok) errors.push(...titleResult.errors);
    if (!groupResult.ok) errors.push(...groupResult.errors);

    const override = store.getPageOverride(pageId);
    if (errors.length) {
      return res.status(400).render('cms/page_edit', {
        title: 'Ubah Halaman',
        pageId: 'pages',
        base,
        override,
        values,
        errors,
      });
    }

    store.upsertPageOverride({
      pageId,
      title: titleResult.value,
      groupName: groupResult.value,
      isHidden: values.hidden,
      updatedBy: req.user.id,
    });
    audit(req, 'page.updated', {
      targetType: 'page',
      targetId: pageId,
      details: { title: titleResult.value, group: groupResult.value, hidden: values.hidden },
    });
    return flashAndRedirect(req, res, 'success', 'Halaman berhasil diperbarui.', `/cms/pages/${pageId}/edit`);
  });

  router.post('/pages/:id/reset', (req, res) => {
    const pageId = String(req.params.id || '');
    const base = /^page-\d{4}$/.test(pageId) ? catalog.getBasePage(pageId) : null;
    if (!base) return notFound(res);
    store.deletePageOverride(pageId);
    audit(req, 'page.reset', { targetType: 'page', targetId: pageId });
    return flashAndRedirect(req, res, 'success', 'Perubahan halaman dikembalikan ke default.', `/cms/pages/${pageId}/edit`);
  });

  // ---------- Audit ----------

  router.get('/audit', (req, res) => {
    const total = store.countAudit();
    const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
    let page = Number.parseInt(req.query.page, 10);
    if (!Number.isFinite(page) || page < 1) page = 1;
    if (page > totalPages) page = totalPages;
    const logs = store.listAudit(PAGE_SIZE, (page - 1) * PAGE_SIZE).map((log) => ({
      ...log,
      detailsText: log.details || '',
    }));
    res.render('cms/audit', {
      title: 'Audit Log',
      pageId: 'audit',
      logs,
      page,
      totalPages,
      total,
    });
  });

  return router;
}

module.exports = { createCmsRouter };
