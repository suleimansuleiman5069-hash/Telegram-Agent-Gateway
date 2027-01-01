# Telegram Agent Gateway

بوابة MCP لوكلاء الذكاء الاصطناعي للوصول المصرّح به إلى حساب Telegram عبر MTProto، واستخدام Telegram Web وMini Apps عبر Playwright MCP الرسمي.

## Runtime architecture

- **Telegram Gateway:** جلسة MTProto مستقلة ومشفرة، صفحة دخول الهاتف/OTP/2FA، وأدوات قراءة Telegram.
- **Playwright MCP:** خدمة مستقلة مبنية من Microsoft upstream المثبت في `vendor/microsoft-playwright-mcp`. تشغّل Chromium headless بملف مستخدم دائم داخل Docker volume.
- **Caddy:** مدخل HTTPS واحد يوجّه المسارات إلى الخدمتين. لا يُنشر منفذ Playwright على المضيف أو الإنترنت مباشرة.
- **Grok:** يربط نقطتي MCP منفصلتين على النطاق نفسه؛ أدوات Telegram عبر المسار الأول وأدوات المتصفح عبر الثاني.

## حالة التحقق

- **Committed:** Telegram Gateway، upstreams المثبتة، وخدمة Playwright MCP ضمن Docker Compose.
- **CI:** يفحص ملفات upstream وتهيئة Compose ويبني صورة Gateway.
- **Not yet verified:** تشغيل الحاويتين على مضيف فعلي، تسجيل دخول Telegram Web عبر QR، اتصال Grok بالنقطتين، واختبار Mini App حقيقية. نجاح CI لا يثبت هذه الخطوات.

## Grok MCP endpoints

بعد تشغيل الخدمة على HTTPS:

1. Telegram account tools: `https://YOUR_DOMAIN/s/YOUR_64_CHAR_SECRET/mcp`
2. Telegram Web browser tools: `https://YOUR_DOMAIN/browser/s/YOUR_64_CHAR_SECRET/mcp`

أضف كل عنوان كـ Custom MCP connector مستقل في Grok. النقطتان تستخدمان السر عالي العشوائية نفسه من `MCP_PATH_SECRET`، ولا يلزم سر إضافي. لا تشارك الرابط أو السر.

## First-time sign-in

### Telegram Gateway / MTProto
استدعِ `telegram_get_auth_url` وافتح صفحة الدخول على هاتفك. أدخل رقم الهاتف والرمز وكلمة مرور 2FA (إن طُلبت) داخل صفحة المصادقة فقط. تحقق عبر `telegram_auth_status`.

### Telegram Web / Playwright
استدعِ أداة المتصفح لفتح `https://web.telegram.org/k/`. عند ظهور QR، اعرض لقطة الشاشة وامسح الرمز من تطبيق Telegram على الهاتف عبر Settings → Devices → Link Desktop Device. لا ترسل OTP أو كلمات المرور في محادثة Grok. جلسة المتصفح تُحفظ في volume مستقل وتبقى منفصلة عن جلسة MTProto؛ يجب تسجيل الدخول في كل واحدة على حدة.

## Mini Apps

استخدم Telegram Web browser session لفتح Mini Apps التي تعتمد على Telegram Web parent-frame JavaScript Bridge. لا تعتبر فتح WebView URL موقّع في صفحة مستقلة مكافئاً لبيئة Telegram Web. لا تفعّل أي عملية تغيير أو إرسال إلا بعد مراجعة مقصدها وموافقة المالك.

## Security defaults

- `TELEGRAM_WRITE_ENABLED=false`
- `MINIAPP_ACTIONS_ENABLED=false`
- Playwright MCP داخلي على Docker network فقط؛ Caddy يمرر له المسار المحمي بالسر.
- `--no-webmcp` يعطل أدوات WebMCP التجريبية التي قد يعلنها محتوى الصفحات.
- لا تستخدم المتصفح لإدخال بيانات دفع أو مفاتيح محافظ أو رموز تحقق أو كلمات مرور.
- لا توجد عمليات دفع أو شراء أو تحويل أو تداول أو سحب أو هدايا مسموحة.
- لا ترفع `.env` أو بيانات المتصفح أو جلسات Telegram إلى GitHub.

## Run

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
# Complete .env locally, then:
docker compose up --build -d
```

راجع [دليل النشر](docs/DEPLOYMENT.md) و[نموذج الأمان](docs/SECURITY.md).
