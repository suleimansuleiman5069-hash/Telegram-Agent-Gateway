# Architecture and upstream integration

## Unified MCP Gateway

FastMCP exposes one Streamable HTTP resource at `/mcp`. Telegram account tools and Browser MCP tools are registered on the same server; browser tools use the `web_*` prefix and connect to the internal Playwright service over Railway/Docker private networking. Grok should create one connector only.

The former secret-path MCP URL remains available as a compatibility route. New clients should use OAuth at the public `/mcp` endpoint.

## OAuth and Telegram identity

The gateway implements OAuth Authorization Code with PKCE S256 using the MCP Python SDK routes and a persistent SQLite provider.

- Dynamic client registration stores OAuth client metadata encrypted with the existing Fernet session key.
- Authorization state, short-lived authorization codes, and token families persist in SQLite.
- Access and refresh token values are never stored raw; only SHA-256 token hashes are indexed.
- Authorization codes are single-use and short-lived.
- Refresh tokens rotate; re-use of an old refresh token fails and revocation invalidates its token family.
- Tokens are bound to the Telegram account that completed the first-party login and to the expected MCP resource audience.
- The login page displays the registered client name and requested scope before accepting Telegram credentials.
- Telegram phone, OTP and 2FA values are accepted only by the gateway's HTTPS page and are never returned to the MCP client.
- A separate Telethon QR-login flow is available as a fallback when Telegram selects in-app code delivery. It uses Telegram's QR token protocol; the owner scans it from an already signed-in Telegram app, and any 2FA password is entered only on the gateway page.

The gateway remains single-account and single-process. Do not scale replicas against the same Telegram session or SQLite volume.

## Telegram engine and account surface

Fire162/telegram-mcp is the primary Telethon engine. The gateway exposes reviewed methods for account profile, dialogs, messages, contacts, saved messages, media, user/chat profiles, permissions, pinned/scheduled messages, admin logs, chat exports, and bot discovery. Allowlisted non-financial state-changing Telegram operations execute directly under the authenticated MCP OAuth session after input validation and are audit-logged. The gateway deliberately does not expose arbitrary Python execution, bulk messaging, chat-history deletion, chat deletion, wallet or financial operations.

## Browser and Mini Apps

The Browser MCP service is an internal upstream bridged into the unified FastMCP instance. Telegram's MTProto API supplies a real signed WebView URL for Mini Apps, which is opened in isolated Chromium. The gateway does not forge Telegram initData.

A standalone Chromium page is not automatically equivalent to the native Telegram WebApp parent-frame JavaScript Bridge. Mini App behavior must be validated per app; do not claim universal bridge compatibility.

Mini App inspection is read-only by default. A click/fill request creates a short-lived, one-time approval capability. The approval page requires the owner browser session established during Telegram sign-in, validates the same-origin POST, rechecks the snapshot and element, and then executes only the exact approved action. The MCP agent cannot self-approve. Credential, payment, wallet, and high-impact controls are rejected before approval. This is an additional safety gate, not a guarantee that arbitrary Mini App semantics can be classified perfectly.

## Upstream integration

The related public repositories are pinned as Git submodules. They remain separate upstream projects, retaining their original histories and license files. Only Fire162 is imported as the Telegram runtime engine in this integration. Other sources remain references; do not start multiple user-account clients against one session.
