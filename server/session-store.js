'use strict';

const session = require('express-session');

class SqliteSessionStore extends session.Store {
  constructor(store, { defaultTtlMs = 8 * 60 * 60 * 1000 } = {}) {
    super();
    this.store = store;
    this.defaultTtlMs = defaultTtlMs;
  }

  expiresAt(sess) {
    const expires = sess && sess.cookie && sess.cookie.expires;
    if (expires) {
      const ms = new Date(expires).getTime();
      if (Number.isFinite(ms)) return ms;
    }
    return Date.now() + this.defaultTtlMs;
  }

  get(sid, callback) {
    try {
      const row = this.store.getSession(sid);
      if (!row) return callback(null, null);
      if (row.expires_at <= Date.now()) {
        this.store.deleteSession(sid);
        return callback(null, null);
      }
      return callback(null, JSON.parse(row.sess));
    } catch (err) {
      return callback(err);
    }
  }

  set(sid, sess, callback) {
    try {
      this.store.saveSession(sid, JSON.stringify(sess), this.expiresAt(sess));
      return callback ? callback(null) : undefined;
    } catch (err) {
      return callback ? callback(err) : undefined;
    }
  }

  destroy(sid, callback) {
    try {
      this.store.deleteSession(sid);
      return callback ? callback(null) : undefined;
    } catch (err) {
      return callback ? callback(err) : undefined;
    }
  }

  touch(sid, sess, callback) {
    try {
      this.store.touchSession(sid, this.expiresAt(sess));
      return callback ? callback(null) : undefined;
    } catch (err) {
      return callback ? callback(err) : undefined;
    }
  }

  length(callback) {
    try {
      return callback(null, this.store.countActiveSessions());
    } catch (err) {
      return callback(err);
    }
  }

  clear(callback) {
    try {
      this.store.db.exec('DELETE FROM sessions');
      return callback ? callback(null) : undefined;
    } catch (err) {
      return callback ? callback(err) : undefined;
    }
  }
}

module.exports = { SqliteSessionStore };
