# گزارش یادگیری و خودارزیابی ربات

زمان به‌روزرسانی: 2026-12-12T11:15:21.246569+00:00
معاملات موجود در گزارش‌ها: 236 | معاملات جدید و یکتا: 7
برد جدید: 2 | باخت جدید: 5
بازارها: FUTURES, SPOT
معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.

## الگوهای تاریخی ضعیف

- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 23 معامله، برد 17.4%، باخت 19، میانگین -0.637R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` — 26 معامله، برد 15.4%، باخت 22، میانگین -0.571R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 23 معامله، برد 21.7%، باخت 18، میانگین -0.407R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` — 26 معامله، برد 23.1%، باخت 20، میانگین -0.400R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` — 68 معامله، برد 26.5%، باخت 50، میانگین -0.310R
- `news=neutral` — 22 معامله، برد 22.7%، باخت 17، میانگین -0.301R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 23 معامله، برد 26.1%، باخت 17، میانگین -0.269R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 62 معامله، برد 27.4%، باخت 45، میانگین -0.261R
- `rsi=50-60` — 333 معامله، برد 27.3%، باخت 242، میانگین -0.251R
- `volatility=LOW_VOL` — 307 معامله، برد 29.0%، باخت 218، میانگین -0.245R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` — 26 معامله، برد 30.8%، باخت 18، میانگین -0.197R
- `rsi=60-70` — 303 معامله، برد 30.0%، باخت 212، میانگین -0.196R
- `market=SPOT` — 553 معامله، برد 30.0%، باخت 387، میانگین -0.192R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 43 معامله، برد 30.2%، باخت 30، میانگین -0.182R
- `side=LONG` — 1076 معامله، برد 30.2%، باخت 751، میانگین -0.181R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 61 معامله، برد 31.1%، باخت 42، میانگین -0.160R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` — 114 معامله، برد 34.2%، باخت 75، میانگین -0.155R
- `trend=UPTREND` — 751 معامله، برد 31.2%، باخت 517، میانگین -0.154R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 28 معامله، برد 28.6%، باخت 20، میانگین -0.148R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 60 معامله، برد 31.7%، باخت 41، میانگین -0.135R

## الگوهای تاریخی موفق

- هنوز نمونه کافی برای اعلام الگوی موفق وجود ندارد.

## فرضیه‌های قابل آزمایش

- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=17.4%, avg=-0.637R).
- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=26, WR=15.4%, avg=-0.571R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=21.7%, avg=-0.407R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=26, WR=23.1%, avg=-0.400R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=68, WR=26.5%, avg=-0.310R).
- اثر `news=neutral` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=22).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=26.1%, avg=-0.269R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=62, WR=27.4%, avg=-0.261R).
- اثر `rsi=50-60` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=333).
- اثر `volatility=LOW_VOL` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=307).

## سیاست انتخاب نسخه

- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.
- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.
- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.
- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.
- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.
- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.
- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.
- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.
