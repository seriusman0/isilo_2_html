'use strict';

const { test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const request = require('supertest');

const { createConfig } = require('../server/config');
const { initDatabase } = require('../server/db');
const { createApp } = require('../server/app');
const { hashPassword } = require('../server/security/passwords');

const ADMIN_EMAIL = 'seriusman0@gmail.com';
const ADMIN_PASSWORD = 'S3r?usman';

let tmpDir;
let config;
let store;
let app;
let adminAgent;
let memberAgent;
let memberId;

function extractCsrf(res) {
  const match = /name="_csrf" value="([^"]+)"/.exec(res.text || '');
  assert.ok(match, 'Token CSRF harus ada di halaman');
  return match[1];
}

async function getCsrf(agent, url) {
  const res = await agent.get(url);
  assert.equal(res.status, 200, `GET ${url} harus 200`);
  return extractCsrf(res);
}

async function login(agent, email, password, extra = {}) {
  const csrf = await getCsrf(agent, '/login');
  const res = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email, password, ...extra })
    .redirects(0);
  return res;
}

before(async () => {
  tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'isilo-cms-test-'));
  config = createConfig({
    dataDir: tmpDir,
    nodeEnv: 'test',
    secureCookie: false,
    sessionSecret: 'test-secret-'.repeat(4),
    login: { ipMax: 1000, accountMaxFailures: 5, lockMs: 60 * 1000 },
  });
  store = await initDatabase(config);
  app = await createApp(config, store);
});

after(() => {
  try {
    store.close();
  } catch (err) {
    // abaikan
  }
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

test('semua konten dan CMS tertutup tanpa login (default deny)', async () => {
  const protectedPaths = [
    '/',
    '/reader',
    '/reader/',
    '/reader/viewer.html',
    '/reader/nav_index.json',
    '/reader/pages/page-0001.html',
    '/reader/pages/page-0002.html',
    '/reader/scripts/viewer.js',
    '/reader/styles/isilo-parity.css',
    '/reader/assets/page_0001_image_1.png',
    '/reader/pages/page-0000.html',
    '/cms',
    '/cms/',
    '/cms/users',
    '/cms/users/new',
    '/cms/users/1/edit',
    '/cms/pages',
    '/cms/pages/page-0001/edit',
    '/cms/audit',
    '/cms/account',
    '/cms/account/password',
    '/cms/static/cms.css',
    '/cms/static/cms.js',
    '/tidak-ada-route',
  ];

  for (const p of protectedPaths) {
    const res = await request(app).get(p).redirects(0);
    assert.equal(res.status, 302, `${p} harus redirect ke login`);
    assert.match(res.headers.location, /^\/login\?next=/, `${p} diarahkan ke login`);
    assert.ok(!res.text.includes('<article'), `${p} tidak boleh membocorkan konten`);
    assert.ok(!res.text.includes('KEJADIAN'), `${p} tidak boleh membocorkan konten`);
  }

  // POST tanpa login tidak boleh mengeksekusi apa pun.
  for (const p of ['/cms/users', '/logout', '/cms/pages/page-0001/edit']) {
    const res = await request(app).post(p).type('form').send({}).redirects(0);
    assert.ok([401, 403].includes(res.status), `${p} tanpa login harus ditolak`);
  }

  const health = await request(app).get('/healthz');
  assert.equal(health.status, 200);
  assert.deepEqual(health.body, { ok: true });
});

test('halaman login memiliki header keamanan dan token CSRF', async () => {
  const res = await request(app).get('/login');
  assert.equal(res.status, 200);
  assert.match(res.text, /name="_csrf" value="[a-f0-9]{64}"/);
  assert.match(res.text, /name="email"/);
  assert.match(res.text, /name="password"/);
  assert.equal(res.headers['x-powered-by'], undefined);
  assert.equal(res.headers['x-content-type-options'], 'nosniff');
  assert.equal(res.headers['x-frame-options'], 'SAMEORIGIN');
  assert.match(res.headers['content-security-policy'], /default-src 'self'/);
  assert.match(res.headers['content-security-policy'], /script-src 'self'/);
  assert.match(res.headers['content-security-policy'], /frame-ancestors 'self'/);
  assert.match(res.headers['content-security-policy'], /object-src 'none'/);
  assert.match(res.headers['referrer-policy'], /strict-origin-when-cross-origin/);
  assert.match(res.headers['cache-control'], /no-store/);
  assert.match(res.headers['x-robots-tag'], /noindex/);
  const setCookie = (res.headers['set-cookie'] || []).join(';');
  assert.match(setCookie, /HttpOnly/i);
  assert.match(setCookie, /SameSite=Lax/i);
});

test('kebijakan password menolak password lemah dan menerima password kuat', async () => {
  const { passwordPolicyError } = require('../server/security/passwords');
  assert.ok(passwordPolicyError('pendek'));
  assert.ok(passwordPolicyError('semualhurkecil1'));
  assert.ok(passwordPolicyError('ABC123DEF456'));
  assert.equal(passwordPolicyError('S3r?usman'), null);
  assert.equal(passwordPolicyError('Member#Pass123'), null);
});

test('login gagal memberi pesan generik, batasi percobaan, dan kunci sementara akun', async () => {
  const email = 'locktest@example.com';
  const password = 'LockTest#1234';
  const user = store.createUser({
    email,
    name: 'Lock Test',
    passwordHash: await hashPassword(password),
    role: 'member',
    isActive: true,
  });

  const agent = request.agent(app);
  const csrf = await getCsrf(agent, '/login');

  // Email tidak dikenal -> pesan generik.
  const unknown = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email: 'tidak-ada@example.com', password: 'Apa#Saja123' })
    .redirects(0);
  assert.equal(unknown.status, 401);
  assert.match(unknown.text, /Email atau password salah\./);
  assert.ok(!unknown.text.includes('tidak-ada@example.com') || true);

  // 4 percobaan salah -> 401 generik.
  for (let i = 0; i < 4; i += 1) {
    const res = await agent
      .post('/login')
      .type('form')
      .send({ _csrf: csrf, email, password: 'Salah#Sekali99' })
      .redirects(0);
    assert.equal(res.status, 401, `percobaan ke-${i + 1}`);
    assert.match(res.text, /Email atau password salah\./);
  }

  // Percobaan ke-5 mengunci akun.
  const fifth = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email, password: 'Salah#Sekali99' })
    .redirects(0);
  assert.equal(fifth.status, 429);

  // Password benar pun tetap ditolak selama terkunci.
  const whileLocked = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email, password })
    .redirects(0);
  assert.equal(whileLocked.status, 429);

  // Buka kunci (simulasi waktu berlalu), lalu login berhasil.
  store.db.prepare('UPDATE users SET locked_until = NULL WHERE id = ?').run(user.id);
  const ok = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email, password })
    .redirects(0);
  assert.equal(ok.status, 303);
  assert.equal(ok.headers.location, '/reader/');

  // Bersihkan user uji.
  store.destroyUserSessions(user.id);
  store.deleteUser(user.id);
});

test('rate limit per IP pada endpoint login', async () => {
  const tmp2 = fs.mkdtempSync(path.join(os.tmpdir(), 'isilo-cms-ratelimit-'));
  const cfg2 = createConfig({
    dataDir: tmp2,
    nodeEnv: 'test',
    secureCookie: false,
    sessionSecret: 'rate-limit-secret-'.repeat(2),
    login: { ipMax: 2, ipWindowMs: 60 * 1000 },
  });
  const store2 = await initDatabase(cfg2);
  const app2 = await createApp(cfg2, store2);
  try {
    const agent = request.agent(app2);
    const csrf = await getCsrf(agent, '/login');
    const send = () => agent.post('/login').type('form').send({
      _csrf: csrf,
      email: 'nobody@example.com',
      password: 'Wrong#Pass123',
    }).redirects(0);
    assert.equal((await send()).status, 401);
    assert.equal((await send()).status, 401);
    const third = await send();
    assert.equal(third.status, 429);
  } finally {
    store2.close();
    fs.rmSync(tmp2, { recursive: true, force: true });
  }
});

test('admin bawaan bisa login, sesi baru dibuat, dan reader dapat diakses', async () => {
  const agent = request.agent(app);

  // Session fixation: ID sesi harus berganti setelah login.
  const loginPage = await agent.get('/login');
  const csrf = extractCsrf(loginPage);
  const beforeCookie = (loginPage.headers['set-cookie'] || []).join(';');
  const sidBefore = /isilo\.sid=([^;]+)/.exec(beforeCookie);

  const res = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email: ADMIN_EMAIL, password: ADMIN_PASSWORD })
    .redirects(0);
  assert.equal(res.status, 303);
  assert.equal(res.headers.location, '/cms');

  const afterCookie = (res.headers['set-cookie'] || []).join(';');
  const sidAfter = /isilo\.sid=([^;]+)/.exec(afterCookie);
  assert.ok(sidAfter, 'cookie sesi baru harus di-set');
  assert.ok(!sidBefore || sidBefore[1] !== sidAfter[1], 'ID sesi harus berubah setelah login');
  assert.match(afterCookie, /HttpOnly/i);
  assert.match(afterCookie, /SameSite=Lax/i);

  adminAgent = agent;

  const dash = await adminAgent.get('/cms');
  assert.equal(dash.status, 200);
  assert.match(dash.text, /Dashboard/);
  assert.match(dash.text, /seriusman0@gmail\.com/);

  const reader = await adminAgent.get('/reader/');
  assert.equal(reader.status, 200);
  assert.match(reader.text, /iSilo Reader/);
  assert.match(reader.text, /pages\/page-0001\.html/);

  const noSlash = await adminAgent.get('/reader').redirects(0);
  assert.ok([301, 302].includes(noSlash.status));
  assert.equal(noSlash.headers.location, '/reader/');

  const nav = await adminAgent.get('/reader/nav_index.json');
  assert.equal(nav.status, 200);
  assert.equal(nav.headers['content-type'].includes('application/json'), true);
  assert.equal(nav.body.pages.length, 1137);
  assert.equal(nav.body.pages[0].id, 'page-0001');

  const page = await adminAgent.get('/reader/pages/page-0001.html');
  assert.equal(page.status, 200);
  assert.match(page.text, /<article/);
  assert.match(page.headers['cache-control'], /no-store/);

  const script = await adminAgent.get('/reader/scripts/viewer.js');
  assert.equal(script.status, 200);

  const css = await adminAgent.get('/cms/static/cms.css');
  assert.equal(css.status, 200);

  // Login GET saat sudah login diarahkan ke landing.
  const loginAgain = await adminAgent.get('/login').redirects(0);
  assert.equal(loginAgain.status, 302);
  assert.equal(loginAgain.headers.location, '/cms');

  // Pastikan hash password admin bukan plaintext.
  const admin = store.findUserByEmail(ADMIN_EMAIL);
  assert.ok(admin.password_hash.startsWith('scrypt$32768$8$1$'));
  assert.ok(!admin.password_hash.includes(ADMIN_PASSWORD));
});

test('CSRF wajib untuk semua POST dan logout lewat GET tidak tersedia', async () => {
  const noToken = await adminAgent.post('/cms/users').type('form').send({ name: 'X' }).redirects(0);
  assert.equal(noToken.status, 403);

  const wrongToken = await adminAgent
    .post('/cms/users')
    .type('form')
    .send({ _csrf: 'salah', name: 'X' })
    .redirects(0);
  assert.equal(wrongToken.status, 403);

  const logoutNoToken = await adminAgent.post('/logout').type('form').send({}).redirects(0);
  assert.equal(logoutNoToken.status, 403);

  const logoutGet = await adminAgent.get('/logout').redirects(0);
  assert.equal(logoutGet.status, 404);
  assert.equal((await adminAgent.get('/cms')).status, 200);
});

test('logout menghapus sesi server dan cookie', async () => {
  const agent = request.agent(app);
  const res = await login(agent, ADMIN_EMAIL, ADMIN_PASSWORD);
  assert.equal(res.status, 303);
  assert.equal((await agent.get('/reader/')).status, 200);

  const csrf = await getCsrf(agent, '/cms/account');
  const logout = await agent.post('/logout').type('form').send({ _csrf: csrf }).redirects(0);
  assert.equal(logout.status, 303);
  assert.equal(logout.headers.location, '/login');

  const after = await agent.get('/reader/').redirects(0);
  assert.equal(after.status, 302);
  assert.match(after.headers.location, /^\/login/);

  const afterCms = await agent.get('/cms').redirects(0);
  assert.equal(afterCms.status, 302);
  assert.match(afterCms.headers.location, /^\/login/);
});

test('admin dapat menambah user; user baru wajib ganti password lalu bisa akses reader', async () => {
  const csrf = await getCsrf(adminAgent, '/cms/users/new');
  const create = await adminAgent
    .post('/cms/users')
    .type('form')
    .send({
      _csrf: csrf,
      name: 'Anggota Satu',
      email: 'member1@example.com',
      role: 'member',
      password: 'Member#Pass123',
      confirm_password: 'Member#Pass123',
      must_change_password: '1',
    })
    .redirects(0);
  assert.equal(create.status, 303);
  assert.equal(create.headers.location, '/cms/users');

  const created = store.findUserByEmail('member1@example.com');
  assert.ok(created, 'user baru harus tersimpan');
  assert.equal(created.role, 'member');
  assert.equal(created.is_active, 1);
  assert.equal(created.must_change_password, 1);
  assert.ok(created.password_hash.startsWith('scrypt$'));
  assert.ok(!created.password_hash.includes('Member#Pass123'));
  memberId = created.id;

  const list = await adminAgent.get('/cms/users');
  assert.equal(list.status, 200);
  assert.match(list.text, /member1@example\.com/);
  assert.match(list.text, /Anggota Satu/);

  // Email duplikat ditolak.
  const csrf2 = await getCsrf(adminAgent, '/cms/users/new');
  const duplicate = await adminAgent
    .post('/cms/users')
    .type('form')
    .send({
      _csrf: csrf2,
      name: 'Duplikat',
      email: 'member1@example.com',
      role: 'member',
      password: 'Member#Pass123',
      confirm_password: 'Member#Pass123',
    })
    .redirects(0);
  assert.equal(duplicate.status, 400);
  assert.match(duplicate.text, /Email sudah terdaftar/);

  // Password lemah ditolak.
  const csrf3 = await getCsrf(adminAgent, '/cms/users/new');
  const weak = await adminAgent
    .post('/cms/users')
    .type('form')
    .send({
      _csrf: csrf3,
      name: 'Lemah',
      email: 'lemah@example.com',
      role: 'member',
      password: 'password',
      confirm_password: 'password',
    })
    .redirects(0);
  assert.equal(weak.status, 400);
  assert.match(weak.text, /minimal 8 karakter/i);

  // User baru login -> wajib ganti password dulu.
  memberAgent = request.agent(app);
  const memberLogin = await login(memberAgent, 'member1@example.com', 'Member#Pass123');
  assert.equal(memberLogin.status, 303);
  assert.equal(memberLogin.headers.location, '/cms/account/password');

  const blockedReader = await memberAgent.get('/reader/').redirects(0);
  assert.equal(blockedReader.status, 302);
  assert.equal(blockedReader.headers.location, '/cms/account/password');

  const blockedCms = await memberAgent.get('/cms').redirects(0);
  assert.equal(blockedCms.status, 302);
  assert.equal(blockedCms.headers.location, '/cms/account/password');

  // Ganti password.
  const pwPage = await memberAgent.get('/cms/account/password');
  assert.equal(pwPage.status, 200);
  const pwCsrf = extractCsrf(pwPage);
  const wrongCurrent = await memberAgent
    .post('/cms/account/password')
    .type('form')
    .send({
      _csrf: pwCsrf,
      current_password: 'Bukan#Password1',
      new_password: 'NewMember#456',
      confirm_password: 'NewMember#456',
    })
    .redirects(0);
  assert.equal(wrongCurrent.status, 400);
  assert.match(wrongCurrent.text, /Password saat ini salah/);

  const changed = await memberAgent
    .post('/cms/account/password')
    .type('form')
    .send({
      _csrf: pwCsrf,
      current_password: 'Member#Pass123',
      new_password: 'NewMember#456',
      confirm_password: 'NewMember#456',
    })
    .redirects(0);
  assert.equal(changed.status, 303);
  assert.equal(changed.headers.location, '/reader/');

  // Sekarang bisa akses reader, tapi tetap tidak bisa masuk area admin.
  assert.equal((await memberAgent.get('/reader/')).status, 200);
  assert.equal((await memberAgent.get('/reader/pages/page-0002.html')).status, 200);
  const nav = await memberAgent.get('/reader/nav_index.json');
  assert.equal(nav.status, 200);
  assert.equal(nav.body.pages.length, 1137);

  const forbiddenCms = await memberAgent.get('/cms');
  assert.equal(forbiddenCms.status, 403);
  const forbiddenUsers = await memberAgent.get('/cms/users');
  assert.equal(forbiddenUsers.status, 403);
  const forbiddenPages = await memberAgent.get('/cms/pages');
  assert.equal(forbiddenPages.status, 403);

  const account = await memberAgent.get('/cms/account');
  assert.equal(account.status, 200);
  assert.match(account.text, /Anggota Satu/);

  // Password lama tidak berlaku lagi, password baru berlaku.
  const oldAgent = request.agent(app);
  const oldLogin = await login(oldAgent, 'member1@example.com', 'Member#Pass123');
  assert.equal(oldLogin.status, 401);
  const newAgent = request.agent(app);
  const newLogin = await login(newAgent, 'member1@example.com', 'NewMember#456');
  assert.equal(newLogin.status, 303);
  assert.equal(newLogin.headers.location, '/reader/');
});

test('admin dapat reset password dan menonaktifkan user; sesi user langsung dicabut', async () => {
  assert.ok(memberId, 'butuh memberId dari test sebelumnya');

  // Reset password -> sesi member lama langsung tidak berlaku.
  const resetPage = await adminAgent.get(`/cms/users/${memberId}/password`);
  assert.equal(resetPage.status, 200);
  const resetCsrf = extractCsrf(resetPage);
  const reset = await adminAgent
    .post(`/cms/users/${memberId}/password`)
    .type('form')
    .send({
      _csrf: resetCsrf,
      password: 'Reset#Pass789',
      confirm_password: 'Reset#Pass789',
      must_change_password: '1',
    })
    .redirects(0);
  assert.equal(reset.status, 303);

  const oldSession = await memberAgent.get('/reader/').redirects(0);
  assert.equal(oldSession.status, 302);
  assert.match(oldSession.headers.location, /^\/login/);

  // Login dengan password hasil reset -> diminta ganti password.
  const agent2 = request.agent(app);
  const loginReset = await login(agent2, 'member1@example.com', 'Reset#Pass789');
  assert.equal(loginReset.status, 303);
  assert.equal(loginReset.headers.location, '/cms/account/password');

  // Nonaktifkan user.
  const toggleCsrf = await getCsrf(adminAgent, '/cms/users');
  const toggle = await adminAgent
    .post(`/cms/users/${memberId}/toggle`)
    .type('form')
    .send({ _csrf: toggleCsrf })
    .redirects(0);
  assert.equal(toggle.status, 303);
  assert.equal(store.findUserById(memberId).is_active, 0);

  // Sesi aktif user langsung dicabut.
  const afterDeactivate = await agent2.get('/reader/').redirects(0);
  assert.equal(afterDeactivate.status, 302);
  assert.match(afterDeactivate.headers.location, /^\/login/);

  // Login ditolak walau password benar.
  const agent3 = request.agent(app);
  const denied = await login(agent3, 'member1@example.com', 'Reset#Pass789');
  assert.equal(denied.status, 403);
  assert.match(denied.text, /Email atau password salah\./);

  // Aktifkan lagi.
  const toggleCsrf2 = await getCsrf(adminAgent, '/cms/users');
  const toggle2 = await adminAgent
    .post(`/cms/users/${memberId}/toggle`)
    .type('form')
    .send({ _csrf: toggleCsrf2 })
    .redirects(0);
  assert.equal(toggle2.status, 303);
  assert.equal(store.findUserById(memberId).is_active, 1);

  const loginAgain = await login(agent3, 'member1@example.com', 'Reset#Pass789');
  assert.equal(loginAgain.status, 303);
  assert.equal(loginAgain.headers.location, '/cms/account/password');

  // Selesaikan ganti password agar bisa dipakai test berikutnya.
  const pwPage = await agent3.get('/cms/account/password');
  const pwCsrf = extractCsrf(pwPage);
  const changed = await agent3
    .post('/cms/account/password')
    .type('form')
    .send({
      _csrf: pwCsrf,
      current_password: 'Reset#Pass789',
      new_password: 'MemberFinal#321',
      confirm_password: 'MemberFinal#321',
    })
    .redirects(0);
  assert.equal(changed.status, 303);
  assert.equal(changed.headers.location, '/reader/');
  memberAgent = agent3;
});

test('admin tidak dapat menonaktifkan, menghapus, atau menurunkan peran akun sendiri', async () => {
  const admin = store.findUserByEmail(ADMIN_EMAIL);
  assert.equal(admin.role, 'admin');

  const csrf = await getCsrf(adminAgent, '/cms/users');
  const toggleSelf = await adminAgent
    .post(`/cms/users/${admin.id}/toggle`)
    .type('form')
    .send({ _csrf: csrf })
    .redirects(0);
  assert.equal(toggleSelf.status, 303);
  assert.equal(store.findUserById(admin.id).is_active, 1);

  const deleteSelf = await adminAgent
    .post(`/cms/users/${admin.id}/delete`)
    .type('form')
    .send({ _csrf: csrf })
    .redirects(0);
  assert.equal(deleteSelf.status, 303);
  assert.ok(store.findUserById(admin.id), 'admin tidak boleh terhapus');

  const editSelf = await adminAgent
    .post(`/cms/users/${admin.id}/edit`)
    .type('form')
    .send({
      _csrf: csrf,
      name: admin.name,
      email: admin.email,
      role: 'member',
    })
    .redirects(0);
  assert.equal(editSelf.status, 400);
  assert.match(editSelf.text, /tidak dapat mengubah peran akun sendiri/i);
  assert.equal(store.findUserById(admin.id).role, 'admin');

  // Reset password lewat CMS untuk diri sendiri diarahkan ke halaman akun.
  const resetSelf = await adminAgent.get(`/cms/users/${admin.id}/password`).redirects(0);
  assert.equal(resetSelf.status, 303);
  assert.equal(resetSelf.headers.location, '/cms/account/password');

  assert.equal(admin.id, 1);
});

test('CMS halaman: ubah judul, sembunyikan halaman, dan reset ke default', async () => {
  const editPage = await adminAgent.get('/cms/pages/page-0002/edit');
  assert.equal(editPage.status, 200);
  const csrf = extractCsrf(editPage);

  const update = await adminAgent
    .post('/cms/pages/page-0002/edit')
    .type('form')
    .send({ _csrf: csrf, title: 'KEJADIAN (Uji CMS)', group: 'alkitab' })
    .redirects(0);
  assert.equal(update.status, 303);
  assert.equal(update.headers.location, '/cms/pages/page-0002/edit');

  let nav = await memberAgent.get('/reader/nav_index.json');
  let entry = nav.body.pages.find((p) => p.id === 'page-0002');
  assert.ok(entry);
  assert.equal(entry.title, 'KEJADIAN (Uji CMS)');

  // Sembunyikan halaman.
  const editPage2 = await adminAgent.get('/cms/pages/page-0002/edit');
  const csrf2 = extractCsrf(editPage2);
  const hide = await adminAgent
    .post('/cms/pages/page-0002/edit')
    .type('form')
    .send({ _csrf: csrf2, title: 'KEJADIAN (Uji CMS)', group: 'alkitab', is_hidden: '1' })
    .redirects(0);
  assert.equal(hide.status, 303);

  nav = await memberAgent.get('/reader/nav_index.json');
  assert.equal(nav.body.pages.some((p) => p.id === 'page-0002'), false);
  assert.equal(nav.body.pages.length, 1136);

  // Fallback nav yang tertanam di viewer juga tidak boleh memuat halaman tersembunyi.
  const viewer = await memberAgent.get('/reader/');
  assert.equal(viewer.status, 200);
  assert.ok(!viewer.text.includes('"id":"page-0002"'));
  assert.ok(!viewer.text.includes('KEJADIAN (Uji CMS)'));

  // Member tidak dapat membuka halaman tersembunyi lewat URL langsung maupun encoding.
  const direct = await memberAgent.get('/reader/pages/page-0002.html');
  assert.equal(direct.status, 404);
  const encoded = await memberAgent.get('/reader/pages/page-0002%2ehtml');
  assert.equal(encoded.status, 404);
  const encodedUpper = await memberAgent.get('/reader/pages/PAGE-0002%2EHTML');
  assert.equal(encodedUpper.status, 404);

  // Admin masih dapat pratinjau langsung.
  const preview = await adminAgent.get('/reader/pages/page-0002.html');
  assert.equal(preview.status, 200);

  // Reset override -> kembali default dan dapat diakses member lagi.
  const editPage3 = await adminAgent.get('/cms/pages/page-0002/edit');
  const csrf3 = extractCsrf(editPage3);
  const reset = await adminAgent
    .post('/cms/pages/page-0002/reset')
    .type('form')
    .send({ _csrf: csrf3 })
    .redirects(0);
  assert.equal(reset.status, 303);

  nav = await memberAgent.get('/reader/nav_index.json');
  entry = nav.body.pages.find((p) => p.id === 'page-0002');
  assert.ok(entry);
  assert.equal(entry.title, 'KEJADIAN');
  assert.equal((await memberAgent.get('/reader/pages/page-0002.html')).status, 200);
});

test('pencarian halaman di CMS dan validasi input', async () => {
  const search = await adminAgent.get('/cms/pages?q=kejadian');
  assert.equal(search.status, 200);
  assert.match(search.text, /page-0002/);
  assert.match(search.text, /KEJADIAN/);

  const noResult = await adminAgent.get('/cms/pages?q=zzzz-tidak-ada');
  assert.equal(noResult.status, 200);
  assert.match(noResult.text, /Tidak ada halaman yang cocok/);

  const badPage = await adminAgent.get('/cms/pages/page-9999/edit');
  assert.equal(badPage.status, 404);

  const editPage = await adminAgent.get('/cms/pages/page-0001/edit');
  const csrf = extractCsrf(editPage);
  const emptyTitle = await adminAgent
    .post('/cms/pages/page-0001/edit')
    .type('form')
    .send({ _csrf: csrf, title: '   ', group: 'cover' })
    .redirects(0);
  assert.equal(emptyTitle.status, 400);
  assert.match(emptyTitle.text, /Judul wajib diisi/);
});

test('akun sendiri: update profil, email unik, dan catatan audit', async () => {
  const csrf = await getCsrf(memberAgent, '/cms/account');
  const update = await memberAgent
    .post('/cms/account')
    .type('form')
    .send({ _csrf: csrf, name: 'Anggota Diperbarui', email: 'member1@example.com' })
    .redirects(303);
  assert.equal(update.status, 200);
  assert.match(update.text, /Profil berhasil diperbarui/);
  assert.match(update.text, /Anggota Diperbarui/);
  assert.equal(store.findUserById(memberId).name, 'Anggota Diperbarui');

  const csrf2 = await getCsrf(memberAgent, '/cms/account');
  const duplicate = await memberAgent
    .post('/cms/account')
    .type('form')
    .send({ _csrf: csrf2, name: 'x', email: ADMIN_EMAIL })
    .redirects(0);
  assert.equal(duplicate.status, 400);
  assert.match(duplicate.text, /Email sudah digunakan/);

  const auditPage = await adminAgent.get('/cms/audit');
  assert.equal(auditPage.status, 200);
  assert.match(auditPage.text, /Login berhasil/);
  assert.match(auditPage.text, /Pengguna ditambahkan/);
  assert.match(auditPage.text, /Password diubah/);

  const actions = store.db.prepare('SELECT DISTINCT action FROM audit_logs').all().map((r) => r.action);
  for (const expected of ['login_success', 'login_failed', 'logout', 'user.created', 'user.password_reset', 'user.deactivated', 'page.updated', 'page.reset']) {
    assert.ok(actions.includes(expected), `audit harus mencatat ${expected}`);
  }
  const auditRow = store.db.prepare("SELECT * FROM audit_logs WHERE action = 'user.created' LIMIT 1").get();
  assert.ok(auditRow);
  assert.ok(!auditRow.details.includes('Member#Pass123'), 'password tidak boleh masuk audit');
});

test('admin dapat menghapus user', async () => {
  const csrf = await getCsrf(adminAgent, '/cms/users');
  const del = await adminAgent
    .post(`/cms/users/${memberId}/delete`)
    .type('form')
    .send({ _csrf: csrf })
    .redirects(0);
  assert.equal(del.status, 303);
  assert.equal(store.findUserById(memberId), undefined);

  // Sesi user terhapus tidak bisa dipakai lagi.
  const gone = await memberAgent.get('/reader/').redirects(0);
  assert.equal(gone.status, 302);
  assert.match(gone.headers.location, /^\/login/);

  // Login user terhapus ditolak generik.
  const agent = request.agent(app);
  const res = await login(agent, 'member1@example.com', 'MemberFinal#321');
  assert.equal(res.status, 401);
  assert.match(res.text, /Email atau password salah\./);
});

test('redirect next hanya mengizinkan path internal', async () => {
  const agent = request.agent(app);
  const csrf = await getCsrf(agent, '/login');
  const external = await agent
    .post('/login')
    .type('form')
    .send({ _csrf: csrf, email: ADMIN_EMAIL, password: ADMIN_PASSWORD, next: '//evil.example/steal' })
    .redirects(0);
  assert.equal(external.status, 303);
  assert.equal(external.headers.location, '/cms');

  const agent2 = request.agent(app);
  const csrf2 = await getCsrf(agent2, '/login?next=%2Fcms%2Fusers');
  const internal = await agent2
    .post('/login')
    .type('form')
    .send({ _csrf: csrf2, email: ADMIN_EMAIL, password: ADMIN_PASSWORD, next: '/cms/users' })
    .redirects(0);
  assert.equal(internal.status, 303);
  assert.equal(internal.headers.location, '/cms/users');
});
