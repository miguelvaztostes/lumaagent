"""Server-side LogQL templates.

The model only names a template key. The server builds one label matcher from the resource's
registered ``external_id`` (escaped as a LogQL string literal) and appends a fixed line filter.
No text from a request ever reaches LogQL.
"""

import re

from luma.connectors.prometheus.catalog import SAFE_EXTERNAL_ID, promql_string

SELECTOR = "__LUMA_SELECTOR__"
DEFAULT_TARGET_LABEL = "host"
SAFE_LABEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")

DEFAULT_LOG_CATALOG: dict[str, str] = {
    "errors": f'{{{SELECTOR}}} |~ "(?i)(error|exception|fatal|panic|critical|traceback)"',
    "warnings": f'{{{SELECTOR}}} |~ "(?i)(warn|warning|deprecated|retry)"',
    "oom": f'{{{SELECTOR}}} |~ "(?i)(out of memory|oom-?kill|killed process|cannot allocate)"',
    "restarts": f'{{{SELECTOR}}} |~ "(?i)(restart|starting|started|shutting down|stopped)"',
    "timeouts": f'{{{SELECTOR}}} |~ "(?i)(timeout|timed out|deadline exceeded|connection refused)"',
    "recent": f"{{{SELECTOR}}}",
}


def selector_for(external_id: str, label: str = DEFAULT_TARGET_LABEL) -> str:
    if not SAFE_LABEL.fullmatch(label):
        raise ValueError("unsafe target label")
    if not SAFE_EXTERNAL_ID.fullmatch(external_id):
        raise ValueError("unsafe external id")
    return f"{label}={promql_string(external_id)}"


def render(template: str, external_id: str, label: str = DEFAULT_TARGET_LABEL) -> str:
    if not template.startswith(f"{{{SELECTOR}}}"):
        raise ValueError("template must start with the target selector")
    return template.replace(SELECTOR, selector_for(external_id, label), 1)
