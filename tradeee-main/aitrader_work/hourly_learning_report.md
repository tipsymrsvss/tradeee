# گزارش یادگیری و خودارزیابی ربات

زمان به‌روزرسانی: 2026-12-09T20:34:12.311395+00:00
معاملات موجود در گزارش‌ها: 817 | معاملات جدید و یکتا: 29
برد جدید: 9 | باخت جدید: 20
بازارها: FUTURES, SPOT
معاملات ردشده توسط محدودیت پرتفوی از آمار یادگیری حذف شدند.

## الگوهای تاریخی ضعیف

- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 23 معامله، برد 17.4%، باخت 19، میانگین -0.637R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` — 24 معامله، برد 16.7%، باخت 20، میانگین -0.524R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` — 22 معامله، برد 27.3%، باخت 16، میانگین -0.349R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 51 معامله، برد 25.5%، باخت 38، میانگین -0.324R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 20 معامله، برد 25.0%، باخت 15، میانگین -0.303R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` — 57 معامله، برد 26.3%، باخت 42، میانگین -0.274R
- `volatility=LOW_VOL` — 235 معامله، برد 28.5%، باخت 168، میانگین -0.271R
- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` — 21 معامله، برد 28.6%، باخت 15، میانگین -0.235R
- `rsi=50-60` — 281 معامله، برد 28.1%، باخت 202، میانگین -0.230R
- `rsi=60-70` — 260 معامله، برد 29.6%، باخت 183، میانگین -0.222R
- `market=SPOT` — 533 معامله، برد 30.4%، باخت 371، میانگین -0.176R
- `side=LONG` — 872 معامله، برد 30.5%، باخت 606، میانگین -0.170R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:HIGH|news:unknown` — 42 معامله، برد 31.0%، باخت 29، میانگین -0.161R
- `context=market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 61 معامله، برد 31.1%، باخت 42، میانگین -0.160R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 28 معامله، برد 28.6%، باخت 20، میانگین -0.148R
- `context=market:FUTURES|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` — 41 معامله، برد 29.3%، باخت 29، میانگین -0.142R
- `context=market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` — 60 معامله، برد 31.7%، باخت 41، میانگین -0.135R
- `trend=UPTREND` — 600 معامله، برد 31.7%، باخت 410، میانگین -0.127R
- `context=market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:NORMAL|news:unknown` — 79 معامله، برد 34.2%، باخت 52، میانگین -0.124R
- `trend=SIDEWAYS` — 369 معامله، برد 32.8%، باخت 248، میانگین -0.110R

## الگوهای تاریخی موفق

- `context=market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:30-40|volume:NORMAL|news:unknown` — 66 معامله، برد 59.1%، میانگین 0.809R

## فرضیه‌های قابل آزمایش

- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:LOW_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=23, WR=17.4%, avg=-0.637R).
- در شرایط `market:SPOT|side:LONG|trend:SIDEWAYS|volatility:NORMAL_VOL|rsi:50-60|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=24, WR=16.7%, avg=-0.524R).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:LOW_VOL|rsi:<30|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=22, WR=27.3%, avg=-0.349R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:60-70|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=51, WR=25.5%, avg=-0.324R).
- در شرایط `market:FUTURES|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:50-60|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=20, WR=25.0%, avg=-0.303R).
- در شرایط `market:SPOT|side:LONG|trend:UPTREND|volatility:NORMAL_VOL|rsi:70+|volume:HIGH|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=57, WR=26.3%, avg=-0.274R).
- اثر `volatility=LOW_VOL` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=235).
- در شرایط `market:FUTURES|side:SHORT|trend:DOWNTREND|volatility:NORMAL_VOL|rsi:40-50|volume:NORMAL|news:unknown` ورودها فعلاً ضعیف‌اند؛ یک نسخه آزمایشی با فیلتر/امتیاز کمتر برای این وضعیت بساز و خارج از نمونه تست کن (n=21, WR=28.6%, avg=-0.235R).
- اثر `rsi=50-60` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=281).
- اثر `rsi=60-70` را در یک نسخه آزمایشی جداگانه بررسی کن؛ فعلاً به‌تنهایی قانون قطعی حذف سیگنال نیست (n=260).

## سیاست انتخاب نسخه

- این حافظه از معاملات یکتا ساخته می‌شود؛ اجرای دوباره همان بک‌تست، نمونه را دوباره نمی‌شمارد.
- آمار بر اساس بازار (Spot/Futures)، جهت، رژیم روند، نوسان، RSI، حجم و در صورت وجود برچسب خبر تفکیک می‌شود.
- یادگیری اثر اخبار فقط وقتی معتبر است که گزارش معامله شامل news_sentiment_band و نتیجه واقعی همان معامله باشد؛ داده خبری بدون نتیجه معامله، یادگیری سود/زیان نیست.
- الگوهای تاریخی فرضیه‌اند، نه اثبات علت و معلول.
- هیچ فیلتر یا پارامتری صرفاً بر اساس همین پنجره ۳۰ روزه خودکار فعال نمی‌شود.
- نسخه پیشنهادی باید روی بازه زمانی بعدی/داده خارج از نمونه و با کارمزد و لغزش مقایسه شود.
- معیار انتخاب: بازده خالص، Profit Factor، افت سرمایه، میانگین R و تعداد نمونه؛ نه فقط درصد برد.
- اگر آزمون مستقل بهتر نبود، نسخه قبلی حفظ می‌شود.
