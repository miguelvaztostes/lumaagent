"""Mock Zabbix JSON-RPC server shared by contract tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

URL = "https://zabbix.lab.example/api_jsonrpc.php"
TOKEN = "lab-token-0123456789"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
T0 = int((NOW - timedelta(minutes=10)).timestamp())

Handler = Callable[[dict[str, Any]], Any]


@dataclass
class FakeZabbix:
    version: str = "7.0.12"
    hosts: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "hostid": "10084",
                "host": "lente-web-01",
                "name": "Lente Web 01",
                "status": "0",
                "maintenance_status": "0",
            }
        ]
    )
    items: list[dict[str, Any]] = field(
        default_factory=lambda: [{"itemid": "4242", "value_type": "0", "units": "%"}]
    )
    history: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"clock": str(T0 + 10), "value": "90.0"},
            {"clock": str(T0 + 30), "value": "94.0"},
            {"clock": str(T0 + 130), "value": "97.5"},
            {"clock": str(T0 + 140), "value": "inf"},
        ]
    )
    trends: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"clock": str(T0), "value_avg": "50", "value_min": "10", "value_max": "99"}
        ]
    )
    problems: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "eventid": "9001",
                "name": "CPU high",
                "severity": "4",
                "clock": str(T0),
                "r_clock": "0",
            },
            {
                "eventid": "9000",
                "name": "Disk almost full",
                "severity": "5",
                "clock": str(T0 + 60),
                "r_clock": str(T0 + 120),
            },
        ]
    )
    templates: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "templateid": "10001",
                "name": "Linux by Zabbix agent",
                "vendor_name": "Zabbix",
                "vendor_version": "7.0-2",
            },
            {"templateid": "20001", "name": "Lente App", "vendor_name": "", "vendor_version": ""},
        ]
    )
    triggers: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "triggerid": "1",
                "description": "High CPU utilization",
                "priority": "4",
                "status": "0",
                "value": "1",
            },
            {
                "triggerid": "2",
                "description": "Disk space is low",
                "priority": "2",
                "status": "1",
                "value": "0",
            },
        ]
    )
    overrides: dict[str, Handler] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        method = body["method"]
        if method in self.overrides:
            result = self.overrides[method](body)
            if isinstance(result, httpx.Response):
                return result
        else:
            defaults: dict[str, Any] = {
                "apiinfo.version": self.version,
                "host.get": self.hosts,
                "item.get": self.items,
                "history.get": self.history,
                "trend.get": self.trends,
                "problem.get": self.problems,
                "template.get": self.templates,
                "trigger.get": self.triggers,
            }
            result = defaults[method]
        return httpx.Response(200, json={"jsonrpc": "2.0", "result": result, "id": body["id"]})

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]
