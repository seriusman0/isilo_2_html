'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { createConfig } = require('./config');
const { initDatabase } = require('./db');
const { createApp } = require('./app');

async function main() {
  // Muat .env opsional (Node >= 20.12 / 22.5).
  const envFile = path.join(__dirname, '..', '.env');
  if (fs.existsSync(envFile) && typeof process.loadEnvFile === 'function') {
    process.loadEnvFile(envFile);
  }

  const config = createConfig();
  const store = await initDatabase(config);
  const app = await createApp(config, store);

  const server = app.listen(config.port, config.host, () => {
    const urlHost = config.host === '0.0.0.0' || config.host === '::' ? 'localhost' : config.host;
    console.log(`iSilo Reader CMS berjalan di http://${urlHost}:${config.port}`);
    console.log(`Lingkungan: ${config.nodeEnv} | Data: ${config.dataDir}`);
  });

  const cleanup = setInterval(() => {
    try {
      store.deleteExpiredSessions();
    } catch (err) {
      console.error('[sessions] gagal membersihkan sesi kedaluwarsa:', err.message);
    }
  }, 15 * 60 * 1000);
  cleanup.unref();

  let shuttingDown = false;
  function shutdown(signal) {
    if (shuttingDown) return;
    shuttingDown = true;
    console.log(`\nMenerima ${signal}, menutup server...`);
    server.close(() => {
      clearInterval(cleanup);
      try {
        store.close();
      } catch (err) {
        // abaikan saat shutdown
      }
      process.exit(0);
    });
    setTimeout(() => process.exit(1), 10000).unref();
  }

  process.on('SIGINT', () => shutdown('SIGINT'));
  process.on('SIGTERM', () => shutdown('SIGTERM'));
}

main().catch((err) => {
  console.error('Gagal memulai server:', err);
  process.exit(1);
});
