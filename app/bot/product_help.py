"""Localized customer guide. Images are bundled demos, never customer orders."""

from pathlib import Path

ASSETS = Path(__file__).with_name("help_assets")

INDEX = (
    "📖 <b>Як це працює</b>\n\n"
    "🍽 <b>Меню</b> — страви й рецепти\n"
    "🎁 <b>Подарунок</b> — колаж або відеоісторія\n\n"
    "Натисніть кнопку нижче, щоб побачити приклад і кроки.",
    "📖 <b>Как это работает</b>\n\n"
    "🍽 <b>Меню</b> — блюда и рецепты\n"
    "🎁 <b>Подарок</b> — коллаж или видеоистория\n\n"
    "Нажмите кнопку ниже, чтобы увидеть пример и шаги.",
    "📖 <b>How it works</b>\n\n"
    "🍽 <b>Menu</b>: dishes and recipes\n"
    "🎁 <b>Gift</b>: collage or video story\n\n"
    "Tap a button below for an example and the steps.",
)

MENU = (
    "🍽 <b>Подарункове меню</b>\n\n"
    "<b>Як замовити</b>\n"
    "1. «Створити меню» → «Сніданки» або «Вечері».\n"
    "2. Оберіть настрій і колір: світлий, темний або кольоровий.\n"
    "3. Додайте страви й напої. Приклад: шакшука, тост, кава.\n"
    "4. Завантажте два фото: для обкладинки й розвороту.\n"
    "5. «Перевірити замовлення» → формат: A3 для друкарні, A4 для дому або для телефона.\n"
    "6. Перевірте замовлення. Сплатіть за рахунком бота.\n\n"
    "<b>Що отримаєте в Telegram</b>\n"
    "• Меню у вибраному форматі (PDF).\n"
    "• Рецепти й список покупок (окремий файл).",
    "🍽 <b>Подарочное меню</b>\n\n"
    "<b>Как заказать</b>\n"
    "1. «Создать меню» → «Завтраки» или «Ужины».\n"
    "2. Выберите настроение и оформление: светлое, тёмное или цветное.\n"
    "3. Добавьте блюда и напитки. Пример: шакшука, тост, кофе.\n"
    "4. Загрузите два фото: для обложки и разворота.\n"
    "5. «Проверить заказ» → формат: A3 для типографии, A4 для дома или для телефона.\n"
    "6. Проверьте заказ. Оплатите по счёту бота.\n\n"
    "<b>Что получите в Telegram</b>\n"
    "• Меню в выбранном формате (PDF).\n"
    "• Рецепты и список покупок (отдельный файл).",
    "🍽 <b>Gift menu</b>\n\n"
    "<b>How to order</b>\n"
    "1. “Create a menu” → “Breakfasts” or “Dinners.”\n"
    "2. Pick a mood and a light, dark or colorful design.\n"
    "3. Add dishes and drinks. Example: shakshuka, toast, coffee.\n"
    "4. Upload two photos: one for the cover and one for the spread.\n"
    "5. “Review order” → pick A3 for a print shop, A4 for home or phone.\n"
    "6. Review your order and pay when the bot sends the invoice.\n\n"
    "<b>What you’ll get in Telegram</b>\n"
    "• A menu in your chosen format (PDF).\n"
    "• Recipes and a shopping list (separate file).",
)

KIDS = (
    "\n\n<b>Дитяче меню</b>\n«Дитяче меню» → оберіть світ. Фото не потрібні, ім’я за бажанням.",
    "\n\n<b>Детское меню</b>\n«Детское меню» → выберите мир. Фото не нужны, имя по желанию.",
    "\n\n<b>Kids’ menu</b>\n“Kids menu” → choose a world. No photos needed; name optional.",
)

GIFT = (
    "🎁 <b>Подарунок: карта бажань</b>\n\n"
    "<b>Як замовити</b>\n"
    "1. Натисніть «Створити подарунок».\n"
    "2. Завантажте 1–7 фото → «Далі → Обрати формат».\n"
    "3. Оберіть, що створити.\n"
    "4. Напишіть 5–9 бажань, кожне з нового рядка.\n"
    "   Приклад: дім біля моря, подорож у гори.\n"
    "5. Оберіть стиль. Перевірте замовлення й сплатіть.\n\n"
    "<b>Що отримаєте в Telegram</b>\n"
    "• Колаж: дві картинки, для телефона й комп’ютера.",
    "🎁 <b>Подарок: карта желаний</b>\n\n"
    "<b>Как заказать</b>\n"
    "1. Нажмите «Создать подарок».\n"
    "2. Загрузите 1–7 фото → «Далее → Выбрать формат».\n"
    "3. Выберите, что создать.\n"
    "4. Напишите 5–9 желаний, каждое с новой строки.\n"
    "   Пример: дом у моря, поездка в горы.\n"
    "5. Выберите стиль. Проверьте заказ и оплатите.\n\n"
    "<b>Что получите в Telegram</b>\n"
    "• Коллаж: две картинки, для телефона и компьютера.",
    "🎁 <b>Gift: vision board</b>\n\n"
    "<b>How to order</b>\n"
    "1. Tap “Create a gift.”\n"
    "2. Upload 1–7 photos → “Next → Choose format.”\n"
    "3. Choose what to make.\n"
    "4. Write 5–9 wishes, one per line.\n"
    "   Example: a home by the sea, a mountain trip.\n"
    "5. Pick a style, review your order and pay.\n\n"
    "<b>What you’ll get in Telegram</b>\n"
    "• Collage: two images, one for your phone and one for your computer.",
)

VIDEO = (
    "\n• Відеоісторія: готове відео.\n• Колаж + відео: обидва формати.",
    "\n• Видеоистория: готовое видео.\n• Коллаж + видео: оба формата.",
    "\n• Video story: a finished video.\n• Collage + video: both formats.",
)


MENU_GALLERY = (
    ("menu-light-cover.jpg", ("Світла обкладинка", "Светлая обложка", "Light cover")),
    ("menu-light-spread.jpg", ("Світлий розворот", "Светлый разворот", "Light spread")),
    ("menu-dark-cover.jpg", ("Темна обкладинка", "Тёмная обложка", "Dark cover")),
    ("menu.jpg", ("Темний розворот", "Тёмный разворот", "Dark spread")),
    ("menu-color-cover.jpg", ("Кольорова обкладинка", "Цветная обложка", "Colorful cover")),
    ("menu-color-spread.jpg", ("Кольоровий розворот", "Цветной разворот", "Colorful spread")),
    ("menu-recipe.jpg", ("Приклад рецептів", "Пример рецептов", "Example recipes")),
    ("menu-shopping.jpg", ("Приклад списку покупок", "Пример списка покупок", "Example shopping list")),
)

KIDS_GALLERY = (
    (
        "menu-kids-worlds.jpg",
        (
            "Дитяче меню: Космічна станція та Лабораторія див",
            "Детское меню: Космическая станция и Лаборатория чудес",
            "Kids’ menu: Space Station and Wonder Lab",
        ),
    ),
    ("menu-kids-magic.jpg", ("Дитяче меню: Школа магії", "Детское меню: Школа магии", "Kids’ menu: School of Magic")),
    ("menu-kids-heroes.jpg", ("Академія героїв", "Академия героев", "Hero Academy")),
    ("menu-kids-game.jpg", ("Бонус: ігрова місія", "Бонус: игровая миссия", "Bonus: a game mission")),
    ("menu-kids-comic.jpg", ("Вартові міста", "Стражи города", "City Guardians")),
    ("menu-kids-night.jpg", ("Нічний патруль", "Ночной патруль", "Night Patrol")),
    ("menu-kids-comic-collection.jpg", ("Ще чотири коміксні світи", "Ещё четыре комиксных мира", "Four more comic worlds")),
    ("menu-kids-comic-story.jpg", ("Бонус: комікс із 9 кадрів", "Бонус: комикс из 9 кадров", "Bonus: nine-panel comic")),
)

GIFT_GALLERY = (
    ("gift.jpg", ("Світлий колаж: для телефона й комп’ютера", "Светлый коллаж: для телефона и компьютера", "Light collage: phone and desktop")),
    ("gift-dark.jpg", ("Темний колаж: для телефона й комп’ютера", "Тёмный коллаж: для телефона и компьютера", "Dark collage: phone and desktop")),
    (
        "gift-color.jpg",
        ("Кольоровий колаж: для телефона й комп’ютера", "Цветной коллаж: для телефона и компьютера", "Colorful collage: phone and desktop"),
    ),
)


def gallery(product: str, *, kids_enabled: bool = False) -> tuple[tuple[Path, tuple[str, str, str]], ...]:
    items = GIFT_GALLERY if product == "gift" else MENU_GALLERY + (KIDS_GALLERY if kids_enabled else ())
    return tuple((ASSETS / filename, title) for filename, title in items if (ASSETS / filename).is_file())
