"""Prepare a fresh Zabbix 7.x/8.x lab for Luma, idempotently.

Creates: a host group and the lab host (agent interface, Linux template), a CPU trigger tagged
``luma.metric=cpu.util``, a read-only user group/user with an API token for Luma, the signed
webhook media type, Admin media and an action that sends problems and recoveries to Luma.

Secrets (the read-only API token and the webhook signing secret) are written to the env file
given by ``--env-out`` with mode 0600 and are never printed.

Usage (inside the lab compose): ``python -m luma.lab.zabbix_setup --env-out /lab/state/zabbix.env``
"""

import argparse
import json
import os
import secrets
import time
from importlib.resources import files
from pathlib import Path
from typing import Any, Protocol

import httpx

GROUP = "Luma Lab"
READERS = "Luma readers"
READER_USER = "luma-reader"
MEDIA = "Luma"
ACTION = "Luma: send problems"
TEMPLATE = "Linux by Zabbix agent"
CPU_TRIGGER = "Luma lab: CPU above {$LUMA.CPU.MAX}% for 1m"
TOKEN_NAME = "luma-readonly"
INGEST_ENV = "LUMA_INGEST_SECRET_ZABBIX_LAB"
TOKEN_ENV = "LUMA_CONNECTOR_SECRET_ZABBIX_LAB"


class Rpc(Protocol):
    def __call__(self, method: str, params: Any) -> Any: ...


def http_rpc(url: str, *, auth: str | None = None, timeout: float = 15.0) -> Rpc:
    client = httpx.Client(timeout=timeout, follow_redirects=False)
    state = {"auth": auth, "id": 0}

    def call(method: str, params: Any) -> Any:
        state["id"] = int(state["id"] or 0) + 1
        headers = {"Content-Type": "application/json-rpc"}
        if state["auth"] and method not in {"user.login", "apiinfo.version"}:
            headers["Authorization"] = f"Bearer {state['auth']}"
        body = {"jsonrpc": "2.0", "method": method, "params": params, "id": state["id"]}
        response = client.post(url, json=body, headers=headers)
        data = response.json()
        if "error" in data:
            raise RuntimeError(f"zabbix {method} failed: {data['error'].get('data', '')[:200]}")
        result = data["result"]
        if method == "user.login":
            state["auth"] = result
        return result

    return call


def _one(items: list[dict[str, Any]], key: str) -> str | None:
    return str(items[0][key]) if items else None


def ensure_group(rpc: Rpc) -> str:
    found = rpc("hostgroup.get", {"filter": {"name": [GROUP]}, "output": ["groupid"]})
    return _one(found, "groupid") or str(rpc("hostgroup.create", {"name": GROUP})["groupids"][0])


def ensure_host(rpc: Rpc, host: str, agent_dns: str, group_id: str) -> str:
    found = rpc("host.get", {"filter": {"host": [host]}, "output": ["hostid"]})
    if found:
        return str(found[0]["hostid"])
    templates = rpc("template.get", {"filter": {"host": [TEMPLATE]}, "output": ["templateid"]})
    created = rpc(
        "host.create",
        {
            "host": host,
            "groups": [{"groupid": group_id}],
            "templates": [{"templateid": t["templateid"]} for t in templates],
            "interfaces": [
                {"type": 1, "main": 1, "useip": 0, "ip": "", "dns": agent_dns, "port": "10050"}
            ],
            "macros": [{"macro": "{$LUMA.CPU.MAX}", "value": "50"}],
        },
    )
    return str(created["hostids"][0])


def ensure_cpu_trigger(rpc: Rpc, host: str) -> str:
    found = rpc(
        "trigger.get",
        {"filter": {"description": [CPU_TRIGGER]}, "host": host, "output": ["triggerid"]},
    )
    if found:
        return str(found[0]["triggerid"])
    created = rpc(
        "trigger.create",
        {
            "description": CPU_TRIGGER,
            "expression": f"avg(/{host}/system.cpu.util,1m)>{{$LUMA.CPU.MAX}}",
            "priority": 4,
            "tags": [{"tag": "luma.metric", "value": "cpu.util"}],
        },
    )
    return str(created["triggerids"][0])


def ensure_reader(rpc: Rpc, group_id: str) -> tuple[str, str | None]:
    """Read-only user + API token. Returns (userid, new token or None when it already existed)."""
    groups = rpc("usergroup.get", {"filter": {"name": [READERS]}, "output": ["usrgrpid"]})
    usrgrp = _one(groups, "usrgrpid") or str(
        rpc(
            "usergroup.create",
            {"name": READERS, "hostgroup_rights": [{"id": group_id, "permission": 2}]},
        )["usrgrpids"][0]
    )
    users = rpc("user.get", {"filter": {"username": [READER_USER]}, "output": ["userid"]})
    userid = _one(users, "userid") or str(
        rpc(
            "user.create",
            {
                "username": READER_USER,
                "passwd": secrets.token_urlsafe(24) + "aA1!",
                "roleid": "1",
                "usrgrps": [{"usrgrpid": usrgrp}],
            },
        )["userids"][0]
    )
    tokens = rpc(
        "token.get", {"filter": {"name": [TOKEN_NAME]}, "userids": [userid], "output": ["tokenid"]}
    )
    if tokens:
        return userid, None
    tokenid = rpc("token.create", {"name": TOKEN_NAME, "userid": userid})["tokenids"][0]
    generated = rpc("token.generate", [tokenid])
    return userid, str(generated[0]["token"])


def ensure_media(rpc: Rpc, luma_url: str) -> tuple[str, str | None]:
    """Webhook media type. Returns (mediatypeid, new secret or None when it already existed)."""
    found = rpc("mediatype.get", {"filter": {"name": [MEDIA]}, "output": ["mediatypeid"]})
    if found:
        return str(found[0]["mediatypeid"]), None
    secret = secrets.token_urlsafe(48)
    script = files("luma.lab").joinpath("webhook.js").read_text(encoding="utf-8")
    params = {
        "url": luma_url,
        "secret": secret,
        "event_id": "{EVENT.ID}",
        "status": "{EVENT.STATUS}",
        "severity": "{EVENT.SEVERITY}",
        "host": "{HOST.HOST}",
        "name": "{EVENT.NAME}",
        "date": "{EVENT.DATE}",
        "time": "{EVENT.TIME}",
        "tags": "{EVENT.TAGSJSON}",
    }
    created = rpc(
        "mediatype.create",
        {
            "name": MEDIA,
            "type": 4,
            "script": script,
            "timeout": "10s",
            "parameters": [{"name": k, "value": v} for k, v in params.items()],
        },
    )
    return str(created["mediatypeids"][0]), secret


def ensure_action(rpc: Rpc, mediatype_id: str, group_id: str) -> str:
    admins = rpc("user.get", {"filter": {"username": ["Admin"]}, "output": ["userid"]})
    admin = str(admins[0]["userid"])
    rpc(
        "user.update",
        {
            "userid": admin,
            "medias": [
                {
                    "mediatypeid": mediatype_id,
                    "sendto": "luma",
                    "active": 0,
                    "severity": 63,
                    "period": "1-7,00:00-24:00",
                }
            ],
        },
    )
    found = rpc("action.get", {"filter": {"name": [ACTION]}, "output": ["actionid"]})
    if found:
        return str(found[0]["actionid"])
    operation = {
        "operationtype": 0,
        "opmessage": {"default_msg": 1, "mediatypeid": mediatype_id},
        "opmessage_usr": [{"userid": admin}],
    }
    created = rpc(
        "action.create",
        {
            "name": ACTION,
            "eventsource": 0,
            "esc_period": "1h",
            "filter": {
                "evaltype": 0,
                "conditions": [{"conditiontype": 0, "operator": 0, "value": group_id}],
            },
            "operations": [operation],
            "recovery_operations": [
                {
                    "operationtype": 0,
                    "opmessage": {"default_msg": 1, "mediatypeid": mediatype_id},
                    "opmessage_usr": [{"userid": admin}],
                }
            ],
        },
    )
    return str(created["actionids"][0])


DEFAULT_ADMIN_PASSWORD = "zabbix"


def login_admin(rpc: Rpc, new_password: str | None) -> bool:
    """Log in as Admin; on first run rotate the default password. Returns True if rotated."""
    if new_password is not None and len(new_password) < 16:
        raise SystemExit("ZBX_ADMIN_NEW_PASSWORD must have at least 16 characters")
    if new_password:
        try:
            rpc("user.login", {"username": "Admin", "password": new_password})
            return False
        except RuntimeError:
            pass
    rpc("user.login", {"username": "Admin", "password": DEFAULT_ADMIN_PASSWORD})
    if not new_password:
        return False
    admin = rpc("user.get", {"filter": {"username": ["Admin"]}, "output": ["userid"]})
    rpc(
        "user.update",
        {
            "userid": admin[0]["userid"],
            "current_passwd": DEFAULT_ADMIN_PASSWORD,
            "passwd": new_password,
        },
    )
    rpc("user.login", {"username": "Admin", "password": new_password})
    return True


def write_env(path: Path, values: dict[str, str]) -> None:
    current: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                current[key] = value
    current.update(values)
    content = "".join(f"{k}={v}\n" for k, v in sorted(current.items()))
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def setup(rpc: Rpc, *, host: str, agent_dns: str, luma_url: str) -> dict[str, str]:
    group = ensure_group(rpc)
    ensure_host(rpc, host, agent_dns, group)
    ensure_cpu_trigger(rpc, host)
    _, token = ensure_reader(rpc, group)
    media, secret = ensure_media(rpc, luma_url)
    ensure_action(rpc, media, group)
    generated: dict[str, str] = {}
    if token:
        generated[TOKEN_ENV] = token
    if secret:
        generated[INGEST_ENV] = secret
    return generated


def main() -> None:  # pragma: no cover - exercised against the lab Zabbix
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--zabbix-url", default=os.getenv("ZBX_API_URL", "http://zabbix-web:8080/api_jsonrpc.php")
    )
    parser.add_argument("--host", default=os.getenv("LUMA_LAB_HOST", "luma-lab-host"))
    parser.add_argument("--agent-dns", default=os.getenv("LUMA_LAB_AGENT_DNS", "zabbix-agent"))
    parser.add_argument("--luma-url", default=os.environ.get("LUMA_LAB_WEBHOOK_URL", ""))
    parser.add_argument("--env-out", type=Path, required=True)
    args = parser.parse_args()
    if not args.luma_url:
        raise SystemExit("LUMA_LAB_WEBHOOK_URL is required")
    rpc = http_rpc(args.zabbix_url)
    new_password = os.getenv("ZBX_ADMIN_NEW_PASSWORD") or None
    for attempt in range(1, 31):  # the server may still be importing its schema
        try:
            login_admin(rpc, new_password)
            break
        except (RuntimeError, httpx.HTTPError, ValueError) as error:
            if attempt == 30:
                raise SystemExit(f"zabbix API not ready: {type(error).__name__}") from None
            time.sleep(10)
    generated = setup(rpc, host=args.host, agent_dns=args.agent_dns, luma_url=args.luma_url)
    if generated:
        write_env(args.env_out, generated)
    print(json.dumps({"written": sorted(generated), "env_file": str(args.env_out)}))


if __name__ == "__main__":  # pragma: no cover
    main()
