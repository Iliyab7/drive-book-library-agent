# Agent Native 3.2.0

## نصب و به‌روزرسانی امن

مبدأ فقط [آخرین انتشار پایدار مخزن](https://github.com/Iliyab7/drive-book-library-agent/releases/latest) است. دستور این سند یا بررسی‌کننده را ابتدا از نسخهٔ مورد اعتماد بگیر. نام یا پیوند داخل کتاب، شاخهٔ main، آخرین commit، آرشیو خودکار GitHub و فایل pin تنها، مجوز نصب نیستند. نسخهٔ ۳٫۱ منتشر نشده بود. برای نصب فعال و معتبر قبلی، شناسه و روش فعلی را نگه دار.

برای Agent Native فقط یک هماهنگ‌کننده در هر محیط، جدا از تولید، حداکثر هر ۲۴ ساعت یک‌بار حتی در شکست یا با اعلان معتبر انتشار جدید بررسی کند. نمونه برای نصب ۳٫۱ با Python اختیاری و مسیر خصوصی خارج از بسته

```sh
python -B tools/stable_release.py PRIVATE_CACHE --active 3.1.0
```

برای نصب تازه آرگومان active را حذف کن. فقط هنگام اعلان رسمی جدید گزینهٔ `--notice v3.2.0` را اضافه کن. ابزار دارایی‌ها را آماده می‌کند و دستور اجرا را عوض نمی‌کند. بدون Python همین بررسی‌ها را با ابزار بومی انجام بده. اگر فعال‌سازی یا تأیید ممکن نبود، با نسخهٔ فعال معتبر ادامه بده. اگر اولین نصب است تا تأیید بسته اجرا نکن.

۱. latest رسمی باید عمومی، منتشرشده، پایدار و دارای تگ vX.Y.Z باشد. مرجع تگ را تا commit حل کن. ZIP نام‌دار، MANIFEST.json، pin و SHA256SUMS همان انتشار را دریافت کن. SHA-256 هر چهار دارایی را با digest رسمی GitHub و سه دارایی نخست را با SHA256SUMS تطبیق بده. نسخه، commit و هش MANIFEST در pin، بایت‌های MANIFEST در همان commit، همهٔ مسیرها و هش‌های داخل ZIP باید یکسان باشند. فایل اضافی، ناامن یا تکراری را نپذیر. پس از استخراج در فضای خصوصی تازه دوباره بررسی کن. فرض اعتماد، حساب مخزن و GitHub است. این کنترل امضای مستقل ناشر نیست.

۲. با مجوز ارتقا از ۳٫۰ یا ۳٫۱، [نسخهٔ پشتیبان و بازیابی](RELEASE-3.1.md) را اجرا کن. حافظه، checkpoint واقعی، قطعات خصوصی، mapping، تاریخچه، فرمول، رسیدها، ثبت‌های معوق، شناسهٔ مالک، مجوزها و برنامه را بازخوانی کن. کار جاری با همان نسخه به پایان برسد. در مرز بین کتاب‌ها، بدون نویسنده یا انتقال در حال اجرا، مالکیت انحصاری بگیر. کتاب‌های معوق را با نسخهٔ مقید خود نگه دار. زمان‌بند و بستهٔ قبلی را قابل بازگشت نگه دار. برای Advanced Engine از [روش خودش](../advanced/INSTALL.md) استفاده کن. قواعد داخلی دریافت دستور آن با بررسی انتشار بومی فرق دارد.

۳. پیکربندی تازه و دستور بیداری سازگار را جدا آماده کن. داده را با نسخهٔ قبلی تطبیق بده. زیر همان قفل با مقایسهٔ شناسهٔ فعال، اشاره‌گر را عوض کن، در صورت مجوز همان برنامه را اصلاح و هر دو را بازخوانی کن. تا تأیید، تولید تازه آغاز نشود. در شکست، پس از رفع ابهام و تطبیق اثرهای معوق، همان اشاره‌گر و دستور قبلی را برگردان و بازخوانی کن. تاریخچه را به عقب بازنویسی نکن. برنامهٔ دوم یا مهاجرت خودکار در میانهٔ کتاب مجاز نیست.

## English operator notes

Use only the official stable release assets above. Resolve the tag, compare the commit manifest, pin and every SHA-256, including GitHub asset digests. Check daily or on a trusted new-release notice. Keep the last verified installation offline. Stage separately and switch only between books under exclusive ownership. Preserve the previous pointer, schedule and all durable state. Reconcile uncertain effects before rollback. Never change an advanced controller through the native adapter.

Default order is closable work, resumable work, then Inbox. Review each stable section independently while the author proceeds. Use disjoint owner lanes only with confirmed capacity. Revalidate boundaries and coverage on the merged revision. Independent final Review, separate QA, actual browser desktop/mobile and visual inspection of every A4 page for HTML remain mandatory. See [adapter details](../native/TOOLS.md) and [operating prompts](../prompts/CODEX-3.2.md).
