# Deployment

## Hosting requirement

The gateway needs a public Linux container host or VM with persistent storage, outbound MTProto connectivity, Chromium/Playwright, and inbound HTTPS. A Cloudflare Worker alone cannot host the persistent Telethon client and Chromium browser process. Cloudflare Containers can run Linux images, but current pricing lists no free container compute; usage is included with the $5/month Workers Paid plan, and container disks are ephemeral by default unless snapshots or external persistence are configured. See https://developers.cloudflare.com/containers/platform/pricing/ and https://developers.cloudflare.com/containers/concepts/architecture/.

## Zero-cost hosting candidate

Oracle Cloud Infrastructure (OCI) Always Free currently documents an Ampere A1 allowance equivalent to 2 OCPUs and 12 GB RAM, plus 200 GB total block volume. This is enough capacity in principle for the gateway and Chromium on ARM64, but account verification normally requires a mobile number and a credit/debit card; availability of free VM capacity is not guaranteed, and idle instances may be reclaimed. The VM must be created in the account's home region. See https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm and https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm. This is a candidate, not a provisioned host.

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

After connecting, call telegram_get_auth_url, open the returned page on your phone, and complete Telegram phone/code/2FA sign-in. Then call telegram_auth_status. Grok Remote MCP accepts Streaming HTTP and SSE transports; the gateway uses Streamable HTTP. See https://docs.grok.com/developers/tools/remote-mcp.

## Verification still required

No public host has been provisioned, and no real Telegram account login or Grok MCP handshake has been performed by this repository commit. Playwright browser automation and real Mini App compatibility require hosted integration tests.
