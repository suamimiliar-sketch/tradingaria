// ═══════════════════════════════════════════════════════════
// ARIA v2.3 — PM2 Ecosystem Configuration
// Manages 2 processes for 24/7 operation:
//   1. aria-agent:     Python trading bot (core logic + WS + reactive)
//   2. aria-dashboard: Node.js Express dashboard (web UI)
//
// Usage:
//   pm2 start ecosystem.config.js
//   pm2 save && pm2 startup
//   pm2 status
//   pm2 logs aria-agent
//   pm2 restart all
// ═══════════════════════════════════════════════════════════

module.exports = {
  apps: [
    // ── 1. ARIA Agent (Python) — Trading Bot Core ──────────
    // Runs: market scanning, signal detection, trade execution,
    //       WebSocket reactive engine, DCA, grid trading
    {
      name: 'aria-agent',
      interpreter: 'python3',     // Use 'python' on Windows
      script: 'aria_agent.py',
      args: '',                   // Add '--paper' for paper mode
      cwd: __dirname,
      watch: false,
      autorestart: true,
      restart_delay: 10000,       // 10s delay before restart on crash
      exp_backoff_restart_delay: 200, // Backoff restart to avoid crash loops
      max_restarts: 50,           // Max restarts within min_uptime window
      min_uptime: '30s',          // Consider started if alive > 30s
      max_memory_restart: '400M', // Restart if memory exceeds 400MB
      kill_timeout: 10000,        // 10s graceful shutdown for WS cleanup
      log_date_format: 'YYYY-MM-DD HH:mm:ss',
      error_file: './logs/aria-agent-error.log',
      out_file: './logs/aria-agent-out.log',
      merge_logs: true,
      env: {
        PYTHONUNBUFFERED: '1',    // Real-time Python output (no buffering)
        PYTHONIOENCODING: 'utf-8',
        ARIA_ENV_FILE: '.env',
        TRADING_PROFILE: 'LIVE',
      },
      // Production environment (pm2 start --env production)
      env_production: {
        ARIA_ENV_FILE: '.env',
        TRADING_PROFILE: 'LIVE',
        PAPER_TRADING: 'false',
        AUTO_TRADE_ENABLED: 'true',
        WS_ENABLED: 'true',
      },
      // Paper mode for testing (pm2 start --env paper)
      env_paper: {
        ARIA_ENV_FILE: '.env.paper',
        TRADING_PROFILE: 'PAPER',
        PAPER_TRADING: 'true',
        AUTO_TRADE_ENABLED: 'false',
        WS_ENABLED: 'true',
      },
    },

    // ── 2. ARIA Dashboard (Node.js) — Web UI ───────────────
    // Runs: Express server, REST API endpoints, SQLite reads
    {
      name: 'aria-dashboard',
      script: 'server.js',
      cwd: __dirname,
      watch: false,
      autorestart: true,
      restart_delay: 5000,
      exp_backoff_restart_delay: 150,
      max_restarts: 30,
      min_uptime: '10s',
      max_memory_restart: '200M',
      log_date_format: 'YYYY-MM-DD HH:mm:ss',
      error_file: './logs/dashboard-error.log',
      out_file: './logs/dashboard-out.log',
      merge_logs: true,
      env: {
        NODE_ENV: 'production',
        PORT: 3000,
      },
    },
    {
      name: 'aria-watchdog',
      interpreter: 'python3',
      script: 'aria_watchdog.py',
      cwd: __dirname,
      watch: false,
      autorestart: true,
      restart_delay: 3000,
      exp_backoff_restart_delay: 100,
      max_restarts: 20,
      min_uptime: '15s',
      max_memory_restart: '120M',
      log_date_format: 'YYYY-MM-DD HH:mm:ss',
      error_file: './logs/watchdog-error.log',
      out_file: './logs/watchdog-out.log',
      merge_logs: true,
      env: {
        WATCHDOG_INTERVAL_SEC: 60,
        WATCHDOG_MAX_RESTARTS_PER_HOUR: 6,
        WATCHDOG_MAX_ERRORS_PER_HOUR: 30,
        WATCHDOG_MAX_WS_RECONNECTS_PER_HOUR: 25,
      },
    },
  ],
};
