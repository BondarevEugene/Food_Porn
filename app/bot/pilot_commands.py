"""Public slash menu for the Little Legend test bot (operator commands unlisted)."""
from aiogram.types import BotCommand

_LABELS = {
    "ru": ("Создать книгу", "Мои книги", "Язык"),
    "uk": ("Створити книгу", "Мої книги", "Мова"),
    "en": ("Create a book", "My books", "Language"),
}


def pilot_commands(language: str = "ru") -> list[BotCommand]:
    return [
        BotCommand(command=name, description=label)
        for name, label in zip(("start", "books", "language"), _LABELS.get(language, _LABELS["ru"]), strict=True)
    ]
