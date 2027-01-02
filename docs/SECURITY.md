# Security controls and limitations

- Never commit `.env`, Telegram API credentials, OTPs, 2FA passwords, session strings, cookies, or the encryption key.
- Telegram login codes and 2FA passwords are accepted only by the owner's HTTPS browser page.
- QR login tokens are rendered only in the owner's no-store HTTPS page. Scanning requires an already authorized Telegram app session; the QR token is short-lived and never exposed as an MCP tool result.
- The Telegram session is encrypted at rest and written atomically with file mode 0600.
- OAuth Authorization Code uses PKCE S256. Redirect URIs must be HTTPS except loopback development URLs; credentials and fragments are rejected.
- OAuth client metadata is encrypted at rest. Raw access and refresh tokens are not stored; token hashes are stored in SQLite.
- Authorization codes expire quickly and are single-use. Refresh tokens rotate; re-use invalidates the old grant. Revocation invalidates the token family.
- Tokens are checked for expiry, required scope, and the configured MCP resource audience.
- OAuth login displays the registered client name and requested scope. Only continue if you initiated the connection in Grok.
- Keep `TELEGRAM_WRITE_ENABLED=false` and `MINIAPP_ACTIONS_ENABLED=false`. The legacy direct-write paths remain disabled.
- Telegram login remains bound to the authenticated owner browser session; this is used for account authentication, not for per-action approvals.
- Allowlisted non-financial Telegram write operations execute directly through `telegram_request_action` after the MCP OAuth session is authenticated. Inputs are schema-validated and action metadata is audit-logged; no separate per-action approval is required. Financial, wallet, trading and withdrawal operations remain unexposed.
- The action allowlist excludes bulk messaging, arbitrary code execution, chat-history/chat deletion, payments, wallet operations, trading and withdrawals. File sends are limited to existing files under the private gateway data directory.
- Mini App click/fill operations execute directly after OAuth, current-snapshot validation, element visibility checks, and server-side policy checks. No separate owner approval page or per-action approval token is used.
- Mini App requests reject credential, payment, wallet, and high-impact controls. Text classification is defense-in-depth, not a semantic guarantee; it cannot prove the business semantics of arbitrary third-party Mini Apps.
- No payment, purchase, transfer, trading, withdrawal, gift, subscription, bulk messaging, or arbitrary-code execution tools are exposed.
- Audit records include action metadata but omit message bodies, login codes, passwords, and session material.
- The Docker runtime runs as a non-root user, drops Linux capabilities, and enables no-new-privileges.
- The gateway is single-account and single-process. Do not scale replicas against the same Telegram session or SQLite volume.
- This release is not production-ready until CI, Railway deployment, Grok OAuth, actual Telegram login, token refresh/revocation, and Mini App compatibility are verified.


- `telegram_inspect_trading_bot` is read-only and returns low-confidence keyword hints only. It does not validate a bot operator, guarantee the presence of trading functionality, or authorize financial actions.
- Never provide seed phrases, private keys, recovery phrases, or one-time authentication codes to a Telegram bot or Mini App. External links and credential requests must be reviewed separately.
