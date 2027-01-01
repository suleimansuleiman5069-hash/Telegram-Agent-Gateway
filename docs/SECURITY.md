# Security controls and limitations

- Never commit .env, Telegram API credentials, OTPs, 2FA passwords, session strings, cookies, or the encryption key.
- Telegram login codes and 2FA passwords are accepted only by the owner's browser page.
- The Telegram session is encrypted at rest and written atomically with file mode 0600.
- The MCP URL contains a high-entropy secret path. Treat the entire URL as a credential and rotate it if disclosed.
- HTTPS is mandatory outside localhost. Caddy terminates TLS and renews certificates when DNS and ports 80/443 are configured.
- Keep TELEGRAM_WRITE_ENABLED=false and MINIAPP_ACTIONS_ENABLED=false until the owner explicitly chooses to enable them.
- Mini App actions require both a server-side feature flag and an owner_approved argument. These are defense-in-depth signals, not cryptographic proof of a human approval dialog; high-risk actions are excluded by policy.
- No payment, purchase, transfer, trading, withdrawal, gift, subscription, bulk messaging, or arbitrary-code execution tools are exposed.
- Audit records include action metadata but omit message bodies, login codes, passwords, and session material.
- The initial release is single-account and single-process. Do not scale replicas against the same Telegram session.
- This is not production-ready until hosted authentication, Grok connection, security review, and Mini App compatibility are verified.
