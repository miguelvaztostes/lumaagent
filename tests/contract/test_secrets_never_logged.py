"""T18: credentials never reach logs, audit records, traces or error messages."""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from test_zabbix_connector import HOST, TENANT, WINDOW, Policies, Resolver, make
from zabbix_fake import NOW, TOKEN, URL

from luma.connectors.zabbix import ZabbixClient, ZabbixError
from luma.domain import InvestigationBudget
from luma.runtime.sinks import LoggingAuditSink
from luma.tools import ConnectorRegistry, InvocationContext, ToolBroker, ToolCall


def test_tool_run_with_debug_logging_never_prints_the_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    connector, _ = make()
    registry = ConnectorRegistry()
    registry.register(TENANT, connector)
    broker = ToolBroker(registry, Resolver(), Policies(), LoggingAuditSink(), clock=lambda: NOW)
    context = InvocationContext(
        tenant_id=TENANT,
        investigation_id=uuid4(),
        principal="investigator",
        deadline=NOW + timedelta(minutes=3),
        budget=InvestigationBudget(),
    )
    outcome = broker.invoke(
        context,
        ToolCall(
            tool="query_metric",
            resource_id=HOST,
            arguments={
                "metric": "cpu.util",
                "start": WINDOW.start.isoformat(),
                "end": WINDOW.end.isoformat(),
            },
        ),
    )
    assert outcome.decision.allowed
    assert any(r.name == "luma.audit" for r in caplog.records)
    assert TOKEN not in caplog.text
    assert TOKEN not in repr(connector) and TOKEN not in repr(outcome)


def test_server_echoing_the_token_does_not_leak_it_through_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    def echo(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        return httpx.Response(500, text=f"internal error, header was {auth}")

    client = ZabbixClient(URL, SecretStr(TOKEN), transport=httpx.MockTransport(echo))
    with pytest.raises(ZabbixError) as error:
        client.call("host.get", {"output": ["hostid"]})
    assert TOKEN not in str(error.value)
    assert TOKEN not in caplog.text
