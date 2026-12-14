"""Localized customer guide. Images are bundled demos, never customer orders."""

from pathlib import Path

ASSETS = Path(__file__).with_name("help_assets")

INDEX = (
    "📖 <b>Як це працює</b>\n\n"
    "Оберіть, що хочете зробити. Покажемо приклад і що ви отримаєте в Telegram.",
    "📖 <b>Как это работает</b>\n\n"
    "Выберите, что хотите сделать. Покажем пример и что вы получите в Telegram.",
    "📖 <b>How it works</b>\n\n"
    "Choose what you want to make. See an example and what you’ll get in Telegram.",
)

MENU = (
    "🍽 <b>Подарункове меню</b>\n\n"
    "1. Натисніть «Створити меню» й оберіть сніданок або вечерю.\n"
    "2. Оберіть настрій і оформлення: світле, темне чи кольорове.\n"
    "3. Додайте страви й напої, наприклад шакшуку, тост з авокадо та каву, і два фото для обкладинки й розвороту.\n"
    "4. Оберіть формат: A3 для друкарні, A4 для дому або для телефона. "
    "Перевірте замовлення й сплатіть, коли бот покаже рахунок.\n\n"
    "<b>Ви отримаєте:</b> PDF меню в обраному форматі та окремий PDF з рецептами й списком покупок.",
    "🍽 <b>Подарочное меню</b>\n\n"
    "1. Нажмите «Создать меню» и выберите завтрак или ужин.\n"
    "2. Выберите настроение и оформление: светлое, тёмное или цветное.\n"
    "3. Добавьте блюда и напитки, например шакшуку, тост с авокадо и кофе, и два фото для обложки и разворота.\n"
    "4. Выберите формат: A3 для типографии, A4 для дома или для телефона. "
    "Проверьте заказ и оплатите, когда бот покажет счёт.\n\n"
    "<b>Вы получите:</b> PDF меню в выбранном формате и отдельный PDF с рецептами и списком покупок.",
    "🍽 <b>Gift menu</b>\n\n"
    "1. Tap “Create a menu” and choose breakfast or dinner.\n"
    "2. Pick a mood and choose a light, dark or colorful design.\n"
    "3. Add dishes and drinks, such as shakshuka, avocado toast and coffee. Upload two photos for the cover and inside spread.\n"
    "4. Pick A3 for a print shop, A4 for home printing or a phone-friendly layout. "
    "Review your order and pay when the bot shows the invoice.\n\n"
    "<b>You’ll get:</b> a menu PDF in your chosen format and a separate PDF with recipes and a shopping list.",
)

KIDS = (
    "\n\n<b>Дитяче меню:</b> оберіть світ, наприклад «Школа магії». Фото не потрібні; ім’я за бажанням.",
    "\n\n<b>Детское меню:</b> выберите мир, например «Школа магии». Фото не нужны; имя по желанию.",
    "\n\n<b>Kids’ menu:</b> choose a world, such as “School of Magic.” No photos needed; name optional.",
)

GIFT = (
    "🎁 <b>Подарунок: карта бажань</b>\n\n"
    "1. Натисніть «Створити подарунок» і завантажте 1–7 фото.\n"
    "2. Оберіть, що створити. Напишіть 5–9 бажань, кожне з нового рядка, й оберіть стиль. "
    "Наприклад: дім біля моря, подорож у гори, власна кав’ярня.\n"
    "3. Перевірте замовлення і сплатіть за рахунком бота.\n\n"
    "<b>Ви отримаєте:</b> для колажу — зображення для телефона й комп’ютера.",
    "🎁 <b>Подарок: карта желаний</b>\n\n"
    "1. Нажмите «Создать подарок» и загрузите 1–7 фото.\n"
    "2. Выберите, что создать. Напишите 5–9 желаний, каждое с новой строки, и выберите стиль. "
    "Например: дом у моря, поездка в горы, своя кофейня.\n"
    "3. Проверьте заказ и оплатите по счёту бота.\n\n"
    "<b>Вы получите:</b> для коллажа два изображения, для телефона и компьютера.",
    "🎁 <b>Gift: vision board</b>\n\n"
    "1. Tap “Create a gift” and upload 1–7 photos.\n"
    "2. Choose what to make. Write 5–9 wishes, one per line, and pick a style. "
    "For example: a home by the sea, a mountain trip, your own coffee shop.\n"
    "3. Review your order and pay when the bot shows the invoice.\n\n"
    "<b>You’ll get:</b> for a collage, two images, one for your phone and one for your computer.",
)

VIDEO = (
    " Відеоісторія: готове відео. Якщо обрали обидва формати, отримаєте колаж і відео.",
    " Видеоистория: готовое видео. Если выбрали оба формата, получите коллаж и видео.",
    " Video story: a finished video. Choose both to receive the collage and video.",
)
