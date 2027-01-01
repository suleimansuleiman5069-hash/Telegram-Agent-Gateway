# Security controls and limitations

- Never commit `.env`, Telegram API credentials, OTPs, 2FA passwords, session strings, cookies, or the encryption key.
- Telegram login codes and 2FA passwords are accepted only by the owner's HTTPS browser page.
- The Telegram session is encrypted at rest and written atomically with file mode 0600.
- OAuth Authorization Code uses PKCE S256. Redirect URIs must be HTTPS except loopback development URLs; credentials and fragments are rejected.
- OAuth client metadata is encrypted at rest. Raw access and refresh tokens are not stored; token hashes are stored in SQLite.
- Authorization codes expire quickly and are single-use. Refresh tokens rotate; re-use invalidates the old grant. Revocation invalidates the token family.
- Tokens are checked for expiry, required scope, and the configured MCP resource audience.
- OAuth login displays the registered client name and requested scope. Only continue if you initiated the connection in Grok.
- Keep `TELEGRAM_WRITE_ENABLED=false` and `MINIAPP_ACTIONS_ENABLED=false`. Do not enable them based on the model's `owner_approved` argument.
- Grok's remote MCP integration does not provide a server-side human approval guarantee for every tool call. The `owner_approved` argument is model-supplied, not proof of a human approval dialog.
- Mini App actions require a server-side feature flag and a purpose, but these are not cryptographic proof of a human approval. Text-based risk filters cannot classify every app-specific workflow. Keep `MINIAPP_ACTIONS_ENABLED=false`.
- No payment, purchase, transfer, trading, withdrawal, gift, subscription, bulk messaging, or arbitrary-code execution tools are exposed.
- Audit records include action metadata but omit message bodies, login codes, passwords, and session material.
- The Docker runtime runs as a non-root user, drops Linux capabilities, and enables no-new-privileges.
- The gateway is single-account and single-process. Do not scale replicas against the same Telegram session or SQLite volume.
- This release is not production-ready until PR CI, Railway deployment, Grok OAuth, actual Telegram login, token refresh/revocation, and Mini App compatibility are verified.
