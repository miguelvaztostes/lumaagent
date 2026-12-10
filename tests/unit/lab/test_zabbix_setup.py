import stat
from pathlib import Path
from typing import Any

import pytest

from luma.lab import zabbix_setup as lab


class FakeZabbix:
    """In-memory Zabbix API covering only what the lab setup calls."""

    def __init__(self, admin_password: str = "zabbix") -> None:
        self.objects: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[str] = []
        self.admin_password = admin_password
        self.logged_in = False
        self.next_id = 100
        self.objects["user"] = [{"userid": "1", "username": "Admin"}]
        self.objects["template"] = [{"templateid": "10001", "host": lab.TEMPLATE}]

    def _new(self, kind: str, data: dict[str, Any], key: str) -> str:
        self.next_id += 1
        item = {**data, key: str(self.next_id)}
        self.objects.setdefault(kind, []).append(item)
        return str(self.next_id)

    def _find(self, kind: str, field: str, values: list[str]) -> list[dict[str, Any]]:
        return [o for o in self.objects.get(kind, []) if o.get(field) in values]

    def __call__(self, method: str, params: Any) -> Any:
        self.calls.append(method)
        kind, _, verb = method.partition(".")
        if method == "user.login":
            if params["password"] != self.admin_password:
                raise RuntimeError("zabbix user.login failed: incorrect")
            self.logged_in = True
            return "session"
        assert self.logged_in, "API used before login"
        names = {
            "hostgroup": "name",
            "host": "host",
            "template": "host",
            "usergroup": "name",
            "user": "username",
            "token": "name",
            "mediatype": "name",
            "action": "name",
            "trigger": "description",
        }
        ids = {
            "hostgroup": "groupid",
            "host": "hostid",
            "usergroup": "usrgrpid",
            "user": "userid",
            "token": "tokenid",
            "mediatype": "mediatypeid",
            "action": "actionid",
            "trigger": "triggerid",
            "template": "templateid",
        }
        if verb == "get":
            field = names[kind]
            wanted = (params.get("filter") or {}).get(field)
            return self._find(kind, field, wanted) if wanted else self.objects.get(kind, [])
        if verb == "create":
            new_id = self._new(kind, params, ids[kind])
            plural = "groupids" if kind == "hostgroup" else ids[kind] + "s"
            return {plural: [new_id]}
        if method == "user.update":
            if "passwd" in params:
                assert params["current_passwd"] == self.admin_password
                self.admin_password = params["passwd"]
            return {"userids": [params["userid"]]}
        if method == "token.generate":
            return [{"tokenid": params[0], "token": "t" * 64}]
        raise AssertionError(f"unexpected call {method}")


def test_setup_creates_everything_once_and_returns_secrets_only_on_first_run() -> None:
    fake = FakeZabbix()
    lab.login_admin(fake, None)
    first = lab.setup(fake, host="h1", agent_dns="agent", luma_url="http://luma/v1/ingest/x")
    assert set(first) == {lab.TOKEN_ENV, lab.INGEST_ENV}
    assert len(first[lab.INGEST_ENV]) >= 48
    media = fake.objects["mediatype"][0]
    params = {p["name"]: p["value"] for p in media["parameters"]}
    assert params["secret"] == first[lab.INGEST_ENV]
    assert "hmac('sha256'" in media["script"]
    group = fake.objects["usergroup"][0]
    assert group["hostgroup_rights"][0]["permission"] == 2  # read-only
    counts = {kind: len(items) for kind, items in fake.objects.items()}

    second = lab.setup(fake, host="h1", agent_dns="agent", luma_url="http://luma/v1/ingest/x")
    assert second == {}
    assert {kind: len(items) for kind, items in fake.objects.items()} == counts


def test_admin_password_is_rotated_once() -> None:
    fake = FakeZabbix()
    new = "n" * 20
    assert lab.login_admin(fake, new) is True
    assert fake.admin_password == new
    fake.logged_in = False
    assert lab.login_admin(fake, new) is False
    with pytest.raises(SystemExit):
        lab.login_admin(fake, "short")


def test_write_env_merges_and_keeps_file_private(tmp_path: Path) -> None:
    path = tmp_path / "zabbix.env"
    lab.write_env(path, {"A": "1"})
    lab.write_env(path, {"B": "2"})
    assert path.read_text(encoding="utf-8") == "A=1\nB=2\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not (tmp_path / "zabbix.env.tmp").exists()
