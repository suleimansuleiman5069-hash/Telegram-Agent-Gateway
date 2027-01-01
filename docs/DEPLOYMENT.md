# Deployment

## Hosting requirement

Run on a Linux VM/container host with persistent Docker volumes, outbound Telegram MTProto connectivity, Chromium dependencies, and inbound HTTPS. A Cloudflare Worker alone cannot host persistent Telethon and Chromium processes.

## Configuration

1. Point DOMAIN to the host's public IP.
2. Copy .env.example to .env.
3. Set DOMAIN and MCP_PUBLIC_BASE_URL=https://DOMAIN.
4. Generate MCP_PATH_SECRET with `openssl rand -hex 32`.
5. Generate SESSION_ENCRYPTION_KEY with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
6. Create Telegram API credentials at https://my.telegram.org/apps and set TELEGRAM_API_ID and TELEGRAM_API_HASH.
7. Keep TELEGRAM_WRITE_ENABLED and MINIAPP_ACTIONS_ENABLED false for initial validation.

## Start

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
docker compose up --build -d
```

The first build also builds Microsoft's pinned Playwright MCP Dockerfile using the exact Node version in its upstream NODE_VERSION file. Browser state is persisted in the playwright_profile Docker volume. The browser container has no published host port; Caddy is the only public ingress.

## Grok MCP connectors

Configure two Custom MCP connectors on the same HTTPS domain:

- Telegram MTProto: `https://DOMAIN/s/MCP_PATH_SECRET/mcp`
- Telegram Web / Playwright: `https://DOMAIN/browser/s/MCP_PATH_SECRET/mcp`

Both routes are protected by the same high-entropy MCP_PATH_SECRET. Rotate the secret in .env and restart Caddy/Gateway together to invalidate both routes.

## First-time account sessions

1. Connect to the Telegram MTProto endpoint and call telegram_get_auth_url. Complete phone/code/2FA only in the gateway's HTTPS auth page, then verify telegram_auth_status.
2. Connect to the Playwright endpoint and navigate to https://web.telegram.org/k/.
3. Display the QR screenshot returned by Playwright MCP. On the Telegram mobile app, use Settings → Devices → Link Desktop Device to scan it.
4. Verify Telegram Web is authenticated, then open a Mini App from Telegram Web itself. This is the session that supplies Telegram Web's parent-frame JavaScript Bridge.

The MTProto and Telegram Web browser sessions are separate logins and separate persistent stores. Do not copy Telegram session strings, cookies, storage-state files, OTPs, or 2FA passwords between them.

## Verification still required

CI can validate repository syntax and build the Gateway image, but it cannot prove a real login. Before calling this production-ready, verify both container health states, both MCP handshakes from Grok, QR sign-in persistence after restart, a real Mini App launch from Telegram Web, and a harmless read-only interaction. No deployment or live Telegram account login is performed by this repository change.
