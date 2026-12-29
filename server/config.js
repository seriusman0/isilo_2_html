'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const ROOT_DIR = path.resolve(__dirname, '..');

function parseTrustProxy(raw) {
  if (raw === undefined || raw === null || raw === '' || raw === 'false' || raw === '0') {
    return false;
  }
  // Jangan pernah memakai boolean true: terlalu permisif untuk rate-limit.
  if (raw === 'true' || raw === '1') return 1;
  if (/^\d+$/.test(String(raw))) return Number(raw);
  return raw;
}

function resolveSessionSecret(dataDir, override) {
  if (override !== undefined) {
    if (typeof override !== 'string' || override.length < 32) {
      throw new Error('sessionSecret minimal 32 karakter.');
    }
    return override;
  }

  const envSecret = process.env.SESSION_SECRET;
  if (envSecret !== undefined) {
    if (envSecret.length < 32) {
      throw new Error('SESSION_SECRET minimal 32 karakter.');
    }
    return envSecret;
  }

  // Fallback: buat sekali dan simpan di data dir (tidak pernah masuk git).
  fs.mkdirSync(dataDir, { recursive: true });
  const secretFile = path.join(dataDir, '.session-secret');
  try {
    const existing = fs.readFileSync(secretFile, 'utf8').trim();
    if (existing.length >= 32) return existing;
  } catch (err) {
    if (err.code !== 'ENOENT') throw err;
  }
  const generated = crypto.randomBytes(48).toString('base64');
  fs.writeFileSync(secretFile, generated, { mode: 0o600 });
  return generated;
}

function createConfig(overrides = {}) {
  const env = process.env;
  const nodeEnv = overrides.nodeEnv || env.NODE_ENV || 'development';
  const isProduction = nodeEnv === 'production';

  const dataDir = path.resolve(overrides.dataDir || env.DATA_DIR || path.join(ROOT_DIR, 'data'));
  const outputDir = path.resolve(overrides.outputDir || env.OUTPUT_DIR || path.join(ROOT_DIR, 'output'));

  let secureCookie;
  if (overrides.secureCookie !== undefined) {
    secureCookie = Boolean(overrides.secureCookie);
  } else if (env.COOKIE_SECURE !== undefined) {
    secureCookie = env.COOKIE_SECURE === 'true' || env.COOKIE_SECURE === '1';
  } else {
    secureCookie = isProduction;
  }

  const loginOverrides = overrides.login || {};
  const sessionOverrides = overrides.session || {};
  const seedOverrides = overrides.seed || {};

  return {
    nodeEnv,
    isProduction,
    rootDir: ROOT_DIR,
    dataDir,
    outputDir,
    dbPath: path.join(dataDir, 'app.db'),
    viewsDir: overrides.viewsDir || path.join(ROOT_DIR, 'views'),
    publicDir: overrides.publicDir || path.join(ROOT_DIR, 'public'),
    host: overrides.host !== undefined ? overrides.host : (env.HOST || '0.0.0.0'),
    port: overrides.port !== undefined ? Number(overrides.port) : Number(env.PORT || 3000),
    trustProxy: overrides.trustProxy !== undefined
      ? parseTrustProxy(overrides.trustProxy)
      : parseTrustProxy(env.TRUST_PROXY),
    session: {
      secret: resolveSessionSecret(dataDir, overrides.sessionSecret),
      cookieName: sessionOverrides.cookieName || 'isilo.sid',
      maxAgeMs: sessionOverrides.maxAgeMs || 8 * 60 * 60 * 1000,
      secureCookie,
    },
    login: {
      ipWindowMs: loginOverrides.ipWindowMs || 15 * 60 * 1000,
      ipMax: loginOverrides.ipMax || 30,
      accountMaxFailures: loginOverrides.accountMaxFailures || 5,
      lockMs: loginOverrides.lockMs || 15 * 60 * 1000,
    },
    seed: {
      adminEmail: seedOverrides.adminEmail || env.ADMIN_EMAIL || 'seriusman0@gmail.com',
      adminPassword: seedOverrides.adminPassword || env.ADMIN_PASSWORD || 'S3r?usman',
      adminName: seedOverrides.adminName || env.ADMIN_NAME || 'Administrator',
    },
  };
}

module.exports = { createConfig, parseTrustProxy, ROOT_DIR };
