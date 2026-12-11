# گزارش یادگیری و خودارزیابی ربات

زمان به‌روزرسانی: 2026-12-11T01:49:13.194932+00:00
معاملات موجود در گزارش‌ها: 220 | معاملات جدید و یکتا: 10
برد جدید: 5 | باخت جدید: 5
بازارها: FUTURES, SPOT
معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.

## الگوهای تاریخی ضعیف

- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 23 معامله، برد 17.4%، باخت 19، میانگین -0.637R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` — 26 معامله، برد 15.4%، باخت 22، میانگین -0.571R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 22 معامله، برد 22.7%، باخت 17، میانگین -0.377R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` — 25 معامله، برد 24.0%، باخت 19، میانگین -0.373R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` — 68 معامله، برد 26.5%، باخت 50، میانگین -0.310R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` — 24 معامله، برد 29.2%، باخت 17، میانگین -0.268R
- `volatility=LOW_VOL` — 289 معامله، برد 28.7%، باخت 206، میانگین -0.267R
- `rsi=50-60` — 318 معامله، برد 26.7%، باخت 233، میانگین -0.263R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 59 معامله، برد 28.8%، باخت 42، میانگین -0.221R
- `rsi=60-70` — 289 معامله، برد 29.8%، باخت 203، میانگین -0.207R
- `market=SPOT` — 553 معامله، برد 30.0%، باخت 387، میانگین -0.192R
- `side=LONG` — 1030 معامله، برد 30.0%، باخت 721، میانگین -0.186R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 43 معامله، برد 30.2%، باخت 30، میانگین -0.182R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` — 106 معامله، برد 33.0%، باخت 71، میانگین -0.181R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 61 معامله، برد 31.1%، باخت 42، میانگین -0.160R
- `trend=UPTREND` — 718 معامله، برد 31.2%، باخت 494، میانگین -0.150R
- `context=market:FUTURES|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 45 معامله، برد 28.9%، باخت 32، میانگین -0.148R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 28 معامله، برد 28.6%، باخت 20، میانگین -0.148R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 60 معامله، برد 31.7%، باخت 41، میانگین -0.135R
- `rsi=70+` — 419 معامله، برد 32.5%، باخت 283، میانگین -0.121R

## الگوهای تاریخی موفق

- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:30-40|volume:NORMAL|news:unknown` — 75 معامله، برد 57.3%، میانگین 0.768R

## فرضیه‌های قابل آزمایش

- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=17.4%, avg=-0.637R).
- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=26, WR=15.4%, avg=-0.571R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=22, WR=22.7%, avg=-0.377R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=25, WR=24.0%, avg=-0.373R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=68, WR=26.5%, avg=-0.310R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=24, WR=29.2%, avg=-0.268R).
- اثر `volatility=LOW_VOL` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=289).
- اثر `rsi=50-60` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=318).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=59, WR=28.8%, avg=-0.221R).
- اثر `rsi=60-70` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=289).

## سیاست انتخاب نسخه

- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.
- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.
- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.
- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.
- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.
- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.
- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.
- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.
