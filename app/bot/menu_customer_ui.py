"""Customer-facing order completion card; no billing or generation actions."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.bot.portrait_review_ui import look_text


def completed_order_text(menu_id: int, count: int, language="ru") -> str:
    title = look_text(language, "Меню создано — ваш комплект готов", "Ваше меню готове", "Your menu is ready")
    dishes = look_text(language, "Блюд и напитков", "Страв і напоїв", "Dishes and drinks")
    note = look_text(
        language,
        "Ваши материалы сохранены в истории заказов.",
        "Ваші матеріали збережені в історії замовлень.",
        "Your materials are saved in your order history.",
    )
    return f"✦ FOOD PORN · #{menu_id}\n\n✓ {title}\n{dishes}: {count}\n\n{note}"


def completed_order_keyboard(menu_id: int, language="ru", *, kids: bool = False) -> InlineKeyboardMarkup:
    def button(action, ru, uk, en):
        return InlineKeyboardButton(
            text=look_text(language, ru, uk, en),
            callback_data=f"menu:{action}:{menu_id}:",
        )

    rows = [
        [button("download_menu", "📖 Меню PDF", "📖 Меню PDF", "📖 Menu PDF")],
        [button("download_recipes", "🍳 Рецепты", "🍳 Рецепти", "🍳 Recipes"),
         button("shopping_list", "🛒 Покупки", "🛒 Покупки", "🛒 Shopping")],
        [InlineKeyboardButton(
            text=look_text(language, "♡ В избранное", "♡ До обраного", "♡ Save favorite"),
            callback_data=f"studio:favorites:save:{menu_id}",
        ), InlineKeyboardButton(
            text=look_text(language, "✦ Сохранить образы", "✦ Зберегти образи", "✦ Save looks"),
            callback_data=f"studio:looks:save:{menu_id}",
        )],
        [button("recipe_library", "♡ Сохранить рецепты", "♡ Зберегти рецепти", "♡ Save recipes")],
        [button("rate_order", "★ Оценить меню", "★ Оцінити меню", "★ Rate menu")],
        [button("repeat_order", "🔁 Повторить меню", "🔁 Повторити меню", "🔁 Repeat menu")],
        [button("resend", "📦 Получить оба PDF", "📦 Отримати обидва PDF", "📦 Get both PDFs")],
        [InlineKeyboardButton(
            text=look_text(language, "📚 Мои заказы", "📚 Мої замовлення", "📚 My orders"),
            callback_data="home_orders",
        )],
        [InlineKeyboardButton(
            text=look_text(language, "🏠 В начало", "🏠 На початок", "🏠 Home"),
            callback_data="back_to_products",
        )],
    ]
    if kids:
        # A child menu has no personal portraits to save or reuse.
        rows = [[b for b in row if b.callback_data != f"studio:looks:save:{menu_id}"] for row in rows]
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])
