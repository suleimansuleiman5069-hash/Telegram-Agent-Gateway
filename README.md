# Telegram Agent Gateway

بوابة MCP موحّدة لوكلاء الذكاء الاصطناعي للوصول المصرّح به إلى حساب Telegram وأدوات المتصفح من خلال اتصال واحد.

## Runtime architecture

- **Unified Gateway:** FastMCP Streamable HTTP عند `/mcp`.
- **OAuth 2.1:** Authorization Code + PKCE (S256)، Dynamic Client Registration، Bearer tokens، refresh rotation وrevocation.
- **Telegram MTProto:** صفحة تسجيل آمنة للهاتف وOTP و2FA، مع QR login fallback؛ لا تُرسل بيانات الدخول إلى Grok.
- **Browser MCP:** أدوات Microsoft Playwright تُدمج داخلياً في Gateway وتظهر بأسماء `web_*`؛ لا تحتاج اتصال MCP ثانياً.
- **Account tools:** ملفات الحساب، الحوارات، الرسائل، جهات الاتصال، ملفات الوسائط، سجل الإدارة، الانتظار والتصدير.
- **Mini Apps:** فتح WebView حقيقي والتقاط snapshot؛ تنفذ عمليات click/fill المسموح بها مباشرة بعد OAuth والتحقق من سياسة الخادم، دون موافقة منفصلة لكل إجراء.
- **Persistence:** جلسة Telegram مشفرة، OAuth client metadata مشفرة، وAccess/Refresh tokens محفوظة كـSHA-256 hashes داخل SQLite.
- **Caddy:** مدخل HTTPS واحد يوجّه الطلبات إلى Gateway؛ لا يُنشر منفذ Playwright على الإنترنت.

## Grok connection

أضف Custom MCP connector واحداً في Grok بعنوان:

`https://telegram-mcp-edge-production.up.railway.app/mcp`

اضغط Connect لإكمال OAuth في المتصفح. بعد موافقة تسجيل الدخول، استخدم الهاتف والرمز أو خيار QR login. أدخل كلمة مرور 2FA إن طُلبت في صفحة البوابة فقط. لا تلصق هذه البيانات في Grok أو أي محادثة.

المسار القديم المحمي بـ`MCP_PATH_SECRET` يبقى للتوافق المؤقت، لكنه ليس المسار الموصى به للاتصال الجديد.

## Mini App interaction

1. استخدم `telegram_open_mini_app` لفتح التطبيق عبر رابط WebView موقع من Telegram.
2. استخدم `miniapp_snapshot` لفحص الصفحة والعناصر.
3. استخدم `miniapp_request_click` أو `miniapp_request_fill` لطلب إجراء.
4. افتح رابط الموافقة في نفس المتصفح الذي أكمل تسجيل دخول Telegram، وراجع الإجراء ثم وافق أو ألغِ.
5. استخدم `miniapp_action_status` لمعرفة النتيجة.

لا توجد خطوة موافقة منفصلة لكل click/fill. تُحظر حقول كلمات المرور ورموز التحقق وبيانات البطاقات والمحافظ، كما تُحظر عناصر Mini App التي تُصنّف كمالية أو عالية التأثير. Chromium المستقل لا يحاكي كل خصائص Telegram WebApp native bridge؛ اختبر كل تطبيق على حدة.

## Telegram account actions

Call `telegram_list_supported_actions` to discover exact action names and argument schemas. Use `telegram_request_action` for validated, allowlisted non-financial account operations such as sending/editing messages, forwarding, reactions, polls, drafts, scheduling, joining/leaving chats, pinning, chat settings, invite links, and contact/blocklist changes. These operations execute immediately under the connected Telegram OAuth session and are recorded in the audit log; no separate per-action approval link is required. Financial and wallet operations are not exposed. Mini App click/fill actions execute directly after OAuth and server-side policy validation; sensitive/high-impact controls remain blocked.

Bulk messaging, arbitrary Python execution, deleting chat history/chats, payments, wallet operations, trading and withdrawals are not exposed. The agent cannot approve its own request.

## Current verification boundary

- **Deployed:** commit `d72fcc0` merged to `main`; Railway Gateway and Browser services report `SUCCESS`.
- **Runtime verified:** Gateway startup logs confirm 25 Browser MCP tools registered through the private bridge.
- **CI verified:** compilation, unit tests, gateway import, upstream adapter wiring, Docker Compose validation, and production image build passed for the preceding deployment.
- **Not yet verified end-to-end:** Grok OAuth callback, real Telegram OTP/2FA completion, authenticated MCP tool calls, and app-specific Mini App compatibility.

## Security defaults

- `TELEGRAM_WRITE_ENABLED=false`
- Allowlisted non-financial Mini App click/fill actions require no per-action approval or separate feature flag; OAuth, snapshot validation, and sensitive-action filters remain enforced.
- No payment, purchase, transfer, trading, withdrawal or arbitrary wallet-secret tools.
- No Telegram OTP, 2FA password, session string or encryption key in chat or GitHub.
- The gateway does not expose Fire162's arbitrary Python execution tool.

## Run

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
# Complete .env locally, then:
docker compose up --build -d
```

راجع [دليل النشر](docs/DEPLOYMENT.md) و[نموذج الأمان](docs/SECURITY.md).
