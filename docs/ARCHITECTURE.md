# Architecture and upstream integration

## Primary engine

Fire162/telegram-mcp is the primary Telethon engine. Its TelegramService exposes account dialogs, message search/history, Mini App WebView URL resolution, and inline-button primitives. The gateway imports the pinned telegram_service module and deliberately does not expose its arbitrary Python execution tool.

## Authentication

The owner connects once through a browser page. The page collects the international phone number, Telegram one-time code, and optional Telegram 2FA password. These values are not returned to the MCP client. A Telethon StringSession is encrypted with Fernet and persisted on the host. After restart, the gateway decrypts the session into process memory.

## MCP

FastMCP exposes Streamable HTTP at /mcp. The external endpoint is protected by a 64+ character random path secret so MCP clients that only accept a URL can connect without custom headers. Treat the full URL as a password.

## Mini Apps

The gateway asks Telegram's MTProto API for the actual authenticated WebView URL using the primary upstream's get_web_app_url method, then opens that URL in isolated Chromium via Playwright. It does not invent or forge Telegram initData. Browser compatibility depends on the Mini App and Telegram WebApp runtime.

## Source integration

The ten related public repositories are pinned as Git submodules. They remain separate upstream projects, retaining their original histories and license files. Only Fire162 is imported as the runtime engine in this first integration. Other sources are retained for comparison and future adapter work; do not start multiple user-account clients against one session.
