'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { DatabaseSync } = require('node:sqlite');
const { hashPassword } = require('./security/passwords');

const SCHEMA = `
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL COLLATE NOCASE UNIQUE,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
  is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
  must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
  failed_login_attempts INTEGER NOT NULL DEFAULT 0,
  locked_until TEXT,
  last_login_at TEXT,
  last_login_ip TEXT,
  password_changed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  sid TEXT PRIMARY KEY,
  sess TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions (expires_at);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_id INTEGER,
  actor_email TEXT,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  details TEXT,
  ip TEXT,
  user_agent TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs (created_at DESC);

CREATE TABLE IF NOT EXISTS page_overrides (
  page_id TEXT PRIMARY KEY,
  title TEXT,
  group_name TEXT,
  is_hidden INTEGER NOT NULL DEFAULT 0 CHECK (is_hidden IN (0, 1)),
  updated_at TEXT NOT NULL,
  updated_by INTEGER
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
`;

class DataStore {
  constructor(dbPath) {
    fs.mkdirSync(path.dirname(dbPath), { recursive: true });
    this.db = new DatabaseSync(dbPath);
    this.db.exec('PRAGMA journal_mode = WAL;');
    this.db.exec('PRAGMA foreign_keys = ON;');
    this.db.exec('PRAGMA busy_timeout = 5000;');
    this.db.exec(SCHEMA);
  }

  close() {
    this.db.close();
  }

  // ---------- Users ----------

  findUserByEmail(email) {
    return this.db.prepare('SELECT * FROM users WHERE email = ? COLLATE NOCASE').get(String(email || '').trim());
  }

  findUserById(id) {
    return this.db.prepare('SELECT * FROM users WHERE id = ?').get(id);
  }

  listUsers() {
    return this.db.prepare('SELECT * FROM users ORDER BY created_at DESC, id DESC').all();
  }

  countUsers() {
    return this.db.prepare('SELECT COUNT(*) AS c FROM users').get().c;
  }

  countActiveUsers() {
    return this.db.prepare('SELECT COUNT(*) AS c FROM users WHERE is_active = 1').get().c;
  }

  countActiveAdmins() {
    return this.db.prepare("SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND is_active = 1").get().c;
  }

  createUser({ email, name, passwordHash, role = 'member', isActive = true, mustChangePassword = false }) {
    const now = new Date().toISOString();
    const result = this.db.prepare(`
      INSERT INTO users (email, name, password_hash, role, is_active, must_change_password, created_at, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      String(email).trim().toLowerCase(),
      String(name).trim(),
      passwordHash,
      role,
      isActive ? 1 : 0,
      mustChangePassword ? 1 : 0,
      now,
      now,
    );
    return this.findUserById(Number(result.lastInsertRowid));
  }

  updateUser(id, { email, name, role, isActive }) {
    const now = new Date().toISOString();
    this.db.prepare(`
      UPDATE users SET email = ?, name = ?, role = ?, is_active = ?, updated_at = ? WHERE id = ?
    `).run(String(email).trim().toLowerCase(), String(name).trim(), role, isActive ? 1 : 0, now, id);
    return this.findUserById(id);
  }

  updateUserProfile(id, { email, name }) {
    const now = new Date().toISOString();
    this.db.prepare('UPDATE users SET email = ?, name = ?, updated_at = ? WHERE id = ?')
      .run(String(email).trim().toLowerCase(), String(name).trim(), now, id);
    return this.findUserById(id);
  }

  updatePassword(id, passwordHash, mustChangePassword) {
    const now = new Date().toISOString();
    this.db.prepare(`
      UPDATE users
      SET password_hash = ?, must_change_password = ?, password_changed_at = ?, updated_at = ?,
          failed_login_attempts = 0, locked_until = NULL
      WHERE id = ?
    `).run(passwordHash, mustChangePassword ? 1 : 0, now, now, id);
    return this.findUserById(id);
  }

  setUserActive(id, isActive) {
    const now = new Date().toISOString();
    this.db.prepare('UPDATE users SET is_active = ?, updated_at = ? WHERE id = ?')
      .run(isActive ? 1 : 0, now, id);
  }

  deleteUser(id) {
    this.db.prepare('DELETE FROM users WHERE id = ?').run(id);
  }

  recordFailedLogin(id, maxFailures, lockMs) {
    const user = this.findUserById(id);
    if (!user) return { attempts: 0, lockedUntil: null };
    const attempts = Number(user.failed_login_attempts || 0) + 1;
    const now = new Date();
    let lockedUntil = null;
    if (attempts >= maxFailures) {
      lockedUntil = new Date(now.getTime() + lockMs).toISOString();
      this.db.prepare('UPDATE users SET failed_login_attempts = 0, locked_until = ?, updated_at = ? WHERE id = ?')
        .run(lockedUntil, now.toISOString(), id);
      return { attempts, lockedUntil };
    }
    this.db.prepare('UPDATE users SET failed_login_attempts = ?, updated_at = ? WHERE id = ?')
      .run(attempts, now.toISOString(), id);
    return { attempts, lockedUntil: null };
  }

  recordLoginSuccess(id, ip) {
    const now = new Date().toISOString();
    this.db.prepare(`
      UPDATE users
      SET failed_login_attempts = 0, locked_until = NULL, last_login_at = ?, last_login_ip = ?, updated_at = ?
      WHERE id = ?
    `).run(now, ip || null, now, id);
  }

  // ---------- Sessions ----------

  getSession(sid) {
    return this.db.prepare('SELECT sid, sess, expires_at FROM sessions WHERE sid = ?').get(sid);
  }

  saveSession(sid, sessJson, expiresAt) {
    this.db.prepare(`
      INSERT INTO sessions (sid, sess, expires_at) VALUES (?, ?, ?)
      ON CONFLICT(sid) DO UPDATE SET sess = excluded.sess, expires_at = excluded.expires_at
    `).run(sid, sessJson, expiresAt);
  }

  touchSession(sid, expiresAt) {
    this.db.prepare('UPDATE sessions SET expires_at = ? WHERE sid = ?').run(expiresAt, sid);
  }

  deleteSession(sid) {
    this.db.prepare('DELETE FROM sessions WHERE sid = ?').run(sid);
  }

  deleteExpiredSessions(now = Date.now()) {
    this.db.prepare('DELETE FROM sessions WHERE expires_at <= ?').run(now);
  }

  countActiveSessions(now = Date.now()) {
    return this.db.prepare('SELECT COUNT(*) AS c FROM sessions WHERE expires_at > ?').get(now).c;
  }

  destroyUserSessions(userId, { excludeSid = null } = {}) {
    const rows = this.db.prepare('SELECT sid, sess FROM sessions').all();
    const del = this.db.prepare('DELETE FROM sessions WHERE sid = ?');
    for (const row of rows) {
      if (excludeSid && row.sid === excludeSid) continue;
      try {
        const data = JSON.parse(row.sess);
        if (String(data.userId) === String(userId)) del.run(row.sid);
      } catch (err) {
        // Sesi rusak: abaikan.
      }
    }
  }

  // ---------- Page overrides ----------

  listPageOverrides() {
    return this.db.prepare('SELECT * FROM page_overrides').all();
  }

  getPageOverride(pageId) {
    return this.db.prepare('SELECT * FROM page_overrides WHERE page_id = ?').get(pageId);
  }

  upsertPageOverride({ pageId, title, groupName, isHidden, updatedBy }) {
    this.db.prepare(`
      INSERT INTO page_overrides (page_id, title, group_name, is_hidden, updated_at, updated_by)
      VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT(page_id) DO UPDATE SET
        title = excluded.title,
        group_name = excluded.group_name,
        is_hidden = excluded.is_hidden,
        updated_at = excluded.updated_at,
        updated_by = excluded.updated_by
    `).run(pageId, title, groupName, isHidden ? 1 : 0, new Date().toISOString(), updatedBy || null);
  }

  deletePageOverride(pageId) {
    this.db.prepare('DELETE FROM page_overrides WHERE page_id = ?').run(pageId);
  }

  // ---------- Audit ----------

  addAudit({ actorId, actorEmail, action, targetType, targetId, details, ip, userAgent }) {
    this.db.prepare(`
      INSERT INTO audit_logs (actor_id, actor_email, action, target_type, target_id, details, ip, user_agent, created_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    `).run(
      actorId || null,
      actorEmail || null,
      action,
      targetType || null,
      targetId !== undefined && targetId !== null ? String(targetId) : null,
      details ? JSON.stringify(details) : null,
      ip || null,
      userAgent ? String(userAgent).slice(0, 255) : null,
      new Date().toISOString(),
    );
  }

  listAudit(limit = 50, offset = 0) {
    return this.db.prepare('SELECT * FROM audit_logs ORDER BY id DESC LIMIT ? OFFSET ?').all(limit, offset);
  }

  countAudit() {
    return this.db.prepare('SELECT COUNT(*) AS c FROM audit_logs').get().c;
  }
}

async function initDatabase(config) {
  const store = new DataStore(config.dbPath);

  // Seed akun admin awal hanya bila belum ada user sama sekali (idempoten).
  if (store.countUsers() === 0) {
    const passwordHash = await hashPassword(config.seed.adminPassword);
    store.createUser({
      email: config.seed.adminEmail,
      name: config.seed.adminName,
      passwordHash,
      role: 'admin',
      isActive: true,
      mustChangePassword: false,
    });
  }

  return store;
}

module.exports = { DataStore, initDatabase };
