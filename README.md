# Telegram Agent Gateway

بوابة MCP موحّدة لوكلاء الذكاء الاصطناعي للوصول المصرّح به إلى حساب Telegram وأدوات المتصفح من خلال اتصال واحد.

## Runtime architecture

- **Unified Gateway:** FastMCP Streamable HTTP عند `/mcp`.
- **OAuth 2.1:** Authorization Code + PKCE (S256)، Dynamic Client Registration، Bearer tokens، refresh rotation وrevocation.
- **Telegram MTProto:** صفحة تسجيل آمنة للهاتف وOTP و2FA؛ لا تُرسل بيانات الدخول إلى Grok.
- **Browser MCP:** أدوات Microsoft Playwright تُدمج داخلياً في Gateway وتظهر بأسماء `web_*`؛ لا تحتاج اتصال MCP ثانياً.
- **Persistence:** جلسة Telegram مشفرة، OAuth client metadata مشفرة، وAccess/Refresh tokens محفوظة كـSHA-256 hashes داخل SQLite.
- **Caddy:** مدخل HTTPS واحد يوجّه الطلبات إلى Gateway؛ لا يُنشر منفذ Playwright على الإنترنت.

## Grok connection

بعد نشر إصدار OAuth، أضف Custom MCP connector واحداً في Grok بعنوان:

`https://YOUR_DOMAIN/mcp`

اضغط Connect لإكمال OAuth في المتصفح. بعد موافقة تسجيل الدخول، أدخل رقم الهاتف ورمز Telegram وكلمة مرور 2FA إن طُلبت في صفحة البوابة فقط. لا تلصق هذه البيانات في Grok أو أي محادثة.

المسار القديم المحمي بـ`MCP_PATH_SECRET` يبقى للتوافق المؤقت، لكنه ليس المسار الموصى به للاتصال الجديد.

## Current verification boundary

- **Implemented in PR:** OAuth provider and wiring, SQLite persistence, PKCE code exchange, refresh rotation, revocation, resource audience check, DCR redirect URI validation, consent context, CI tests.
- **Not yet deployed:** PR must pass CI, merge, then Railway deploy and endpoint checks.
- **Not yet verified end-to-end:** Grok Custom Connector login, actual Telegram OTP/2FA, authenticated MCP tool listing/calls, browser bridge availability after restart.
- **Mini Apps limitation:** MTProto resolves a real signed Telegram WebView URL, but standalone Chromium does not automatically reproduce every native Telegram WebApp bridge capability. Validate each Mini App before claiming full compatibility.

## Security defaults

- `TELEGRAM_WRITE_ENABLED=false`
- `MINIAPP_ACTIONS_ENABLED=false`
- No payment, purchase, transfer, trading, withdrawal or arbitrary wallet-secret tools.
- No Telegram OTP, 2FA password, session string or encryption key in chat or GitHub.
- `owner_approved` is a model-supplied argument, not cryptographic proof of human approval.

## Run

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
# Complete .env locally, then:
docker compose up --build -d
```

راجع [دليل النشر](docs/DEPLOYMENT.md) و[نموذج الأمان](docs/SECURITY.md).
