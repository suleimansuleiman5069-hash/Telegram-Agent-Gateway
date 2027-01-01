# Deployment

## Hosting requirement

The gateway needs a public Linux container host or VM with persistent storage, outbound MTProto connectivity, Chromium/Playwright, and inbound HTTPS. A Cloudflare Worker alone cannot host the persistent Telethon client and Chromium browser process. Cloudflare DNS/proxy may front a compatible host, but the application process must run on a container-capable machine.

## Configuration

1. Point DOMAIN to the host's public IP.
2. Copy .env.example to .env.
3. Set DOMAIN and MCP_PUBLIC_BASE_URL=https://DOMAIN.
4. Generate MCP_PATH_SECRET with openssl rand -hex 32.
5. Generate SESSION_ENCRYPTION_KEY with python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())".
6. Create Telegram API credentials at https://my.telegram.org/apps and set TELEGRAM_API_ID and TELEGRAM_API_HASH.
7. Keep both write flags false for first login and read-only validation.

## Start

    git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
    cd Telegram-Agent-Gateway
    cp .env.example .env
    docker compose up --build -d

Grok MCP URL:

    https://DOMAIN/s/MCP_PATH_SECRET/mcp

After connecting, call telegram_get_auth_url, open the returned page on your phone, and complete Telegram phone/code/2FA sign-in. Then call telegram_auth_status.

## Verification still required

No public host has been provisioned, and no real Telegram account login or Grok MCP handshake has been performed by this repository commit. Playwright browser automation and real Mini App compatibility require hosted integration tests.
