'use strict';

const { z } = require('zod');
const { passwordPolicyError } = require('./security/passwords');

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

const emailSchema = z
  .string({ error: 'Email wajib diisi.' })
  .trim()
  .toLowerCase()
  .min(3, 'Email tidak valid.')
  .max(254, 'Email maksimal 254 karakter.')
  .regex(EMAIL_RE, 'Format email tidak valid.');

const nameSchema = z
  .string({ error: 'Nama wajib diisi.' })
  .trim()
  .min(1, 'Nama wajib diisi.')
  .max(80, 'Nama maksimal 80 karakter.');

const roleSchema = z.enum(['admin', 'member'], { error: 'Peran tidak valid.' });

const titleSchema = z
  .string({ error: 'Judul wajib diisi.' })
  .trim()
  .min(1, 'Judul wajib diisi.')
  .max(200, 'Judul maksimal 200 karakter.');

const groupSchema = z
  .string({ error: 'Grup wajib diisi.' })
  .trim()
  .min(1, 'Grup wajib diisi.')
  .max(80, 'Grup maksimal 80 karakter.');

function zodMessages(error) {
  const messages = [];
  for (const issue of error.issues || []) {
    if (issue && issue.message && !messages.includes(issue.message)) messages.push(issue.message);
  }
  return messages.length ? messages : ['Data yang dikirim tidak valid.'];
}

function parseEmail(value) {
  const r = emailSchema.safeParse(value);
  return r.success ? { ok: true, value: r.data } : { ok: false, errors: zodMessages(r.error) };
}

function parseName(value) {
  const r = nameSchema.safeParse(value);
  return r.success ? { ok: true, value: r.data } : { ok: false, errors: zodMessages(r.error) };
}

function parseRole(value) {
  const r = roleSchema.safeParse(value);
  return r.success ? { ok: true, value: r.data } : { ok: false, errors: zodMessages(r.error) };
}

function parseTitle(value) {
  const r = titleSchema.safeParse(value);
  return r.success ? { ok: true, value: r.data } : { ok: false, errors: zodMessages(r.error) };
}

function parseGroup(value) {
  const r = groupSchema.safeParse(value);
  return r.success ? { ok: true, value: r.data } : { ok: false, errors: zodMessages(r.error) };
}

function validatePassword(password, label = 'Password') {
  if (typeof password !== 'string') return `${label} wajib diisi.`;
  const policy = passwordPolicyError(password);
  if (policy) return policy.replace(/^Password/, label);
  return null;
}

module.exports = {
  parseEmail,
  parseName,
  parseRole,
  parseTitle,
  parseGroup,
  validatePassword,
  zodMessages,
};
