# Agent Native 3.1.0 · Continuity

[Quick start](../prompts/QUICK-START-EN.md) · [دستور ارتقا](../prompts/UPGRADE-FA.md) · [Evidence and compatibility](../acceptance/CONTINUITY.md)

Agent Native is the default for fresh installations. Use only the capabilities needed for the current stage. The optional [JavaScript checks](../native/TOOLS.md) do not run a background service. The [advanced controllers](../advanced/README.md) keep their own installation, pinning and serialization rules.

## راه مهاجرت

۱. فقط با درخواست معتبر برای همان محیط اقدام کن. نسخه، روش، عامل، حساب، نگاشت‌های خصوصی، شناسهٔ همهٔ مقصدها، تنظیم و شناسهٔ زمان‌بند، کارهای باز و عملیات معوق را مشخص کن. از پیکربندی، فهرست، پایگاه قدیمی، دستور و اشاره‌گرها و محتوای قابل بازیابی پشتیبان قابل بازخوانی بگیر. محیط جدید نساز. نویسندهٔ فعال را قطع نکن. پیش از فعال‌سازی، در مرز امن مالکیت انحصاری بگیر.

۲. در Agent Native نسخهٔ ۳٫۰ یا مسیر ابزارهای اختیاری، همان قرارداد خروجی و شناسه‌ها را نگه دار. تنظیمات جدید را جداگانه آماده کن. فقط مقادیر مفقود را با [الگو](../templates/config.example.json) تکمیل کن. مجوز تازه استنباط نکن. شناسهٔ برنامه باقی می‌ماند. متن دستور جدید و وضعیت واقعی [پایش](../native/AUTOMATION.md) را قبل از تغییر مجاز، با برنامهٔ موجود تطبیق بده. ابزار migrate_config پایتون مخصوص تنظیمات پیشرفته است.

۳. برای کتاب باز، ابتدا مرجع قبلی را با فایل واقعی و هش باز کن. شناسهٔ کتاب، PDF، تاریخچه، نظرهای معتبر همان بایت‌ها و کارهای معوق را نگه دار. رکورد قدیمی بدون format با همان ساختار خوانده می‌شود. در صورت تبدیل، دادهٔ بازخوانی‌شده را بدون ترجمهٔ دوباره در قطعهٔ تازه با شاهد مرز، دارایی‌ها، زبان، نسخهٔ واژه‌نامه و سبک ذخیره کن. بازه‌ها را از محتوا بساز. قطعات قدیم و جدید را با تغییر صوری شمارهٔ قالب مخلوط نکن. ابتدا برابری محتوا، شمارش و محل ادامه را ثابت کن. از شکاف باقی‌مانده ادامه بده.

۴. برای ۲٫۴، ۲٫۵ و ۳٫۰ پیشرفته از [دستور همان مجری](../advanced/INSTALL.md) استفاده کن. کار باز در نسخهٔ پین‌شده ابتدا با همان بسته و کنترل‌کننده بازیابی و تکمیل می‌شود. پایگاه داده و binding قبلی را جایگزین یا خالی نکن. مجری وابسته به main به runner متناظر همان نسخه نیاز دارد. خواندن دستورهای فعال ۲٫۵ و ۳٫۰ با همان شناسه‌های عملیاتی پشتیبانی می‌شود. مسیر بومی سبک مجوز تغییر وضعیت مجری پیشرفته نیست.

۵. فهرست قدیمی را با کلید کتاب، نسخه و رسید تطبیق بده. شماره، لینک، ستون سفارشی، فرمول، نما، سابقه و تحویل‌های بسته را حفظ کن. فقط فیلد مفقود را در مقصد مجاز اضافه کن. اگر تطبیق مبهم است همان مورد را معوق بگذار. پس از بازخوانی موفق و ثبت نسخه، دستور تازه را فعال و دوباره باز کن. اگر تأیید نشد، اشاره‌گر سالم قبلی را حفظ کن. در صورت وجود اثر جدید، پیش از بازگشت آن را تطبیق بده. از اجرای دو نسخه روی یک صف خودداری کن.

## Upgrade and API notes

Stage only on explicit request. Preserve worker, root, source, catalog and schedule IDs, history, formulas and durable content. At a safe owner boundary, reconcile receipts and pending effects. Reopen legacy content before any conversion. Verify each new artifact and the continuation cursor before switching the active pointer. Roll back to the last verified method only after reconciling intervening effects. Finish open pinned advanced books on their original controller before an explicit upgrade.

Optional JS callers now supply a verified owner for shared actions in next, consolidate and new record registration. Even busy=false alone is inconclusive. The old merge helper previews text only. Use separate private drafts when permitted. Unreadable scheduling evidence returns UNKNOWN. Reuse requires the exact trusted instruction, time zone and compatible capabilities. The original 32 native tests retain their assertions with explicit positive ownership and complete schedule fixtures. The original checkpoint test retains its unversioned shape. Additional tests cover the unsafe inputs these fixtures replace.

Scope legacy records from a verified binding before mixing histories. A 3.0 progress document may lack root_id. Reopen its actual source, owner and parent, then attach the verified scope to an in-memory copy for recovery. Never derive the parent from the new checkpoint alone. If this cannot be verified keep the histories separate. For new partial deliveries include id, page, reason, impact and evidence for each gap and a Boolean true for owner permission. Reconcile historical receipts as recorded.

### PR 5 verification update

Even manual JS callers must now supply nonblank worker and root_id on both sides. Use the [scheduler adapter contract](../native/TOOLS.md) for effective mode, future occurrence and versioned content evidence. Old observations cannot certify automatic work. Explicitly report MONITOR_ONLY and update the same ID only on an authorized automatic request. Preserve a valid scoped private grant. Otherwise private_drafts stays false until the owner opts in through the [upgrade prompt](../prompts/UPGRADE-EN.md).
