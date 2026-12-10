"""CI deployment smoke: four Railway services and credential safety."""
from pathlib import Path

import pytest

from app.little_legend.deployment_preflight import (
    SERVICES,
    check_deployment_inventory,
    check_service_config,
    check_service_environment,
    main,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("service", SERVICES, ids=lambda service: service.name)
def test_railway_command_and_restart_policy(service):
    assert check_service_config(service, ROOT) == []


@pytest.mark.parametrize("service", SERVICES, ids=lambda service: service.name)
def test_railway_service_disabled_by_default(service):
    problems = check_service_environment(service, {})
    assert problems
    for flag in service.enabled:
        assert any(flag in problem for problem in problems)


@pytest.mark.parametrize("service", SERVICES, ids=lambda service: service.name)
def test_railway_service_accepts_complete_synthetic_environment(service):
    env = {name: "synthetic-value" for name in service.required}
    env.update({name: "true" for name in service.enabled})
    for name in ("LITTLE_LEGEND_ART_S3_ENDPOINT", "LITTLE_LEGEND_S3_ENDPOINT_URL"):
        if name in env:
            env[name] = "https://example.invalid"
    if "LL_ILLUSTRATION_PRICE_MICRO_USD" in env:
        env["LL_ILLUSTRATION_PRICE_MICRO_USD"] = "50000"
    assert check_service_environment(service, env) == []


def test_separate_service_commands_and_config_paths():
    assert len({service.command for service in SERVICES}) == 4
    assert len({service.config for service in SERVICES}) == 4
    assert {service.name for service in SERVICES} == {
        "conductor", "writer", "illustration", "pdf",
    }


def test_preflight_never_leaks_secret_values():
    service = next(s for s in SERVICES if s.name == "illustration")
    secret = "my-private-secret-12345"
    env = {name: secret for name in service.required}
    problems = check_service_environment(service, env)
    assert problems
    assert secret not in repr(problems)


def test_invalid_price_fails_closed():
    service = next(s for s in SERVICES if s.name == "conductor")
    env = {
        "DATABASE_URL": "postgresql://example.invalid/db",
        "LL_ILLUSTRATION_PRICE_MICRO_USD": "0",
        "LL_CONDUCTOR_ENABLED": "true",
    }
    assert any("invalid" in issue for issue in check_service_environment(service, env))
    env["LL_ILLUSTRATION_PRICE_MICRO_USD"] = "not-an-int"
    assert any("invalid" in issue for issue in check_service_environment(service, env))


def test_cli_contract_smoke(capsys):
    assert main([]) == 0
    assert "OK Little Legend" in capsys.readouterr().out

def test_current_delivery_only_service_does_not_count_as_a_release_worker():
    inventory = {"services": [{
        "start_command": "python -m app.little_legend.auto_delivery_worker",
        "status": "SUCCESS", "commit": "current", "variable_names": [],
    }]}
    problems = check_deployment_inventory(inventory, expected_commit="current")
    assert len(problems) == 4
    assert all("no successful deployment" in problem for problem in problems)


def test_inventory_requires_expected_commit_and_every_variable():
    service = next(item for item in SERVICES if item.name == "pdf")
    row = {"start_command": service.command, "status": "SUCCESS", "commit": "old",
           "variable_names": [name for name in service.required if name != "BOT_TOKEN"]}
    assert check_deployment_inventory(
        {"services": [row]}, expected_commit="candidate", services=(service,),
    ) == ["pdf: deployment does not match the release commit", "pdf: missing variable BOT_TOKEN"]
    row["commit"] = "candidate"
    row["variable_names"].append("BOT_TOKEN")
    assert not check_deployment_inventory(
        {"services": [row]}, expected_commit="candidate", services=(service,),
    )


def test_inventory_fails_closed_for_duplicate_roles_and_missing_metadata():
    service = next(item for item in SERVICES if item.name == "writer")
    row = {"start_command": service.command, "status": "SUCCESS", "commit": "candidate"}
    assert check_deployment_inventory(
        {"services": [row, row]}, expected_commit="candidate", services=(service,),
    ) == ["writer: multiple successful deployments for the same role"]
    assert check_deployment_inventory(
        {"services": [row]}, expected_commit="candidate", services=(service,),
    ) == ["writer: variable names were not verified"]
