# Telegram Agent Gateway

بوابة MCP موحّدة لوكلاء الذكاء الاصطناعي للوصول المصرّح به إلى حساب Telegram الشخصي وفتح Mini Apps والتفاعل معها عبر MTProto وPlaywright.

## الحالة الحالية

- **Committed:** بنية MCP Streamable HTTP، صفحة تسجيل دخول بالهاتف ورمز Telegram و2FA، تشفير جلسة Telegram عند التخزين، أدوات قراءة المحادثات والبحث، وطبقة فتح Mini Apps.
- **Pinned:** اثنا عشر مستودعاً من GitHub ذات صلة مثبتة كـ Git Submodules على commits محددة؛ راجع [UPSTREAMS.md](UPSTREAMS.md).
- **Not verified yet:** لم يكتمل تشغيل Docker أو CI أو تسجيل الدخول بحساب حقيقي أو اتصال Grok أو اختبار Mini Apps الفعلية.
- **Hosting blocker:** لا يوجد مضيف عام متاح حالياً. يلزم Linux container/VM مع تخزين دائم وHTTPS واتصال MTProto صادر وChromium. Cloudflare Workers وحدها لا تستضيف Telethon وPlaywright كعمليات مستمرة.

## ربط Grok وتسجيل الدخول بالهاتف

بعد نشر الخدمة على نطاق HTTPS:

1. افتح https://grok.com/connectors ثم New Connector → Custom.
2. أضف رابط MCP: `https://YOUR_DOMAIN/s/YOUR_64_CHAR_SECRET/mcp`.
3. اطلب من Grok استدعاء `telegram_get_auth_url`.
3. افتح رابط المصادقة الناتج على هاتفك.
4. أدخل رقم هاتف Telegram، ثم رمز التحقق، ثم كلمة مرور 2FA إن طُلبت.
5. ارجع إلى Grok واستدعِ `telegram_auth_status` للتحقق من الاتصال.

رمز التحقق وكلمة مرور 2FA يُدخلان في صفحة المصادقة فقط، ولا يُرسلان إلى Grok أو إلى محادثة. يلزم إنشاء Telegram API ID وAPI Hash من https://my.telegram.org/apps.

## أدوات MCP الحالية

- `telegram_get_auth_url` و`telegram_auth_status`
- `telegram_list_dialogs` و`telegram_search_messages` و`telegram_get_chat_history`
- `telegram_open_mini_app` لاستخراج WebView الموثق وفتحه داخلياً دون كشف رابط الجلسة الموقّع
- `miniapp_snapshot` لاكتشاف عناصر الواجهة وإصدار Snapshot ID مؤقت، و`miniapp_click` و`miniapp_fill` لتنفيذ تفاعل مربوط باللقطة، و`miniapp_close` لإغلاقها
- `telegram_send_message`

عمليات الكتابة وMini App actions معطلة افتراضياً بعلامات إعدادات الخادم. واجهة xAI Remote MCP لا تدعم حالياً require_approval؛ لذلك لا تعتبر owner_approved بديلاً عن موافقة بشرية موثوقة. لا تفعّل أدوات التغيير إلا أثناء إشرافك المباشر. لا توجد أدوات دفع أو شراء أو تحويل أو تداول أو سحب أو تنفيذ كود Python عشوائي.

## البناء والتشغيل

```bash
git clone --recurse-submodules https://github.com/suleimansuleiman5069-hash/Telegram-Agent-Gateway.git
cd Telegram-Agent-Gateway
cp .env.example .env
```

أكمل متغيرات البيئة محلياً وفق [دليل النشر](docs/DEPLOYMENT.md)، ثم:

```bash
docker compose up --build -d
```

لا ترفع `.env` أو مفاتيح Telegram أو جلسات الحساب إلى GitHub. راجع [نموذج الأمان](docs/SECURITY.md).

## التراخيص

كل upstream يبقى مشروعاً مستقلاً تحت ترخيصه الأصلي. مستودعا DaymaNKinG990/tma-test-framework وnguyenvanduocit/telegram-mcp لم يعلنا ترخيصاً في commits التي فُحصت؛ لذلك يُحتفظ بهما كمرجعين Submodule فقط ولا يُنسخ أو يعاد توزيعهما. راجع UPSTREAMS.md.
