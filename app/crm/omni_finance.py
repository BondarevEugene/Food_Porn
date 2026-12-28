"""Read-only, service-authenticated export of the Mini CRM financial reports."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import String, cast, func, inspect, literal, select

from app.crm import (
    expense_policy,
    finance_periods,
    finance_plans,
    openai_balance,
    profitability,
    service,
    tax_calculator,
)
from app.crm.models import Expense
from app.database.models import AppSetting
from app.database.session import async_session_maker
from src.billing.models import Account, Transaction

PATH = "/internal/omni/v1/finance"
TAX_TABLE_TITLE = "Налоговая сводка по месяцам"
KEY = re.compile(r"[0-9a-f]{64}")
STAMP = re.compile(r"[0-9]{10}")
PRODUCTS = {
    "menu": "Меню для любимого", "gift": "Карта желаний", "little_legend": "Little Legend",
    "unallocated": "Не распределено", "all": "Общие",
}
AI_SOURCES = {"openai_actual": "Списания выделенного проекта OpenAI", "local_estimate": "Локальная оценка"}
CURRENCIES = {"UAH", "USD", "EUR"}
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
router = APIRouter(include_in_schema=False)


def verify(request: Request, canonical: str, *, path: str = PATH) -> None:
    secret = os.getenv("OMNI_ADMIN_FINANCE_READ_KEY", "")
    if not KEY.fullmatch(secret):
        raise HTTPException(503, "Финансовый источник не подключён", headers=HEADERS)
    stamp = request.headers.get("X-Omni-Timestamp", "")
    signature = request.headers.get("X-Omni-Signature", "")
    if (not STAMP.fullmatch(stamp) or not KEY.fullmatch(signature)
            or abs(int(time.time()) - int(stamp)) > 60
            or request.scope["query_string"] != canonical.encode("ascii")):
        raise HTTPException(403, "Доступ запрещён", headers=HEADERS)
    expected = hmac.new(secret.encode("ascii"), f"{stamp}.GET.{path}?{canonical}".encode("ascii"), hashlib.sha256)
    if not hmac.compare_digest(expected.hexdigest(), signature):
        raise HTTPException(403, "Доступ запрещён", headers=HEADERS)


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, float):
        return format(value, ".2f")
    return str(value)


def product(key):
    return PRODUCTS.get(key, "Прочие AI-операции")


def category(key):
    if label := expense_policy.DEFAULT_CATEGORIES.get(key):
        return label
    return "Пользовательская категория" if re.fullmatch(r"[a-z0-9_]{1,30}", key or "") else "Прочее"


def table(title, columns, rows=(), note=""):
    rows = [[cell(value) for value in row] for row in rows]
    if len(rows) > 120:
        note = f"Отчёт содержит {len(rows)} строк. Полная детализация доступна в Mini CRM."
        rows = []
    elif any(len(value) > 150 for row in rows for value in row):
        note = "Отчёт содержит слишком длинные поля. Полная детализация доступна в Mini CRM."
        rows = []
    return {"title": title, "columns": list(columns), "rows": rows, **({"note": note} if note else {})}


def metrics(title, rows, note=""):
    return table(title, ("Показатель", "Значение", "Единица"), rows, note)


def currency_rows(expenses):
    return (("Ручные расходы", amount, currency) for currency, amount in sorted(expenses.items())
            if currency in CURRENCIES)


PROJECT_COST_LABELS = {
    "unconfigured": "Проект не подтверждён как выделенный",
    "unavailable": "Нет проверенного импорта за период",
    "partial": "Частичное покрытие периода",
    "complete": "Весь период покрыт импортом",
}


def project_cost_rows(cost):
    if not cost:
        return ()
    return (
        ("Списания проекта OpenAI", cost["amount_usd"], "USD"),
        ("Покрытие OpenAI Costs", PROJECT_COST_LABELS[cost["state"]], ""),
        ("Данные от (UTC)", cost["from_utc"], "Дата"),
        ("Данные до (UTC, не включая)", cost["through_utc"], "Дата"),
    )


def calendar_tables(r):
    return [
        metrics("Календарная сводка", [
            ("Начало периода UTC", r["start"], "Дата"), ("Конец, не включая UTC", r["end_exclusive"], "Дата"),
            ("Выручка", r["revenue_uah"], "UAH"), ("Поступления Stars", r["revenue_stars"], "Stars"),
            ("AI-расходы", r["ai_cost_uah"], "UAH"), ("Источник AI-расходов", AI_SOURCES[r["ai_cost_source"]], ""),
            ("Расходы всего", r["expenses_total_uah"], "UAH"), ("Финансовый результат", r["balance_uah"], "UAH"),
            *currency_rows(r["expenses"]),
        ], "Календарь учитывает оплаты меню и карты желаний. Little Legend включён в отчёт о рентабельности."),
        table("Календарная выручка по продуктам", ("Продукт", "Выручка UAH"),
              ((product(key), amount) for key, amount in sorted(r["revenue_by_product"].items()) if key in PRODUCTS)),
        metrics("Списания выделенного проекта OpenAI за период", project_cost_rows(r.get("openai_project_cost")),
                "Фактические данные Costs только за покрытый интервал. При частичном покрытии "
                "в итог входит локальная оценка; суммы не складываются."),
    ]


def rolling_tables(r):
    ai = r["ai_costs"]
    return [metrics("Сводка и AI-расходы за 30 дней", [
        ("Выручка", r["revenue_uah"], "UAH"), ("Поступления Stars", r["revenue_stars"], "Stars"),
        ("Расходы всего", r["expenses_total_uah"], "UAH"), ("Финансовый результат", r["balance_uah"], "UAH"),
        ("AI-операции", ai["operations"], "шт."), ("AI, локальная оценка", ai["estimated_usd"], "USD"),
        ("AI, локальная оценка", ai["estimated_uah"], "UAH"), *project_cost_rows(ai.get("project_cost")),
        ("AI, учтено в расходах", ai["effective_uah"], "UAH"),
        ("Источник AI-расходов", AI_SOURCES[ai["source"]], ""), *currency_rows(r["expenses"]),
    ])]


def profitability_tables(r):
    months = r["months"]
    totals = r["totals"]
    product_fields = ("paid_orders", "tracked_orders", "revenue_uah", "direct_ai_uah", "allocated_expenses_uah",
                      "full_tracked_cost_uah", "full_cost_per_tracked_order_uah", "result_after_allocated_expenses_uah",
                      "margin_after_allocated_expenses_pct", "ai_per_tracked_order_uah", "contribution_uah",
                      "contribution_margin_pct")
    month_fields = ("revenue_uah", "expenses_total_uah", "balance_uah", "margin_pct", "return_on_cost_pct",
                    "cumulative_revenue_uah", "cumulative_cost_uah", "cumulative_profit_uah",
                    "cumulative_margin_pct", "revenue_stars", "unallocated_expenses_uah",
                    "local_direct_ai_uah", "closed_at")
    return [
        metrics("Финансовый результат за выбранный год", [
            ("Выручка", totals["revenue"], "UAH"), ("Расходы", totals["cost"], "UAH"),
            ("Результат", totals["profit"], "UAH"), ("Маржа", r["margin_pct"], "%"),
            ("Рентабельность", r["return_on_cost_pct"], "%"),
        ], "Включены верифицированные оплаты Little Legend в UAH. Закрытые месяцы сохраняют исходный состав данных."),
        table("Помесячный финансовый результат",
              ("Месяц", "Выручка UAH", "Расходы UAH", "Результат UAH", "Маржа %", "Рентабельность %",
               "Выручка накоп. UAH", "Расходы накоп. UAH", "Результат накоп. UAH", "Маржа накоп. %", "Stars",
               "Нераспределённые расходы UAH", "Прямой AI UAH", "Закрыт (UTC)"),
              ((m["month"], *(m.get(f) for f in month_fields)) for m in months)),
        table("Рентабельность продуктов",
              ("Месяц", "Продукт", "Оплаты", "Заказы с AI-учётом", "Выручка UAH", "Прямой AI UAH",
               "Распределённые расходы UAH", "Полная стоимость UAH", "Стоимость заказа UAH",
               "Результат после расходов UAH", "Маржа после расходов %", "AI на заказ UAH",
               "Маржинальный доход UAH", "Маржинальный доход %"),
              ((m["month"], product(p["product"]), *(p.get(f) for f in product_fields))
               for m in months for p in m.get("products", []))),
        table("Ручные расходы по категориям", ("Месяц", "Категория", "Сумма UAH"),
              ((m["month"], category(key), value) for m in months
               for key, value in sorted(m.get("manual_expenses_by_category", {}).items()))),
    ]


def budget_tables(r):
    plan = defaultdict(lambda: [0, Decimal(0)])
    for entry in r["plans"]:
        repeat = entry["repeat"]
        if entry["currency"] not in CURRENCIES or repeat not in {"once", "monthly", "quarterly", "yearly"}:
            continue
        key = (category(entry.get("category")), entry["currency"], repeat, "Активна" if entry["active"] else "Отключена")
        plan[key][0] += 1
        plan[key][1] += Decimal(entry["amount"])
    return [
        table("Бюджет: план и факт", ("Месяц", "Валюта", "План", "Факт", "Отклонение"),
              ((m["month"], currency, row["planned"], row["actual"], row["variance"])
               for m in r["months"] for currency, row in m["currencies"].items() if currency in CURRENCIES),
              "План и факт по ручным расходам; AI учитывается отдельно."),
        table("Регулярные статьи", ("Категория", "Валюта", "Повтор", "Статус", "Статей", "Сумма"),
              ((*keys, *values) for keys, values in sorted(plan.items())), "Без произвольных названий статей."),
    ]


def scenario_tables(r):
    fields = ("price", "variable_cost", "fixed_cost", "contribution", "orders", "revenue")
    return [table("Точка безубыточности",
                  ("Продукт", "Цена UAH", "Переменные UAH", "Постоянные UAH", "Вклад UAH", "Продаж", "Выручка UAH"),
                  ((product(key), *(r.get(key, {}).get(field) for field in fields)) for key in expense_policy.PRODUCTS),
                  "Месячная модель. Прочерк означает, что сценарий не настроен или точка недостижима.")]


def lifetime_tables(r):
    totals = r["totals"]
    return [
        metrics("Итог за всё время", (("Выручка", totals["revenue"], "UAH"), ("Расходы", totals["cost"], "UAH"),
                ("Результат", totals["profit"], "UAH"), ("Маржа", r["margin_pct"], "%"),
                ("Рентабельность", r["return_on_cost_pct"], "%"))),
        table("Финансы по годам",
              ("Год", "Выручка UAH", "Расходы UAH", "Результат UAH", "Накоп. результат UAH", "Маржа %"),
              ((y["year"], y["revenue"], y["cost"], y["profit"], y["cumulative_profit"], y["margin_pct"])
               for y in r["years"])),
    ]


def balance_tables(r):
    statuses = {
        "normal": "Норма", "warning": "Предупреждение", "critical": "Критический остаток", "unconfigured": "Не настроен",
    }
    config = r["config"]
    return [
        metrics("Баланс OpenAI", (
            ("Состояние", statuses.get(r["status"], "—"), ""), ("Расчётный остаток", r["estimated_usd"], "USD"),
            ("Сегодня UTC", r["today_usd"], "USD"), ("За 7 дней", r["seven_day_usd"], "USD"),
            ("За 30 дней", r["thirty_day_usd"], "USD"),
            ("В среднем за день, 30 дней", r["thirty_day_usd"] / 30, "USD"),
            ("Среднее последних 7 полных дней", r["average_completed_7d_usd"], "USD"),
            ("Расход с контрольной даты", r["spent_since_anchor"], "USD"),
            ("Контрольный остаток", config.get("balance"), "USD"), ("Контрольная дата", config.get("date"), "Дата UTC"),
            ("Предупреждение", r["warning"], "USD"), ("Критический порог", r["critical"], "USD"),
            ("Дней до нуля", r["days_to_zero"], "дн."), ("Дней до порога", r["days_to_critical"], "дн."),
            ("Последняя сверка", r["last_sync"], "UTC"), ("Импорт настроен", "Да" if r["configured"] else "Нет", ""),
        ), "Импорт ограничен проектом; остаток организации не рассчитывается."
           if r["scope"] == "project" else "Оценка по организации OpenAI. Не складывать показатели между ботами."),
        table("Списания OpenAI за 30 дней", ("Дата UTC", "Сумма USD"), ((d["date"], d["usd"]) for d in r["daily"])),
        table("Типы списаний OpenAI", ("Тип", "Сумма USD"),
              ((k, v) for k, v in sorted(r["line_items"].items()) if re.fullmatch(r"[A-Za-z0-9 ._:/-]{1,100}", k))),
        table("Проекты OpenAI", ("Группа проекта", "Сумма USD"),
              ((f"Проект {i}", amount) for i, (_, amount) in enumerate(sorted(r["projects"].items()), 1)),
              "Идентификаторы проектов не передаются."),
    ]


async def expenses_tables(session, begin, end):
    result = await session.execute(
        select(Expense.category, Expense.currency, Expense.voided, Expense.amount, AppSetting.value)
        .outerjoin(AppSetting, AppSetting.key == literal("finance:expense:") + cast(Expense.id, String))
        .where(Expense.occurred_on >= begin.date(), Expense.occurred_on < end.date())
    )
    rows = defaultdict(lambda: [0, Decimal(0)])
    for code, currency, voided, amount, raw_metadata in result:
        if currency not in CURRENCIES:
            continue
        meta = json.loads(raw_metadata) if raw_metadata else {}
        key = (product(meta.get("product", "all")), category(code), currency, "Аннулирован" if voided else "Учтён")
        rows[key][0] += 1
        rows[key][1] += amount
    return [table("Журнал расходов за выбранный период", ("Продукт", "Категория", "Валюта", "Статус", "Операций", "Сумма"),
                  ((*keys, count, service.money(amount)) for keys, (count, amount) in sorted(rows.items())),
                  "Операции сгруппированы. Описания, причины и идентификаторы не передаются.")]


async def ledger_tables(session):
    connection = await session.connection()
    available = await connection.run_sync(lambda conn: all(
        inspect(conn).has_table(name) for name in ("accounts", "transactions")
    ))
    if not available:
        return [metrics("Ledger", (), "Журнал внутреннего баланса не подключён.")]
    balance, held = (await session.execute(select(func.sum(Account.available_balance), func.sum(Account.held_balance)))).one()
    operations = (await session.execute(select(
        Transaction.type, func.count(), func.sum(Transaction.amount),
    ).group_by(Transaction.type))).all()
    names = {"deposit": "Пополнение", "hold": "Резерв", "commit": "Списание", "refund": "Возврат"}
    return [
        metrics("Ledger: внутренний баланс", (("Доступно", balance or 0, "мин. ед."),
                ("Удержано", held or 0, "мин. ед.")), "В модели Ledger валюта не зафиксирована."),
        table("Ledger: операции за всё время", ("Вид операции", "Количество", "Сумма, мин. ед."),
              ((names.get(kind.value, "Другая операция"), count, amount) for kind, count, amount in operations),
              "Только агрегаты; клиенты, ссылки и описания не передаются."),
    ]


def tax_tables(report, begin, end):
    rows = []
    for row in report["months"]:
        month = datetime(report["year"], row["month"], 1, tzinfo=UTC)
        if begin <= month < end:
            rows.append((
                month.strftime("%Y-%m"), row["cash_uah"], row["stars_excluded"], row["rate_pct"],
                row["estimated_uah"], row["paid_uah"], row["remaining_uah"], row["overpaid_uah"],
            ))
    return [table(
        TAX_TABLE_TITLE,
        ("Месяц", "Поступления, грн", "Stars вне базы", "Ставка, %", "Расчёт, грн",
         "Уплачено, грн", "Осталось, грн", "Переплата, грн"),
        rows,
        "Данные этого Mini CRM, не декларация. Stars и поступления без даты не входят в расчёт. "
        "Общую оплату одного ФОП не дублируйте и не суммируйте между ботами.",
    )]


async def load_section(title, loader, format_response):
    try:
        async with async_session_maker() as session:
            return format_response(await loader(session))
    except Exception:
        return [metrics(title, (), "Не удалось получить этот раздел из Mini CRM. Данные не подменены нулями.")]


@router.get(PATH)
async def export_finance(
    request: Request, period: Literal["month", "quarter", "half", "year"],
    year: Annotated[int, Query(ge=2000, le=2100)], index: Annotated[int, Query(ge=1, le=12)],
):
    verify(request, f"period={period}&year={year}&index={index}")
    try:
        begin, end = service.calendar_bounds(period, year, index)
    except ValueError:
        raise HTTPException(422, "Неверный индекс периода", headers=HEADERS) from None
    try:
        async with async_session_maker() as session:
            tables = calendar_tables(await service.calendar_finance(session, period, year, index))
    except Exception:
        raise HTTPException(503, "Не удалось получить календарную сводку Mini CRM", headers=HEADERS) from None

    async def configured_scenarios(session):
        return finance_periods.scenario_report(await finance_periods.scenarios(session))

    synchronizer = getattr(request.app.state, "openai_cost_sync", None)
    for title, load, format_response in (
        ("Сводка и AI-расходы за 30 дней", service.dashboard, rolling_tables),
        (TAX_TABLE_TITLE, lambda s: tax_calculator.year_report(s, year, include_payments=False),
         lambda report: tax_tables(report, begin, end)),
        ("Рентабельность", lambda s: profitability.monthly_profitability(s, year), profitability_tables),
        ("Бюджет", lambda s: finance_plans.budget_report(s, year), budget_tables),
        ("Безубыточность", configured_scenarios, scenario_tables),
        ("Итог за всё время", profitability.lifetime_profitability, lifetime_tables),
        ("Баланс OpenAI", lambda s: openai_balance.balance_report(s, synchronizer), balance_tables),
        ("Журнал расходов", lambda s: expenses_tables(s, begin, end), lambda value: value),
        ("Ledger", ledger_tables, lambda value: value),
    ):
        tables.extend(await load_section(title, load, format_response))
    payload = {
        "version": 1, "bot_key": "food_porn", "generated_at": datetime.now(UTC).isoformat(),
        "period": {"kind": period, "year": year, "index": index}, "tables": tables,
    }
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > 200_000:
        raise HTTPException(503, "Объём отчёта превышает лимит; полная версия доступна в Mini CRM", headers=HEADERS)
    return Response(data, media_type="application/json", headers=HEADERS)
