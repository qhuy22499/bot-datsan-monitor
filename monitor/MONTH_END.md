# Verified month-end range

The official city FAQ 1008892 and sports group guide specify the same day one
calendar month before use, opening at 07:00 JST. They do not resolve missing
corresponding dates 29/30/31. The existing exported ALL_BOOKABLE guard remains.

The hosting adapter may select a declared CUSTOM range ending at the verified
corresponding date. For 2026-11-30, that means 2026-11-30..2026-12-30, 31 days,
434 cells; 2026-12-31 is unverified, not reserved. The policy must still validate.
Every day/cell in that explicit range must pass the normal DOM, UNKNOWN, freshness
and completeness checks. D1 COMPLETE certifies only its recorded window dates;
the runtime reports PARTIAL, range_status COMPLETE, full_bookable_verified false.
It never claims the full ALL_BOOKABLE window was verified. No schema migration.

Notification V2 handles excluded dates as OUT_OF_SCOPE, not lost availability.
In-scope verified changes can notify normally; failed/partial reads cannot commit.
No baseline reset or replay. On non-ambiguous dates the original full scope applies.
Before 07:00 monitoring remains NOT_RUN. Midnight changes invalidate a scan.

Sources checked 2026-12-01:
https://spo.katsushika-web.net/group_guide/
https://www2.city.katsushika.lg.jp/faq/1030281/1008839/1008892.html

Booking collection now emits only fixed phase/error kind and elapsed milliseconds
on exceptions. Historical WEBSITE_OR_READ_ERROR cannot retroactively establish
whether a timeout, website response or browser error caused it. There is still
one login submit per account per run and no automatic retry.
