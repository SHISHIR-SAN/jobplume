"""Minimal Turso/libSQL HTTP client (v2 pipeline), stdlib + requests.

Used by the daily GitHub Actions scan to mirror results to the database the
dashboard reads. Deliberately tiny: no ORM, no client library, one POST per
batch. Local runs keep using fast sqlite3.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import requests

TIMEOUT = 30


class TursoError(RuntimeError):
    pass


def encode(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        # libSQL's v2 protocol requires float values as JSON *numbers* (f64).
        # Encoding repr(value) sends a JSON string and the whole pipeline is
        # rejected with: invalid type: string "20.0", expected f64.
        if not math.isfinite(value):
            return {"type": "null"}
        return {"type": "float", "value": value}
    return {"type": "text", "value": str(value)}


def decode(cell: dict[str, Any]) -> Any:
    kind = cell.get("type")
    if kind == "null":
        return None
    value = cell.get("value")
    if kind in ("integer", "float"):
        try:
            return float(value) if kind == "float" else int(value)
        except (TypeError, ValueError):
            return value
    return value


def payload(statements: Sequence[tuple[str, Sequence[Any]]]) -> dict[str, Any]:
    requests_: list[dict[str, Any]] = []
    for sql, args in statements:
        requests_.append({
            "type": "execute",
            "stmt": {"sql": sql, "args": [encode(a) for a in args]},
        })
    requests_.append({"type": "close"})
    return {"requests": requests_}


@dataclass
class Result:
    columns: list[str]
    rows: list[dict[str, Any]]
    affected: int


def parse(payload_json: dict[str, Any], count: int) -> list[Result]:
    results = payload_json.get("results") or []
    out: list[Result] = []
    for item in results[:count]:
        if item.get("type") == "error":
            message = (item.get("error") or {}).get("message") or "unknown turso error"
            raise TursoError(message)
        body = (item.get("response") or {}).get("result") or {}
        columns = [c.get("name") for c in body.get("cols") or []]
        rows = [
            {columns[i]: decode(cell) for i, cell in enumerate(cells)}
            for cells in body.get("rows") or []
        ]
        out.append(Result(columns, rows, int(body.get("affected_row_count") or 0)))
    return out


def endpoint(url: str) -> str:
    value = url.strip()
    for prefix in ("libsql://", "wss://"):
        if value.startswith(prefix):
            value = "https://" + value[len(prefix):]
    value = value.rstrip("/")
    if not value.endswith("/v2/pipeline"):
        value += "/v2/pipeline"
    return value


class TursoClient:
    def __init__(self, url: str, token: str, session: requests.Session | None = None):
        self.url = endpoint(url)
        self.token = token
        self.session = session or requests.Session()

    def batch(self, statements: Sequence[tuple[str, Sequence[Any]]],
              chunk: int = 80) -> list[Result]:
        """Execute statements in chunks. Returns results for the data statements."""
        all_results: list[Result] = []
        items = list(statements)
        for start in range(0, len(items), chunk):
            part = items[start:start + chunk]
            response = self.session.post(
                self.url,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                },
                data=json.dumps(payload(part)),
                timeout=TIMEOUT,
            )
            text = response.text
            if response.status_code != 200:
                raise TursoError(f"turso HTTP {response.status_code}: {text[:300]}")
            try:
                data = json.loads(text)
            except ValueError as e:
                raise TursoError(f"turso non-JSON: {text[:300]}") from e
            all_results.extend(parse(data, len(part)))
        return all_results

    def execute(self, sql: str, args: Iterable[Any] = ()) -> Result:
        results = self.batch([(sql, tuple(args))])
        return results[0] if results else Result([], [], 0)

    def rows(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return self.execute(sql, args).rows

    def close(self) -> None:
        self.session.close()
