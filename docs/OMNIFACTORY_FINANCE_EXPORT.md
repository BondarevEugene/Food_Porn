# Отчёт Mini CRM для OmniFactory

Endpoint `GET /internal/omni/v1/finance?period=month&year=2026&index=12`
работает в том же FastAPI-сервисе, что и Mini CRM. Без
`OMNI_ADMIN_FINANCE_READ_KEY` (отдельный секрет из 64 строчных hex-символов)
он выключен. Это не токен бота и не пароль Mini CRM.

OmniFactory подписывает точный путь и канонический запрос: HMAC-SHA256
по ASCII-строке `<unix timestamp>.GET.<path and query>` с ASCII-ключом.
Передаются `X-Omni-Timestamp` и `X-Omni-Signature` (hex). Допустимое
отклонение часов 60 секунд. Используйте только HTTPS. У запроса нет
write-методов; он не синхронизирует баланс OpenAI и не выполняет платежи.

Финансовые числа читаются из тех же расчётов, что и в Mini CRM.
Месяц / квартал / полугодие / год: `month|quarter|half|year`, год
`2000..2100`, индексы соответственно `1..12|1..4|1..2|1`. Отчёт
версионирован и содержит только итоговые таблицы. Calendar учитывает
оплаты меню и подарков; проверенные UAH-оплаты Little Legend входят в
рентабельность, за исключением закрытых исторических отчётов с другим
покрытием. У Ledger валюта не зафиксирована. Суммы разных валют не
складываются, OpenAI Balance относится к организации провайдера.

Журналы расходов и Ledger передаются агрегированно. Контакты клиентов,
описания и причины расходов, ссылки на платежи, логины и секреты не
покидают Mini CRM. Недоступные секции и чрезмерно большие таблицы
помечаются явно. Сам источник не сохраняет копии отчёта.

## Налоговая сводка

Таблица «Налоговая сводка по месяцам» приходит в том же подписанном отчёте, отдельно для каждого источника.
Фильтр показывает один месяц или соответствующие месяцы квартала, полугодия и года.
Источником истины остаётся «Налоговый калькулятор» Mini CRM. OmniFactory не сохраняет копии журнала,
не меняет ставки и не пересчитывает налог. Сторно отражается при следующем чтении.
В API попадают только месячные агрегаты. Нет дат отдельных платежей, примечаний, квитанций или идентификаторов.
Один платёж общего ФОП нельзя записывать в несколько источников. Сквозного итогового реестра ФОП в OmniFactory нет.
Если выгрузка недоступна, таблица показывает ошибку вместо подстановки нулей.

### Order economics evidence
The separate GET `/internal/omni/v1/order-economics?from_day=YYYY-MM-DD&through_day=YYYY-MM-DD`
uses the same HMAC key and signed exact canonical target. Calendar dates are
Kyiv order creation dates; actual payment and AI evidence may be later than the
selected period. Maximum 90 days, 500 orders and 20,000 linked operations/jobs;
oversized queries fail rather than silently truncate. Menu, legacy collage,
new gift purchase (collage/video/bundle) and Little Legend digital quotes
have separate namespaces. Internal artwork orders created by fulfilled
bundles are never counted as a second purchase. Only a confirmed matching
live WayForPay charge or unique dated Telegram Stars receipt contributes
gross receipts; sandbox/VIP and mismatches are not paid sales.
AI cost log joins use product+order+owner, excluding duplicate request IDs
and separate video voice operations. Little Legend matches writer jobs and
confirmed USD receipts by job+story+owner. Missing costs/retries are null,
no amounts are fabricated and no actual provider project charges are
allocated to orders. Estimated local UAH can use a fallback conversion.
Fee metadata is not covered by the existing signature, so no net revenue
or actual fee is asserted. No raw identifiers, customer fields, payment
references or payloads are returned. Order references are HMAC pseudonyms
and change if the signing key is rotated.

### Quality evidence
GET `/internal/omni/v1/order-quality` uses the same signed canonical date
query and bounded order cohort as order economics. Payment matching is shared
with the economics endpoint. Registration counts are new Customer records
created in the window; matched order owners counted once, with paid/delivered
subsets. Orders and people are deliberately distinct. The private bot middleware
records only Kyiv day, allowlisted start/product-click event, and aggregate
count; no identifiers are persisted. Signals are best-effort lower bounds
from deployment, not unique users or proof of conversion. Database telemetry
errors do not stop the bot.

Menu readiness is recorded booklet+recipe artifacts (not existence/hash).
Delivery evidence is exact verified WayForPay delivery timestamp or CRM
confirmed resend. Gift delivery requires the delivered checkpoint and all
requested components sent; mutable updated_at isn't a duration measurement.
Little Legend uses the matching paid-fulfillment quote, positive Telegram
message acknowledgment and delivered_at; other delivery paths without the
durable proof remain unknown. Legacy collage delivery remains unverified.
Only actual payment-to-confirmed-send timestamps are measured. Retry
counts are recorded manual CRM retry actions or extra fulfillment lease
claims, not retries of every API call. No raw identifiers, files, messages,
customer or provider reference data leave the source. All queries read-only.
