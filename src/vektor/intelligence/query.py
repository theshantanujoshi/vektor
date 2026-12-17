"""Typed analytical operations and defense-in-depth bounded SQLite reads."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats

from vektor.intelligence.indexer import IntelligenceIndexer
from vektor.intelligence.schema import (
    ALLOWED_ANALYTICAL_VIEWS,
    AnalyticalQueryPlan,
    AnalyticalQueryResult,
    SqlQueryResult,
)
from vektor.practice.tombstones import lifecycle_operation_lock

# A deliberately small SQLite lexical grammar. Comments, bind parameters, blobs,
# unusual quoting and unknown punctuation fail closed; SQLite parses the resulting
# SELECT tree and its authorizer validates every resolved read, including CTEs.
_TOKEN = re.compile(
    r"\s+|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[A-Za-z_][A-Za-z_0-9]*|"
    r"\d+(?:\.\d+)?|<=|>=|<>|!=|[(),.*+/%=<>-]"
)
_FORBIDDEN = frozenset(
    {
        "insert",
        "update",
        "delete",
        "replace",
        "create",
        "drop",
        "alter",
        "attach",
        "detach",
        "pragma",
        "vacuum",
        "reindex",
        "analyze",
        "begin",
        "commit",
        "rollback",
        "savepoint",
        "release",
        "load_extension",
        "randomblob",
        "zeroblob",
        "writefile",
        "readfile",
        "into",
    }
)
_FUNCTIONS = frozenset(
    {
        "abs",
        "avg",
        "count",
        "min",
        "max",
        "sum",
        "total",
        "round",
        "coalesce",
        "ifnull",
        "nullif",
        "length",
        "lower",
        "upper",
        "substr",
        "substring",
        "typeof",
        "date",
        "datetime",
        "strftime",
        "julianday",
        "unixepoch",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
        "first_value",
        "last_value",
        "nth_value",
        "json_valid",
        "json_array_length",
    }
)


def _validate_sql(sql: str) -> str:
    if not isinstance(sql, str) or len(sql) > 20000:
        raise ValueError("SQL must be a SELECT of at most 20000 characters")
    tokens: list[str] = []
    pos = 0
    while pos < len(sql):
        if sql[pos : pos + 2] in {"--", "/*"}:
            raise ValueError("SQL comments are forbidden")
        match = _TOKEN.match(sql, pos)
        if not match:
            raise ValueError(
                "Unsupported SQL token (comments and stacked statements are forbidden)"
            )
        raw = match.group()
        if not raw.isspace():
            # Preserve literals as opaque tokens, unescape quoted identifiers.
            tokens.append(raw if raw.startswith("'") else raw.strip('"').replace('""', '"').lower())
        pos = match.end()
    if not tokens or tokens[0] not in {"select", "with"} or "select" not in tokens:
        raise ValueError("Only SELECT and WITH ... SELECT are allowed")
    allowed = ALLOWED_ANALYTICAL_VIEWS | {"intel_baselines", "intel_models"}
    for i, token in enumerate(tokens):
        reserved = token.strip("'").replace("''", "'").lower()
        if reserved in allowed and i + 1 < len(tokens) and tokens[i + 1] in {"as", "("}:
            raise ValueError("Reserved analytical source name")
        if token.startswith("'"):
            continue
        if token in _FORBIDDEN or token.startswith(("sqlite_", "pragma_")):
            raise ValueError(f"Forbidden SQL token: {token}")
        if (
            token.startswith("intel_")
            or token.startswith("v_active_")
            or token.startswith("v_trainable_")
        ) and token not in allowed:
            raise ValueError("Only curated analytical sources are available")
        # A CTE must never impersonate one of the trusted views/guard CTEs.
        if token in allowed and i + 1 < len(tokens) and tokens[i + 1] in {"as", "("}:
            raise ValueError("Reserved analytical source name")
        if token == "limit" and (i + 1 == len(tokens) or not tokens[i + 1].isdigit()):
            raise ValueError("LIMIT must be a nonnegative integer literal")
    return sql.strip()


_GUARDS = """intel_models AS MATERIALIZED (
    SELECT * FROM main.intel_models m WHERE stale=0 AND non_ml_count=0
    AND NOT EXISTS (SELECT 1 FROM json_each(m.training_run_ids_json) j
        WHERE NOT EXISTS (SELECT 1 FROM v_trainable_runs r WHERE r.run_id=j.value))),
intel_baselines AS MATERIALIZED (
    SELECT * FROM main.intel_baselines WHERE stale=0)"""


def _authorizer(
    action: int, arg1: str | None, arg2: str | None, database: str | None, origin: str | None
) -> int:
    if action in {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE}:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_OK if arg2 and arg2.lower() in _FUNCTIONS else sqlite3.SQLITE_DENY
    if action != sqlite3.SQLITE_READ or database not in {"main", None}:
        return sqlite3.SQLITE_DENY
    table = (arg1 or "").lower()
    trusted: dict[str, set[str]] = {
        "intel_runs": {"v_active_runs"},
        "intel_segments": {"v_active_segments"},
        "intel_hypotheses": {"v_active_hypotheses"},
        "intel_insights": {"v_active_insights"},
        "intel_anomalies": {"v_active_anomalies"},
        "intel_models": {"intel_models"},
        "intel_baselines": {"intel_baselines"},
    }
    if table in ALLOWED_ANALYTICAL_VIEWS:
        return sqlite3.SQLITE_OK
    if origin in trusted.get(table, set()):
        return sqlite3.SQLITE_OK
    if table == "json_each" and origin in {
        "intel_models",
        "v_active_hypotheses",
        "v_active_insights",
    }:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _finite(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


class AnalyticalQueryExecutor:
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.indexer = IntelligenceIndexer(self.base_dir)
        self.db_path = self.indexer.db_path

    def _connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"{self.db_path.as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        return conn

    def run_readonly_sql(
        self, sql: str, *, timeout_ms: int = 1500, max_rows: int = 250
    ) -> SqlQueryResult:
        sql = _validate_sql(sql)
        if not 1 <= timeout_ms <= 1500 or not 1 <= max_rows <= 250:
            raise ValueError("timeout_ms must be 1..1500 and max_rows 1..250")
        # Always bound the outer SELECT, independently of inner LIMIT/OFFSET/UNION.
        # An extra row detects truncation without returning it to the caller.
        inner = sql[4:].lstrip() if re.match(r"(?i)^with\b", sql) else None
        if inner is not None and re.match(r"(?i)^recursive\b", inner):
            inner = inner[9:].lstrip()
        guarded = f"WITH RECURSIVE {_GUARDS}, {inner}" if inner else f"WITH {_GUARDS} {sql}"
        statement = f"SELECT * FROM ({guarded}) LIMIT {max_rows + 1}"
        start = time.perf_counter()
        # Reconcile while fenced and hold the fence until fetch completes. Source
        # deletions/curations committed before this read cannot leave a stale leak.
        with lifecycle_operation_lock(self.base_dir):
            self.indexer.sync_incremental()
            with closing(self._connection()) as conn:
                # Compile trusted json_each views before installing a deny-all authorizer
                # would allow virtual-table schema initialization. No user SQL runs here.
                conn.execute("SELECT value FROM json_each('[]')").fetchall()
                conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
                conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
                conn.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 20)
                conn.set_authorizer(_authorizer)
                deadline = time.monotonic() + timeout_ms / 1000
                conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
                timer = threading.Timer(timeout_ms / 1000, conn.interrupt)
                timer.daemon = True
                timer.start()
                try:
                    cursor = conn.execute(statement)
                    rows = [dict(r) for r in cursor.fetchmany(max_rows + 1)]
                    columns = [c[0] for c in cursor.description or []]
                except sqlite3.Error as exc:
                    if "interrupted" in str(exc).lower():
                        raise TimeoutError("Analytical SQL exceeded its time budget") from exc
                    raise ValueError(f"Analytical SQL rejected: {exc}") from exc
                finally:
                    timer.cancel()
                    timer.join()
        return SqlQueryResult(
            columns=columns,
            rows=rows[:max_rows],
            row_count=min(len(rows), max_rows),
            truncated=len(rows) > max_rows,
            elapsed_ms=(time.perf_counter() - start) * 1000,
        )

    def run_plan(self, plan: AnalyticalQueryPlan) -> AnalyticalQueryResult:
        if plan.view not in ALLOWED_ANALYTICAL_VIEWS:
            raise ValueError("Unknown curated view")
        with lifecycle_operation_lock(self.base_dir):
            self.indexer.sync_incremental()
            with closing(self._connection()) as conn:
                view = (
                    "v_active_insights" if plan.operation == "retrieve_ml_insights" else plan.view
                )
                columns = {r[1] for r in conn.execute(f"PRAGMA table_info({view})")}
                requested = (
                    plan.metrics + plan.group_by + plan.variables
                    if plan.operation != "retrieve_ml_insights"
                    else []
                )
                if plan.order_by:
                    requested.append(plan.order_by)
                if not set(requested + list(plan.filters)) <= columns:
                    raise ValueError("Unknown analytical column")
                where, params = [], []
                for key, value in plan.filters.items():
                    if isinstance(value, list):
                        where.append(f"{key} IN ({','.join('?' for _ in value)})")
                        params.extend(value)
                    else:
                        where.append(f"{key}=?")
                        params.append(value)
                if plan.run_ids:
                    if "run_id" not in columns:
                        raise ValueError("This view has no run_id")
                    where.append(f"run_id IN ({','.join('?' for _ in plan.run_ids)})")
                    params.extend(plan.run_ids)
                clause = " WHERE " + " AND ".join(where) if where else ""
                order = plan.order_by or (
                    "created_at" if "created_at" in columns else sorted(columns)[0]
                )
                if plan.operation == "query_metrics":
                    selected = plan.group_by + [
                        f"{plan.aggregate}({m}) AS {m}" if plan.aggregate else m
                        for m in plan.metrics
                    ]
                    group = f" GROUP BY {','.join(plan.group_by)}" if plan.group_by else ""
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT {','.join(selected)} FROM {view}{clause}{group} "
                            f"ORDER BY {order} {'DESC' if plan.descending else 'ASC'} LIMIT ?",
                            [*params, plan.limit],
                        )
                    ]
                else:
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM {view}{clause} ORDER BY {order} "
                            f"{'DESC' if plan.descending else 'ASC'},1 LIMIT ?",
                            [*params, plan.limit],
                        )
                    ]
        result = AnalyticalQueryResult(
            operation=plan.operation,
            rows=rows,
            supporting_run_ids=list(dict.fromkeys(r["run_id"] for r in rows if "run_id" in r)),
        )
        if plan.operation == "compute_trend_and_consistency":
            result.metrics = self._trend(rows, plan)
        elif plan.operation == "compute_variable_associations":
            result.evidence_type = "statistical_association"
            result.disclaimer = (
                "Statistical association does not establish causation. "
                "Unmeasured confounding may remain."
            )
            result.metrics = self._associations(rows, plan)
        elif plan.operation == "compare_runs":
            if len({r.get("comparability_key") for r in rows}) > 1:
                raise ValueError("Runs must share a comparability key")
            result.metrics = {
                m: {"min": min(v), "max": max(v), "range": max(v) - min(v)}
                for m in plan.metrics
                if (v := [float(r[m]) for r in rows if r[m] is not None])
            }
        return result

    @staticmethod
    def _trend(rows: list[dict[str, Any]], plan: AnalyticalQueryPlan) -> dict[str, Any]:
        # ORDER/LIMIT select the requested cohort; direction must not reverse time.
        def chronological(row):
            raw = row.get("created_at")
            if raw is None:
                return (datetime.min.replace(tzinfo=UTC), str(row.get("run_id", "")))
            date = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return (date.replace(tzinfo=date.tzinfo or UTC), str(row.get("run_id", "")))

        rows = sorted(rows, key=chronological)
        output: dict[str, Any] = {}
        for metric in plan.metrics:
            y = np.asarray([r[metric] for r in rows if r[metric] is not None], dtype=float)
            y = y[np.isfinite(y)]
            if len(y) < 3:
                output[metric] = {"sample_count": len(y), "insufficient_data": True}
                continue
            slope = stats.theilslopes(y, np.arange(len(y)))
            tau = stats.kendalltau(np.arange(len(y)), y)
            windows = [y[max(0, i - plan.window + 1) : i + 1] for i in range(len(y))]
            output[metric] = {
                "sample_count": len(y),
                "theil_slope": _finite(slope.slope),
                "slope_low": _finite(slope.low_slope),
                "slope_high": _finite(slope.high_slope),
                "kendall_tau": _finite(tau.statistic),
                "p_value": _finite(tau.pvalue),
                "median": float(np.median(y)),
                "best_vs_median_gap": float(np.median(y) - np.min(y)),
                "rolling_mad": [float(np.median(abs(w - np.median(w)))) for w in windows],
                "rolling_iqr": [
                    float(np.percentile(w, 75) - np.percentile(w, 25)) for w in windows
                ],
            }
        return output

    @staticmethod
    def _associations(rows: list[dict[str, Any]], plan: AnalyticalQueryPlan) -> dict[str, Any]:
        variables = plan.variables or plan.metrics
        if len(variables) != 2:
            raise ValueError("Associations require exactly two variables")
        x_key, y_key = variables
        clean = [
            r
            for r in rows
            if all(r.get(k) is not None and np.isfinite(float(r[k])) for k in variables)
        ]
        if len({r.get("comparability_key") for r in clean}) > 1:
            raise ValueError("Associations require comparable runs")
        if len(clean) < 5:
            return {"sample_count": len(clean), "insufficient_data": True}
        x, y = (np.asarray([r[k] for r in clean], dtype=float) for k in variables)
        controls = [np.ones(len(clean))]
        controlled = []
        if "entry_speed_kmh" not in variables and all(
            r.get("entry_speed_kmh") is not None for r in clean
        ):
            controls.append(np.asarray([r["entry_speed_kmh"] for r in clean], dtype=float))
            controlled.append("entry_speed_kmh")
        sessions = sorted({str(r.get("session_id")) for r in clean})
        for session in sessions[1:]:
            controls.append(
                np.asarray([str(r.get("session_id")) == session for r in clean], dtype=float)
            )
        if len(sessions) > 1:
            controlled.append("session_id")
        if plan.method == "spearman":
            x, y = stats.rankdata(x), stats.rankdata(y)
            controls = [controls[0], *[stats.rankdata(c) for c in controls[1:]]]
        design = np.column_stack(controls)
        rank = int(np.linalg.matrix_rank(design))
        df = len(clean) - rank - 1
        if df <= 0:
            return {"sample_count": len(clean), "insufficient_data": True, "controls": controlled}
        rx = x - design @ np.linalg.lstsq(design, x, rcond=None)[0]
        ry = y - design @ np.linalg.lstsq(design, y, rcond=None)[0]
        if np.std(rx) < 1e-10 or np.std(ry) < 1e-10:
            return {
                "sample_count": len(clean),
                "coefficient": None,
                "p_value": None,
                "controls": controlled,
                "degenerate": True,
            }
        coefficient = float(np.clip(np.corrcoef(rx, ry)[0, 1], -1, 1))
        p = (
            0.0
            if abs(coefficient) >= 1
            else float(2 * stats.t.sf(abs(coefficient) * np.sqrt(df / (1 - coefficient**2)), df))
        )
        return {
            "sample_count": len(clean),
            "coefficient": coefficient,
            "p_value": p,
            "controls": controlled,
            "method": f"partial_{plan.method}",
            "degrees_of_freedom": df,
        }
