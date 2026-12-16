"""Private customer library using existing settings storage, without copying media."""

import json
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.database.models import AppSetting, Customer, Menu, MenuItem, MenuStatus


class MenuStudio:
    def __init__(self, session):
        self.session = session

    async def owner(self, telegram_id):
        customer = await self.session.scalar(
            select(Customer).where(Customer.telegram_user_id == telegram_id).with_for_update()
        )
        if customer is None:
            raise ValueError("Customer unavailable")
        return customer

    async def order(self, customer, menu_id):
        menu = await self.session.get(Menu, menu_id)
        if (menu is None or menu.customer_id != customer.id
                or not menu.is_paid or menu.status != MenuStatus.COMPLETED):
            raise ValueError("Order unavailable")
        return menu

    async def entries(self, customer, kind):
        if kind not in ("favorites", "looks", "recipes"):
            raise ValueError("Unknown library")
        key = f"menu_studio:{kind}:{customer.id}"
        row = await self.session.get(AppSetting, key)
        ids = json.loads(row.value) if row else []
        return key, row, [value for value in ids if type(value) is int]

    async def change(self, customer, kind, menu_id, save):
        key, row, ids = await self.entries(customer, kind)
        if save:
            if kind == "recipes":
                await self.recipe(customer, menu_id)
            else:
                await self.order(customer, menu_id)
            if kind == "looks" and not await self.portraits(customer, menu_id):
                raise ValueError("No approved portraits available")
            if menu_id not in ids:
                if len(ids) >= 100:
                    raise ValueError("Collection limit reached")
                ids.insert(0, menu_id)
        else:
            ids = [value for value in ids if value != menu_id]
        if row is None:
            self.session.add(AppSetting(key=key, value=json.dumps(ids)))
        else:
            row.value = json.dumps(ids)
        await self.session.commit()

    async def portraits(self, customer, menu_id):
        await self.order(customer, menu_id)
        row = await self.session.get(AppSetting, f"portrait_review:{menu_id}")
        if row is None:
            return []
        review = json.loads(row.value).get("review", {})
        if not review.get("approved"):
            return []
        selected = review.get("selected", {})
        folder = (get_settings().uploads_dir / str(menu_id)).resolve()
        paths = []
        for role in ("cover", "spread"):
            value = selected.get(role)
            if isinstance(value, str) and value in review.get("variants", {}).get(role, []):
                path = Path(value).resolve()
                if (path.is_relative_to(folder) and path.is_file()
                        and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")):
                    paths.append(path)
        return paths

    async def recipe(self, customer, item_id):
        item = await self.session.get(MenuItem, item_id)
        if item is None or not item.recipe or item.title == "—":
            raise ValueError("Recipe unavailable")
        await self.order(customer, item.menu_id)
        return item

    async def rate(self, customer, menu_id, score):
        if type(score) is not int or not 1 <= score <= 5:
            raise ValueError("Invalid rating")
        await self.order(customer, menu_id)
        key = f"menu_rating:{menu_id}"
        row = await self.session.get(AppSetting, key)
        if row is None:
            self.session.add(AppSetting(key=key, value=str(score)))
        else:
            row.value = str(score)
        await self.session.commit()
