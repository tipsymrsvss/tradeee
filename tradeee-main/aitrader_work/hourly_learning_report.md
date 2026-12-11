# گزارش یادگیری و خودارزیابی ربات

زمان به‌روزرسانی: 2026-12-11T05:50:49.282517+00:00
معاملات موجود در گزارش‌ها: 229 | معاملات جدید و یکتا: 12
برد جدید: 4 | باخت جدید: 8
بازارها: FUTURES, SPOT
معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.

## الگوهای تاریخی ضعیف

- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 23 معامله، برد 17.4%، باخت 19، میانگین -0.637R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` — 26 معامله، برد 15.4%، باخت 22، میانگین -0.571R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 22 معامله، برد 22.7%، باخت 17، میانگین -0.377R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` — 25 معامله، برد 24.0%، باخت 19، میانگین -0.373R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 20 معامله، برد 25.0%، باخت 15، میانگین -0.324R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` — 68 معامله، برد 26.5%، باخت 50، میانگین -0.310R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` — 24 معامله، برد 29.2%، باخت 17، میانگین -0.268R
- `rsi=50-60` — 323 معامله، برد 26.9%، باخت 236، میانگین -0.260R
- `volatility=LOW_VOL` — 291 معامله، برد 28.9%، باخت 207، میانگین -0.258R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 61 معامله، برد 27.9%، باخت 44، میانگین -0.249R
- `rsi=60-70` — 294 معامله، برد 29.6%، باخت 207، میانگین -0.210R
- `market=SPOT` — 553 معامله، برد 30.0%، باخت 387، میانگین -0.192R
- `side=LONG` — 1042 معامله، برد 30.1%، باخت 728، میانگین -0.183R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 43 معامله، برد 30.2%، باخت 30، میانگین -0.182R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 61 معامله، برد 31.1%، باخت 42، میانگین -0.160R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` — 108 معامله، برد 34.3%، باخت 71، میانگین -0.152R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 28 معامله، برد 28.6%، باخت 20، میانگین -0.148R
- `trend=UPTREND` — 725 معامله، برد 31.4%، باخت 497، میانگین -0.146R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 60 معامله، برد 31.7%، باخت 41، میانگین -0.135R
- `rsi=70+` — 421 معامله، برد 32.8%، باخت 283، میانگین -0.113R

## الگوهای تاریخی موفق

- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:30-40|volume:NORMAL|news:unknown` — 75 معامله، برد 57.3%، میانگین 0.768R

## فرضیه‌های قابل آزمایش

- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=17.4%, avg=-0.637R).
- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=26, WR=15.4%, avg=-0.571R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=22, WR=22.7%, avg=-0.377R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=25, WR=24.0%, avg=-0.373R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=20, WR=25.0%, avg=-0.324R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=68, WR=26.5%, avg=-0.310R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=24, WR=29.2%, avg=-0.268R).
- اثر `rsi=50-60` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=323).
- اثر `volatility=LOW_VOL` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=291).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=61, WR=27.9%, avg=-0.249R).

## سیاست انتخاب نسخه

- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.
- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.
- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.
- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.
- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.
- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.
- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.
- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.
