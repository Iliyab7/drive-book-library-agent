# ابزارهای آمادهٔ بررسی‌شده

نسخهٔ 4.0.1 در دو adapter کوچک، PyMuPDF4LLM را برای استخراج و Playwright و PyMuPDF را برای آزمون فراخوانی می‌کند. Docling و مهارت‌های Workspace و Anthropic منابع اختیاری بررسی‌شده‌اند. کتاب خصوصی را برای نصب یا آزمون به سرویس بیرونی نفرست. نصب فقط در محیط دارای مجوز، یک بار و در فضای جدا انجام شود. نیازها و مجوزها را با قابلیت واقعی Gemini Chat و Gemini CLI اشتباه نگیر. سرویس Chat ممکن است shell، نصب، OAuth یا مرورگر پایدار نداشته باشد.

| نیاز | پروژه و مجوز | کاربرد |
|---|---|---|
| مسیر پیش‌فرض استخراج | [PyMuPDF4LLM](https://github.com/pymupdf/pymupdf4llm)، AGPL یا مجوز تجاری | tools/extract.py با تصویر embedded و page_chunks |
| استخراج جایگزین ساختار، جدول و تصویر | [Docling](https://github.com/docling-project/docling/tree/a9acd09dadbd826fbb309e17e505f3d3822d32cd)، MIT برای کد | تبدیل محلی با تصویر embedded، نگاشت صفحه و JSON |
| Drive و Sheets | [Google Workspace CLI](https://github.com/googleworkspace/cli/tree/a03c82b813732736e64d62910fd98f48b01a40c7)، Apache-2.0 | خواندن و نوشتن محدوده‌ای، انتقال با ID و آپلود خام |
| مرورگر و چاپ | [Playwright](https://github.com/microsoft/playwright)، Apache-2.0 | موتور واقعی Chromium در tools/qa.py |
| تصویر و کنترل PDF | [PyMuPDF](https://pymupdf.readthedocs.io/)، AGPL یا مجوز تجاری | رندر همهٔ صفحات، استخراج و شمارش |
| الگوی مهارت آزمون مرورگر | [Anthropic webapp-testing](https://github.com/anthropics/skills/tree/719bc4d770751e89b8937629f83a2f87bcdef070/skills/webapp-testing)، Apache-2.0 | استفاده از مرورگر موجود و شاهد قابل بازخوانی |

کد این بسته MIT است. کد و مدل این پروژه‌ها در ZIP توزیع نمی‌شوند. مجوز وابستگی و مدل‌های OCR جداگانه بررسی شوند. منابع بالا به commit مشاهده‌شده اشاره دارند و الزام به ارتقای خودکار ایجاد نمی‌کنند.

## استخراج

مسیر آزمایش‌شدهٔ فعلی PyMuPDF4LLM است. در صورت نبود کتابخانه، در محیط جدا نصب کن. ابتدا python tools/extract.py --help و سپس python tools/extract.py SOURCE.pdf PRIVATE_DRAFT. ابزار، source.md با تصاویر درون‌خطی و pages.json با شمارهٔ فیزیکی و هش منبع و قطعات می‌سازد. روی نمونهٔ ساختگی متن و تصویر آزمایش شد. نتیجه پیش‌نویس است، پوشش ادعاشدهٔ parser باید با تصویر منبع تطبیق داده شود. فارسی اسکن‌شده، جدول پیچیده و ترتیب خواندن همهٔ کتاب‌ها در این آزمایش تأیید نشده است. ابزار OCR ممکن است وابستگی اضافه لازم داشته باشد.


[مهارت رسمی Docling](https://github.com/docling-project/docling/blob/a9acd09dadbd826fbb309e17e505f3d3822d32cd/docling/.agents/skills/docling/SKILL.md) و مراجع همراه را فقط در صورت نیاز بخوان. گزینهٔ سبک برای PDF متنی docling-slim با extraهای format-pdf و cli است. نصب مدل‌های محلی و OCR ممکن است حجم زیادی داشته باشد. برای نمونهٔ فرمان ابتدا docling --help را در همان نسخه بخوان. export با image-export-mode=embedded و خروجی md و json مناسب است. در آزمون محلی docling-slim 2.159.2 با format-pdf و cli، ابتدا packaging و سپس torch مفقود بود و تبدیل native موفق نشد. بنابراین این مسیر فعلاً توصیهٔ اجباری نیست. نصب کامل مدل‌ها را صرفاً برای شروع تولید تحمیل نکن. گزینهٔ جایگزین ابزار PDF موجود یا PyMuPDF4LLM با embed_images و page_chunks است، مشروط به آزمون همان نسخه. استخراج فارسی اسکن‌شده و جدول پیچیده نیازمند مقایسهٔ تصویری است. خطاهای استخراج را با حذف محتوا پنهان نکن.

## Google Workspace

از رابط متصل موجود استفاده کن. اگر فاقد ویرایش محدوده است و shell و OAuth مجاز داری، [مهارت Sheets](https://github.com/googleworkspace/cli/blob/a03c82b813732736e64d62910fd98f48b01a40c7/skills/gws-sheets/SKILL.md) و gws-shared را بخوان. gws schema sheets.spreadsheets.values.batchUpdate قرارداد نسخهٔ نصب‌شده را نشان می‌دهد. برای متن خارجی valueInputOption=RAW و برای فرمول مورد تأیید USER_ENTERED لازم است. فقط محدودهٔ لازم را بخوان و بنویس و سپس readback کن. احراز هویت اولیه باید در حساب مجاز انجام شود. مجوز جاری مالک برای عملیات عادی کافی است و نیازی به تأیید هر سلول نیست. فقدان این دسترسی را با حذف تاریخچه جبران نکن.

## آزمون HTML

tools/qa.py با کتابخانه‌های نصب‌شدهٔ playwright و pymupdf اجرا می‌شود. ابتدا --help. اگر نصب نیست، محیط جدا بساز و نسخه‌های نصب‌شده را در گزارش نگه دار. مرورگر واقعی از --browser یا CHROMIUM_EXECUTABLE_PATH، سپس Chromium سیستم یا مرورگر رسمی Playwright کشف می‌شود. نصب مرورگر Playwright فقط اگر لازم است. نیازی به --no-sandbox یا غیرفعال‌کردن امنیت نیست.

ابزار، HTML را با set_content در محیط offline و بدون JavaScript اجرا می‌کند. فونت، تصاویر، پیوندها، سرریز در 360/390/768/1280، اطلاعات مدیریتی رایج، چاپ A4 و تصویر همهٔ صفحات را بررسی می‌کند. report.json به هش HTML، PDF منبع و چاپ متصل است. این یک adapter کوچک برای ابزارهای آماده است. خروجی فنی، صحت ترجمه یا اصالت نقش مستقل را اثبات نمی‌کند.

MarkItDown و BabelDOC هم ارزیابی شدند. استخراج عمومی Markdown یا تولید PDF دوزبانه به‌تنهایی قرارداد چهار فایل و بررسی مستقل فارسی ما را پوشش نمی‌دهد. فعلاً backend ترجمهٔ تازه یا سرویس ابری اجباری اضافه نشده است.

گزارش QA پیوندها را از DOM و فایل هم‌پوشه بررسی می‌کند. کلیک و رفتار PDF viewer را تأیید نمی‌کند. تصویر هر viewport و همهٔ صفحات چاپ ثبت می‌شود. هشدار متنی احتمالی باید با محتوای واقعی سنجیده شود.
