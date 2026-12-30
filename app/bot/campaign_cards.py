"""Static Telegram product previews; opening one never creates an order."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CampaignCard:
    action: str
    photo: str | None
    copy: tuple[str, str, str] | None = None
    label: tuple[str, str, str] | None = None


CARDS = {
    "menu": CampaignCard("prod_food_porn", "storefront-menu.jpg"),
    "kids_menu": CampaignCard(
        "prod_food_porn", "menu-kids-magic.jpg",
        (
            "<b>Сніданок у Школі магії 🦉</b>\n\n"
            "Оберіть світ, і ми оформимо дитяче меню в PDF. Ім’я за бажанням, фото не потрібне.\n\n"
            "Далі оберіть «Дитяче меню».",
            "<b>Завтрак в Школе магии 🦉</b>\n\n"
            "Выберите мир, и мы оформим детское меню в PDF. Имя по желанию, фото не нужно.\n\n"
            "Дальше выберите «Детское меню».",
            "<b>Breakfast at the School of Magic 🦉</b>\n\n"
            "Pick a world for your printable kids’ menu. A name is optional; no photo needed.\n\n"
            "Choose “Kids menu” on the next screen.",
        ),
        ("Дитяче меню", "Детское меню", "Kids menu"),
    ),
    "gift": CampaignCard(
        "prod_manifestation", "gift.jpg",
        (
            "<b>Ваші мрії на одному колажі ✨</b>\n\n"
            "Додайте фото й бажання: подорож, дім біля моря або щось своє. "
            "Отримаєте дві версії колажу: для телефона й комп’ютера.",
            "<b>Ваши мечты в одном коллаже ✨</b>\n\n"
            "Добавьте фото и желания: путешествие, дом у моря или что-то своё. "
            "Получите две версии коллажа: для телефона и компьютера.",
            "<b>Put your dreams in one collage ✨</b>\n\n"
            "Add photos and wishes: a trip, a house by the sea, or something of your own. "
            "Get a version for your phone and one for your computer.",
        ),
        ("Створити колаж", "Создать коллаж", "Create a collage"),
    ),
    "video": CampaignCard(
        "prod_manifestation", None,
        (
            "<b>Ваша історія у відео 🎬</b>\n\n"
            "Додайте свої фото. Після завантаження оберіть формат «Відеоісторія».",
            "<b>Ваша история в видео 🎬</b>\n\n"
            "Добавьте свои фото. После загрузки выберите формат «Видеоистория».",
            "<b>Your story on video 🎬</b>\n\n"
            "Add your own photos, then choose “Video story” as the format.",
        ),
        ("Почати відеоісторію", "Начать видеоисторию", "Start a video story"),
    ),
    "little_legend": CampaignCard(
        "prod_little_legend", None,
        (
            "<b>А що, як головний герой казки — ваша дитина? 📚</b>\n\n"
            "Відкрийте Little Legend, щоб створити ілюстровану історію: "
            "переказ улюбленої казки або нову пригоду.",
            "<b>А что, если главный герой сказки — ваш ребёнок? 📚</b>\n\n"
            "Откройте Little Legend, чтобы создать иллюстрированную историю: "
            "пересказ любимой сказки или новое приключение.",
            "<b>What if your child were the hero of the story? 📚</b>\n\n"
            "Open Little Legend to create an illustrated retelling of a favorite tale or a new adventure.",
        ),
        ("Відкрити Little Legend", "Открыть Little Legend", "Open Little Legend"),
    ),
}
