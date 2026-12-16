"""Numeric Excel management report, with separate currencies and source notes."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


def workbook_bytes(report, budget):
    book = Workbook()
    book.remove(book.active)

    def sheet(name, headers, rows, numeric=()):
        ws = book.create_sheet(name)
        ws.append(headers)
        for row in rows:
            ws.append([float(v) if i in numeric and v is not None else v for i, v in enumerate(row)])
            for cell in ws[ws.max_row]:
                if cell.data_type == "f":
                    cell.data_type = "s"
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="19354A")
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, header in enumerate(headers, 1):
            ws.column_dimensions[get_column_letter(i)].width = min(44, max(18, len(header) + 3))
        for index in numeric:
            for column in ws.iter_cols(min_col=index + 1, max_col=index + 1, min_row=2):
                for cell in column:
                    cell.number_format = "#,##0.00;[Red]-#,##0.00"
        return ws

    sheet("P&L UAH", ["Месяц", "Выручка", "Расходы", "Результат", "Маржа %", "Рентабельность %",
                      "Накопленная выручка", "Накопленные расходы", "Накопленный результат", "Stars"],
          [[m["month"], m["revenue_uah"], m["expenses_total_uah"], m["balance_uah"], m["margin_pct"],
            m["return_on_cost_pct"], m["cumulative_revenue_uah"], m["cumulative_cost_uah"],
            m["cumulative_profit_uah"], m["revenue_stars"]] for m in report["months"]], range(1, 10))
    sheet("Продукты UAH", ["Месяц", "Продукт", "Оплаты", "AI-заказы", "Выручка", "AI",
                          "Распределено", "Учтённая стоимость", "Стоимость на AI-заказ", "Результат", "Маржа %"],
          [[m["month"], p["product"], p["paid_orders"], p["tracked_orders"], p["revenue_uah"],
            p["direct_ai_uah"], p["allocated_expenses_uah"], p["full_tracked_cost_uah"],
            p["full_cost_per_tracked_order_uah"], p["result_after_allocated_expenses_uah"],
            p["margin_after_allocated_expenses_pct"]] for m in report["months"] for p in m["products"]], range(2, 11))
    sheet("План-факт", ["Месяц", "Валюта", "План", "Факт ручной", "Отклонение"],
          [[m["month"], c, v["planned"], v["actual"], v["variance"]]
           for m in budget["months"] for c, v in m["currencies"].items()], range(2, 5))
    sheet("Категории UAH", ["Месяц", "Категория", "Сумма"],
          [[m["month"], k, v] for m in report["months"] for k, v in m["manual_expenses_by_category"].items()], (2,))
    sheet("Методология", ["Параметр", "Описание"], [
        ["Год", report["year"]], ["Охват", report["coverage"]], ["Метод", report["basis"]],
        ["Ограничения", "Stars, USD и EUR отдельно; не налоговая отчётность."],
        ["AI", "Локальная детализация по продуктам может отличаться от счёта организации."],
    ])
    output = BytesIO()
    book.save(output)
    return output.getvalue()
