'use strict';

const crypto = require('node:crypto');
const { promisify } = require('node:util');

const scryptAsync = promisify(crypto.scrypt);

// Parameter scrypt yang kuat namun tetap wajar untuk server kecil (OWASP).
const SCRYPT_PARAMS = Object.freeze({
  N: 32768,
  r: 8,
  p: 1,
  keylen: 64,
  maxmem: 128 * 1024 * 1024,
});

function normalize(password) {
  return String(password).normalize('NFKC');
}

async function hashPassword(password) {
  const salt = crypto.randomBytes(16);
  const derived = await scryptAsync(normalize(password), salt, SCRYPT_PARAMS.keylen, {
    N: SCRYPT_PARAMS.N,
    r: SCRYPT_PARAMS.r,
    p: SCRYPT_PARAMS.p,
    maxmem: SCRYPT_PARAMS.maxmem,
  });
  return [
    'scrypt',
    SCRYPT_PARAMS.N,
    SCRYPT_PARAMS.r,
    SCRYPT_PARAMS.p,
    salt.toString('hex'),
    derived.toString('hex'),
  ].join('$');
}

async function verifyPassword(password, storedHash) {
  try {
    const parts = String(storedHash || '').split('$');
    if (parts.length !== 6 || parts[0] !== 'scrypt') return false;

    const N = Number(parts[1]);
    const r = Number(parts[2]);
    const p = Number(parts[3]);
    if (!Number.isInteger(N) || !Number.isInteger(r) || !Number.isInteger(p)) return false;
    // Batasi parameter agar hash yang rusak tidak memicu penggunaan memori ekstrem.
    if (N < 16384 || N > 1048576 || (N & (N - 1)) !== 0) return false;
    if (r < 1 || r > 32 || p < 1 || p > 16) return false;

    const salt = Buffer.from(parts[4], 'hex');
    const expected = Buffer.from(parts[5], 'hex');
    if (!salt.length || !expected.length) return false;

    const derived = await scryptAsync(normalize(password), salt, expected.length, {
      N,
      r,
      p,
      maxmem: Math.max(SCRYPT_PARAMS.maxmem, 256 * N * r),
    });
    if (derived.length !== expected.length) return false;
    return crypto.timingSafeEqual(derived, expected);
  } catch (err) {
    return false;
  }
}

/**
 * Kebijakan password: 8-128 karakter, minimal 3 dari 4 jenis karakter.
 * Mengembalikan pesan kesalahan (string) atau null bila valid.
 */
function passwordPolicyError(password) {
  if (typeof password !== 'string') return 'Password tidak valid.';
  if (password.length < 8) return 'Password minimal 8 karakter.';
  if (password.length > 128) return 'Password maksimal 128 karakter.';
  if (/[\u0000-\u001f\u007f]/.test(password)) return 'Password mengandung karakter yang tidak diizinkan.';

  const classes = [
    /[a-z]/.test(password),
    /[A-Z]/.test(password),
    /[0-9]/.test(password),
    /[^A-Za-z0-9]/.test(password),
  ].filter(Boolean).length;
  if (classes < 3) {
    return 'Password harus memuat minimal 3 dari: huruf kecil, huruf besar, angka, simbol.';
  }
  return null;
}

module.exports = { hashPassword, verifyPassword, passwordPolicyError, SCRYPT_PARAMS };
