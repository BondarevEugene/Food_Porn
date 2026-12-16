"""Telegram keyboard builders for Personal Look."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.services.portrait_appearance import OPTIONS
from app.services.portrait_review import ROLES, PortraitReview


def gallery_keyboard(menu_id: int, role: str, review: PortraitReview, index: int):
    if role not in ROLES:
        raise ValueError("Unknown role")
    variants = review.variants[role]
    if not 0 <= index < len(variants):
        raise ValueError("Unknown variant")
    prefix = f"pl:{menu_id}:{role}"
    selected = review.selected.get(role) == variants[index]
    rows = [
        [
            InlineKeyboardButton(text="◀", callback_data=f"{prefix}:view:{max(0, index - 1)}"),
            InlineKeyboardButton(text=f"{index + 1}/{len(variants)}", callback_data=f"{prefix}:view:{index}"),
            InlineKeyboardButton(text="▶", callback_data=f"{prefix}:view:{min(len(variants)-1, index+1)}"),
        ],
        [InlineKeyboardButton(text="Обложка", callback_data=f"pl:{menu_id}:cover:view:0"),
         InlineKeyboardButton(text="Разворот", callback_data=f"pl:{menu_id}:spread:view:0")],
    ]
    if not review.approved and not review.pending_role:
        rows.append([InlineKeyboardButton(
            text="✓ Выбран" if selected else "Выбрать этот образ",
            callback_data=f"{prefix}:select:{index}",
        )])
        if review.revisions_used < review.included_revisions:
            rows.append([InlineKeyboardButton(
                text="🎨 Настроить образ", callback_data=f"{prefix}:settings",
            )])
            rows.append([InlineKeyboardButton(
                text="Создать новый вариант", callback_data=f"{prefix}:confirm",
            )])
        rows.append([InlineKeyboardButton(
            text="Утвердить оба портрета", callback_data=f"{prefix}:approve",
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def appearance_keyboard(menu_id: int, role: str, choices: dict[str, str]):
    if role not in ROLES:
        raise ValueError("Unknown role")
    prefix = f"pl:{menu_id}:{role}"
    rows = [
        [InlineKeyboardButton(
            text=f"{key}: {choices.get(key, '—')}",
            callback_data=f"{prefix}:option:{index}",
        )]
        for index, key in enumerate(OPTIONS)
    ]
    rows.append([InlineKeyboardButton(text="Создать новый вариант · 1 попытка", callback_data=f"{prefix}:generate")])
    rows.append([InlineKeyboardButton(text="Назад в галерею", callback_data=f"{prefix}:view:0")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def option_keyboard(menu_id: int, role: str, category: int):
    if role not in ROLES or not 0 <= category < len(OPTIONS):
        raise ValueError("Unknown appearance category")
    key = tuple(OPTIONS)[category]
    prefix = f"pl:{menu_id}:{role}"
    rows = [
        [InlineKeyboardButton(text=value, callback_data=f"{prefix}:set:{category}:{index}")]
        for index, value in enumerate(OPTIONS[key])
    ]
    rows.append([InlineKeyboardButton(text="Назад", callback_data=f"{prefix}:settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
