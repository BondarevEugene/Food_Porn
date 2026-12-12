"""Premium Railway service must fail closed before acquiring any paid job."""
import pytest

from app.little_legend.premium_railway_runner import configured_premium_worker


def test_premium_worker_disabled_by_default(monkeypatch):
    monkeypatch.delenv("LL_PREMIUM_WORKER_ENABLED", raising=False)
    with pytest.raises(RuntimeError, match="disabled"):
        configured_premium_worker()


def test_premium_worker_requires_final_photo_disclosure(monkeypatch):
    monkeypatch.setenv("LL_PREMIUM_WORKER_ENABLED", "true")
    monkeypatch.delenv("LL_PREMIUM_PHOTO_AI_CONSENT_ENABLED", raising=False)
    with pytest.raises(RuntimeError, match="disclosure"):
        configured_premium_worker()


def test_premium_worker_requires_pricing_approval(monkeypatch):
    monkeypatch.setenv("LL_PREMIUM_WORKER_ENABLED", "true")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_CONSENT_ENABLED", "true")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_PROVIDER", "Provider")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_LEGAL_ENTITY", "Provider Ltd")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_COUNTRIES", "EU")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_RETENTION", "7 days")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_PRIVACY_URL", "https://example.com/privacy")
    monkeypatch.delenv("LL_PREMIUM_PRICING_APPROVED", raising=False)
    with pytest.raises(RuntimeError, match="pricing"):
        configured_premium_worker()



def test_old_approval_cannot_start_worker_with_new_model(monkeypatch):
    monkeypatch.setenv("LL_PREMIUM_WORKER_ENABLED", "true")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_CONSENT_ENABLED", "true")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_PROVIDER", "Provider")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_LEGAL_ENTITY", "Provider Ltd")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_COUNTRIES", "EU")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_RETENTION", "7 days")
    monkeypatch.setenv("LL_PREMIUM_PHOTO_AI_PRIVACY_URL", "https://example.com/privacy")
    monkeypatch.setenv("LL_PREMIUM_PRICING_APPROVED", "true")
    monkeypatch.setenv("LL_PREMIUM_IMAGE_MODEL", "gpt-image-2.6-sunburst")
    monkeypatch.setenv("LL_PREMIUM_PRICING_APPROVED_FOR_MODEL", "gpt-image-1")
    with pytest.raises(RuntimeError, match="configured image model"):
        configured_premium_worker()
