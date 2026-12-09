# گزارش یادگیری و خودارزیابی ربات

زمان به‌روزرسانی: 2026-12-09T17:26:11.750820+00:00
معاملات موجود در گزارش‌ها: 900 | معاملات جدید و یکتا: 900
برد جدید: 330 | باخت جدید: 570
بازارها: FUTURES, SPOT
معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.

## الگوهای تاریخی ضعیف

- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 40 معامله، برد 25.0%، باخت 30، میانگین -0.359R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 48 معامله، برد 31.2%، باخت 33، میانگین -0.178R
- `volatility=LOW_VOL` — 150 معامله، برد 32.0%، باخت 102، میانگین -0.162R
- `rsi=50-60` — 205 معامله، برد 30.2%، باخت 143، میانگین -0.156R
- `rsi=60-70` — 184 معامله، برد 32.1%، باخت 125، میانگین -0.154R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 49 معامله، برد 32.7%، باخت 33، میانگین -0.122R
- `market=SPOT` — 376 معامله، برد 32.2%، باخت 255، میانگین -0.096R
- `side=LONG` — 598 معامله، برد 32.4%، باخت 404، میانگین -0.095R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` — 51 معامله، برد 35.3%، باخت 33، میانگین -0.080R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 26 معامله، برد 30.8%، باخت 18، میانگین -0.076R
- `trend=UPTREND` — 413 معامله، برد 33.2%، باخت 276، میانگین -0.063R
- `trend=SIDEWAYS` — 252 معامله، برد 35.3%، باخت 163، میانگین -0.021R

## الگوهای تاریخی موفق

- `rsi=30-40` — 92 معامله، برد 57.6%، میانگین 0.696R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:30-40|volume:NORMAL|news:unknown` — 43 معامله، برد 55.8%، میانگین 0.679R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:30-40|volume:HIGH|news:unknown` — 23 معامله، برد 56.5%، میانگین 0.607R

## فرضیه‌های قابل آزمایش

- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=40, WR=25.0%, avg=-0.359R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=48, WR=31.2%, avg=-0.178R).
- اثر `volatility=LOW_VOL` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=150).
- اثر `rsi=50-60` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=205).
- اثر `rsi=60-70` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=184).
- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=49, WR=32.7%, avg=-0.122R).
- اثر `market=SPOT` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=376).
- اثر `side=LONG` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=598).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=51, WR=35.3%, avg=-0.080R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=26, WR=30.8%, avg=-0.076R).

## سیاست انتخاب نسخه

- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.
- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.
- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.
- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.
- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.
- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.
- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.
- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.
