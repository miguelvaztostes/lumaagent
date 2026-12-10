from datetime import UTC, datetime, timedelta

import pytest
import yaml
from pydantic import ValidationError

from luma.automation import AlertGroup, Procedure, inventory, playbook, runbook, signature
from luma.automation.toil import next_step
from luma.modes import ArtifactKind
from luma.modes.service import validate_content

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def proc(*steps: dict[str, object], title: str = "Reiniciar nginx travado") -> Procedure:
    return Procedure.model_validate(
        {"title": title, "trigger": "nginx sem resposta", "steps": list(steps)}, strict=False
    )


def test_signature_groups_numbers_and_addresses() -> None:
    assert signature("CPU 97% em 10.0.0.12") == signature("cpu 81,5% em 10.0.0.7")
    assert signature("Disco  /var 91%") == "disco /var #%"


def test_inventory_ranks_repeated_manual_work_first() -> None:
    noisy = AlertGroup("ping", "Ping perdido")
    for i in range(8):
        noisy.add("h1", NOW - timedelta(hours=i), None)
    toil = AlertGroup("nginx", "nginx travado")
    for i in range(3):
        toil.add(f"web-{i}", NOW - timedelta(days=i), f"inv{i}")
    toil.actions = ["Reiniciei o nginx", "reiniciei o nginx ", "limpei cache"]
    one = AlertGroup("x", "x")
    one.add("h", NOW, None)
    one.actions = ["algo"]
    text, gaps = inventory([noisy, toil, one], 30, NOW)
    rows = [
        line for line in text.splitlines() if line.startswith("| 1 ") or line.startswith("| 2 ")
    ]
    assert "nginx travado" in rows[0] and "reiniciei o nginx (2x)" in rows[0]
    assert "ruido" in rows[1]
    assert (
        next_step(one).startswith("Escrever runbook")
        and next_step(AlertGroup("a", "a")) == "Acompanhar"
    )
    assert toil.first == NOW - timedelta(days=2) and toil.last == NOW
    assert gaps and "Tempo gasto" in gaps[0]
    empty, gaps = inventory([], 7, NOW)
    assert "Nenhum alerta" in empty and gaps


def test_procedure_rejects_unsafe_input() -> None:
    with pytest.raises(ValidationError):
        proc(
            {"kind": "restart_service", "service": "nginx; rm -rf /"},
            {"kind": "check_service", "service": "x"},
        )
    with pytest.raises(ValidationError):
        proc({"kind": "clean_old_files", "path": "/etc/"}, {"kind": "check_disk"})
    with pytest.raises(ValidationError):
        proc({"kind": "clean_old_files", "path": "/srv/app/../../etc"}, {"kind": "check_disk"})
    with pytest.raises(ValidationError):
        proc(
            {"kind": "clean_old_files", "path": "/srv/app/logs", "pattern": "*.*"},
            {"kind": "check_disk"},
        )
    with pytest.raises(ValidationError, match="check step after"):
        proc(
            {"kind": "check_service", "service": "nginx"},
            {"kind": "restart_service", "service": "nginx"},
        )
    with pytest.raises(ValidationError):
        proc({"kind": "shell", "cmd": "reboot"})


def test_runbook_and_playbook_are_safe_and_valid() -> None:
    procedure = proc(
        {"kind": "check_disk", "mount": "/var", "max_percent": 85},
        {"kind": "clean_old_files", "path": "/var/log/app/", "older_than_days": 14},
        {"kind": "check_service", "service": "nginx"},
        {"kind": "restart_service", "service": "nginx"},
        {"kind": "wait_port", "port": 80},
        {"kind": "check_http", "port": 80, "path": "/health"},
    )
    book = runbook(procedure)
    assert (
        "sudo systemctl restart nginx" in book
        and "-print" in book
        and "-delete" not in book.split("troque")[0]
    )
    text = playbook(procedure)
    assert text.startswith("# Rascunho gerado pela Luma")
    assert validate_content(ArtifactKind.ANSIBLE_PLAYBOOK, text)
    (play,) = yaml.safe_load(text)
    assert play["hosts"] == "{{ target_hosts }}" and play["serial"] == 1
    assert play["max_fail_percentage"] == 0 and play["gather_facts"] is True
    modules = [next(k for k in t if k.startswith("ansible.")) for t in play["tasks"]]
    assert modules[0] == "ansible.builtin.assert"
    assert "ansible.builtin.shell" not in modules and "ansible.builtin.command" not in modules
    assert "ansible.builtin.systemd_service" in modules and "ansible.builtin.find" in modules
    clean = next(t for t in play["tasks"] if "ansible.builtin.find" in t)
    assert clean["ansible.builtin.find"]["paths"] == "/var/log/app"
    disk = next(t for t in play["tasks"] if "loop" in t and "mounts" in t["loop"])
    assert (
        disk["loop"] == "{{ ansible_facts.mounts | selectattr('mount', 'equalto', '/var') | list }}"
    )
