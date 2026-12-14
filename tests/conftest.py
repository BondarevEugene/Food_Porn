import pytest
from sqlalchemy import event

from app.database.session import engine


@pytest.fixture(scope="session", autouse=True)
def trace_database_connections():
    def on_connect(dbapi_connection, connection_record):
        raise AssertionError("TEST SAFETY: Global PostgreSQL connection attempted")
    event.listen(engine.sync_engine, "connect", on_connect)
    try:
        yield
    finally:
        event.remove(engine.sync_engine, "connect", on_connect)


@pytest.fixture(autouse=True)
def isolated_product_availability(request, monkeypatch):
    """Existing isolated flows use public products without a real database."""
    from app.bot.handlers import start
    from app.services import settings_service

    if request.node.get_closest_marker("product_availability_integration"):
        return

    async def public_product(product, telegram_id, username=None):
        return product in settings_service.PRODUCT_KEYS

    async def public_modes(session):
        return dict.fromkeys(settings_service.PRODUCT_KEYS, "public")

    monkeypatch.setattr(settings_service, "product_available", public_product)
    monkeypatch.setattr(start, "product_available", public_product)
    monkeypatch.setattr(start, "product_modes", public_modes)
