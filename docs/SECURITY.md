# Security controls and limitations

- Never commit `.env`, Telegram API credentials, OTPs, 2FA passwords, session strings, cookies, or the encryption key.
- Telegram login codes and 2FA passwords are accepted only by the owner's HTTPS browser page.
- The Telegram session is encrypted at rest and written atomically with file mode 0600.
- OAuth Authorization Code uses PKCE S256. Redirect URIs must be HTTPS except loopback development URLs; credentials and fragments are rejected.
- OAuth client metadata is encrypted at rest. Raw access and refresh tokens are not stored; token hashes are stored in SQLite.
- Authorization codes expire quickly and are single-use. Refresh tokens rotate; re-use invalidates the old grant. Revocation invalidates the token family.
- Tokens are checked for expiry, required scope, and the configured MCP resource audience.
- OAuth login displays the registered client name and requested scope. Only continue if you initiated the connection in Grok.
- Keep `TELEGRAM_WRITE_ENABLED=false` and `MINIAPP_ACTIONS_ENABLED=false`. The legacy direct-write paths remain disabled.
- Allowlisted Telegram write operations are exposed only through `telegram_request_action`; each request is bound to a one-time token and the owner browser session, requires a same-origin POST, expires after five minutes, and is revalidated before execution. The approval page displays the exact action and arguments.
- The action allowlist excludes bulk messaging, arbitrary code execution, chat-history/chat deletion, payments, wallet operations, trading and withdrawals. File sends are limited to existing files under the private gateway data directory.
- New Mini App click/fill operations use a separate, short-lived owner approval flow. The approval token is one-time; the approval page requires the browser session created by Telegram sign-in, same-origin POST, an unexpired request, and an unchanged page snapshot. The MCP agent cannot approve by setting a model argument.
- Mini App requests reject credential, payment, wallet, and high-impact controls. Text classification is defense-in-depth, not a semantic guarantee; the owner must review the exact app, control, purpose, and value before approving.
- No payment, purchase, transfer, trading, withdrawal, gift, subscription, bulk messaging, or arbitrary-code execution tools are exposed.
- Audit records include action metadata but omit message bodies, login codes, passwords, and session material.
- The Docker runtime runs as a non-root user, drops Linux capabilities, and enables no-new-privileges.
- The gateway is single-account and single-process. Do not scale replicas against the same Telegram session or SQLite volume.
- This release is not production-ready until CI, Railway deployment, Grok OAuth, actual Telegram login, token refresh/revocation, owner approval round-trip, and Mini App compatibility are verified.
