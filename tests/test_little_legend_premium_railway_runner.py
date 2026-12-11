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


def test_photo_runner_default_never_reads_photos_or_claims_jobs(monkeypatch, capsys):
    from unittest.mock import MagicMock

    from app.little_legend import premium_railway_runner as runner

    configured = MagicMock()
    monkeypatch.setattr(runner, "configured_premium_worker", configured)
    assert runner.main([]) == 0
    assert "no photo read or provider request" in capsys.readouterr().out
    configured.assert_not_called()
    with pytest.raises(SystemExit):
        runner.main(["--execute-cover", "--story-id", "2"])
    configured.assert_not_called()
