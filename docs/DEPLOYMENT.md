# Deployment

## Hosting requirement

Run on a Linux VM/container host with persistent Docker volumes, outbound Telegram MTProto connectivity, Chromium dependencies, and inbound HTTPS. A Cloudflare Worker alone cannot host persistent Telethon and Chromium processes. Railway currently hosts the gateway and internal browser service.

## Configuration

1. Set `DOMAIN` and `MCP_PUBLIC_BASE_URL=https://DOMAIN`. In the current Railway production environment, the public base is `https://telegram-mcp-edge-production.up.railway.app`.
2. Keep the existing `MCP_PATH_SECRET` for legacy-route compatibility.
3. Keep `SESSION_ENCRYPTION_KEY` stable; it encrypts the Telegram session and OAuth client metadata. Rotating it without migrating encrypted data will make those records unreadable.
4. Set the existing Telegram API credentials in the host's secret manager.
5. Ensure `DATA_DIR` is on persistent storage; OAuth SQLite data and the Telegram session live there.
6. Keep `TELEGRAM_WRITE_ENABLED=false` and `MINIAPP_ACTIONS_ENABLED=false`.

Do not print or paste any secret values into logs, issues or chat.

## Start

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
docker compose up --build -d
```

The Browser MCP container is internal-only; the Gateway bridges its tools over the private network. Caddy is the public HTTPS ingress.

## Grok MCP connector

Create **one** Custom MCP connector:

- Server URL: `https://telegram-mcp-edge-production.up.railway.app/mcp`
- Authentication: OAuth discovery (no static Bearer token or secret-path URL needed).

Grok should discover the protected-resource metadata and authorization-server metadata, register an OAuth client, and start Authorization Code + PKCE. The browser opens the Gateway's Telegram login page; verify the client name and scope shown there. Enter phone, OTP and optional 2FA only on that HTTPS page. Successful login returns the authorization code to Grok, which exchanges it for scoped tokens.

Legacy endpoints under `/s/MCP_PATH_SECRET/mcp` remain for backward compatibility and should not be added as a second connector.

## First-time account sessions

1. Add the one MCP connector in Grok and press Connect.
2. Complete OAuth and Telegram sign-in in the gateway's browser page.
3. Confirm Grok returns to the connected state and can list the unified toolset.
4. Verify `telegram_auth_status` and read-only Telegram tools.
5. Check `web_*` browser tools are present and the internal Browser MCP bridge is healthy.

The Telegram MTProto and Playwright browser profiles are separate session contexts. A successful MTProto login does not automatically authenticate Telegram Web.

## Verification still required

CI and Railway deployment are verified: the Gateway and internal Browser service report `SUCCESS` on the merged OAuth commit, and the Gateway startup logs confirm 25 Browser MCP tools were registered through the internal bridge. CI cannot prove a real Grok login. Before production-ready status, verify OAuth discovery from Grok, DCR, browser redirect/callback, Telegram OTP/2FA, token refresh/revocation, authenticated `initialize` / `tools/list` / `tools/call`, browser bridge restart behavior, and a harmless read-only Mini App interaction. No real Telegram login or financial operation is part of CI.
