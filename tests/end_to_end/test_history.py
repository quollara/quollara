"""The plan's queries over saved run records, as a store would run them.

Four days of order deliveries, one file per day, checked a day at a time:
a quantity out of range, a missing value, a missing delivery and its
recovery with an invalid value, and a day run twice, the second time with
a relaxed bound and reworded description. Saved documents become tables,
and plain SQL answers each question; every expected row is worked out by
hand from the deliveries below.
"""

import json
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

import quollara as qa
from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime

DELIVERIES = {
    # day: rows of (order_id, quantity, status)
    "2025-01-01": [
        (1, "5", "new"),
        (2, "20", "paid"),
        (3, "250", "paid"),
        (4, "30", "new"),
    ],
    "2025-01-02": [(5, "10", "paid"), (6, "", "new")],
    "2025-01-03": [(7, "x", "paid")],
    "2025-01-04": [(8, "150", "lost"), (9, "40", "paid")],
}


def deliver(folder: Path, day: str) -> Path:
    path = folder / f"orders-{day}.csv"
    lines = ["day,order_id,quantity,status"]
    lines += [f"{day},{o},{q},{s}" for o, q, s in DELIVERIES[day]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run(
    path: Path, day: str, *, high: int = 100, words: str = "status is known"
) -> Any:
    suite = qa.Suite(
        "orders_daily",
        dataset=qa.sources.File(
            path,
            format=qa.formats.Csv(schema={"day": pa.date32(), "quantity": pa.int64()}),
            name="orders",
        ),
        checks=[
            qa.rules.NotNull("order_id"),
            qa.rules.Between("quantity", 1, high, name="quantity_range"),
            qa.rules.InSet("status", ["new", "paid"], description=words),
        ],
        where=ir.col("day").eq(date.fromisoformat(day)),
    )
    return json.loads(qa.report.to_json(qa.run(suite, runtime=PolarsRuntime())))


@pytest.fixture(scope="module")
def history(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    folder = tmp_path_factory.mktemp("deliveries")
    saved = [
        run(deliver(folder, "2025-01-01"), "2025-01-01"),
        run(deliver(folder, "2025-01-02"), "2025-01-02"),
        run(folder / "orders-2025-01-03.csv", "2025-01-03"),  # not delivered yet
        run(deliver(folder, "2025-01-03"), "2025-01-03"),
        run(deliver(folder, "2025-01-04"), "2025-01-04"),
        run(
            folder / "orders-2025-01-04.csv",
            "2025-01-04",
            high=300,
            words="status is new or paid",
        ),
    ]
    tables = qa.records.to_tables(saved)
    database = sqlite3.connect(":memory:")
    database.execute(
        "CREATE TABLE runs (run_id, suite, slice, status, started_at, rows_read, "
        "fingerprint, error_step, error_type)"
    )
    database.executemany(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                row["run_id"],
                row["suite"],
                row["slice"],
                row["status"],
                row["started_at"].isoformat(),
                row["rows_read"],
                row["source_fingerprint"],
                row["error_step"],
                row["error_type"],
            )
            for row in tables["runs"].to_pylist()
        ],
    )
    columns = [
        "run_id",
        "check_id",
        "check_version",
        "description",
        "status",
        "applies_to",
        "passing",
        "failing",
        "skipped",
        "invalid",
    ]
    database.execute(f"CREATE TABLE check_results ({', '.join(columns)})")
    database.executemany(
        f"INSERT INTO check_results VALUES ({', '.join('?' * len(columns))})",
        [
            tuple(row.values())
            for row in tables["check_results"].select(columns).to_pylist()
        ],
    )
    database.execute(
        "CREATE TABLE check_definitions "
        "(check_version, rule_type, revision, definition)"
    )
    database.executemany(
        "INSERT INTO check_definitions VALUES (?, ?, ?, ?)",
        [tuple(row.values()) for row in tables["check_definitions"].to_pylist()],
    )
    # Each day's newest run: what a store shows as the state of that day.
    database.execute(
        "CREATE VIEW latest_runs AS SELECT * FROM ("
        "  SELECT *, ROW_NUMBER() OVER ("
        "    PARTITION BY suite, slice ORDER BY started_at DESC) AS newest,"
        "  COUNT(*) OVER (PARTITION BY suite, slice) AS attempts FROM runs)"
        " WHERE newest = 1"
    )
    yield database
    database.close()


class TestRunHistory:
    def test_a_run_is_audited_check_by_check(self, history: sqlite3.Connection) -> None:
        # Q1: the latest run of 4 January.
        rows = history.execute(
            "SELECT c.check_id, c.status, c.applies_to, c.passing, c.failing, "
            "c.skipped, c.invalid FROM check_results c JOIN latest_runs r "
            "USING (run_id) WHERE json_extract(r.slice, '$.day') = '2025-01-04' "
            "ORDER BY c.check_id"
        ).fetchall()

        assert rows == [
            ("in_set:status", "failed", 2, 1, 1, 0, 0),
            ("not_null:order_id", "passed", 2, 2, 0, 0, 0),
            ("quantity_range", "passed", 2, 2, 0, 0, 0),
        ]

    def test_each_day_has_its_latest_state_and_its_attempts(
        self, history: sqlite3.Connection
    ) -> None:
        # Q2: the state of each day.
        rows = history.execute(
            "SELECT json_extract(slice, '$.day'), status, rows_read, attempts "
            "FROM latest_runs ORDER BY 1"
        ).fetchall()

        assert rows == [
            ("2025-01-01", "failed", 4, 1),
            ("2025-01-02", "passed", 2, 1),
            ("2025-01-03", "failed", 1, 2),
            ("2025-01-04", "failed", 2, 2),
        ]

    def test_a_check_trends_day_by_day_with_the_bound_it_used(
        self, history: sqlite3.Connection
    ) -> None:
        # Q3: one check over the days, with each run's bound from its definition.
        rows = history.execute(
            "SELECT json_extract(r.slice, '$.day'), "
            "json_extract(d.definition, '$.fields.high'), "
            "c.passing, c.failing, c.skipped, c.invalid, c.status "
            "FROM check_results c JOIN latest_runs r USING (run_id) "
            "JOIN check_definitions d USING (check_version) "
            "WHERE c.check_id = 'quantity_range' ORDER BY 1"
        ).fetchall()

        assert rows == [
            ("2025-01-01", 100, 3, 1, 0, 0, "failed"),
            ("2025-01-02", 100, 1, 0, 1, 0, "passed"),
            ("2025-01-03", 100, 0, 0, 0, 1, "failed"),
            ("2025-01-04", 300, 2, 0, 0, 0, "passed"),
        ]

    def test_a_pooled_share_weighs_each_day_by_its_rows(
        self, history: sqlite3.Connection
    ) -> None:
        # Q4: rows not passing under the original bound, 1 to 3 January:
        # 1 of 4, 0 of 1 and 1 of 1. Pooled, 2 of 6; averaged by day, 5/12.
        pooled, averaged = history.execute(
            "SELECT round(SUM(c.failing + c.invalid) * 1.0 "
            "             / SUM(c.passing + c.failing + c.invalid), 4), "
            "       round(AVG((c.failing + c.invalid) * 1.0 "
            "             / (c.passing + c.failing + c.invalid)), 4) "
            "FROM check_results c JOIN latest_runs r USING (run_id) "
            "JOIN check_definitions d USING (check_version) "
            "WHERE c.check_id = 'quantity_range' "
            "AND json_extract(d.definition, '$.fields.high') = 100"
        ).fetchone()

        assert (pooled, averaged) == (0.3333, 0.4167)

    def test_recurrence_counts_the_days_each_check_did_not_pass(
        self, history: sqlite3.Connection
    ) -> None:
        # Q5: per check, over each day's latest run; versions over every run.
        rows = history.execute(
            "SELECT c.check_id, COUNT(*), "
            "SUM(c.status != 'passed'), "
            "(SELECT COUNT(DISTINCT a.check_version) FROM check_results a "
            " WHERE a.check_id = c.check_id), "
            "MIN(CASE WHEN c.status != 'passed' "
            "    THEN json_extract(r.slice, '$.day') END), "
            "MAX(CASE WHEN c.status != 'passed' "
            "    THEN json_extract(r.slice, '$.day') END) "
            "FROM check_results c JOIN latest_runs r USING (run_id) "
            "GROUP BY c.check_id ORDER BY c.check_id"
        ).fetchall()

        assert rows == [
            ("in_set:status", 4, 1, 1, "2025-01-04", "2025-01-04"),
            ("not_null:order_id", 4, 0, 1, None, None),
            ("quantity_range", 4, 2, 2, "2025-01-01", "2025-01-03"),
        ]

    def test_two_runs_of_a_day_say_whether_the_rule_or_the_data_changed(
        self, history: sqlite3.Connection
    ) -> None:
        # Q6: the two runs of 4 January, check by check.
        rows = history.execute(
            "WITH day AS (SELECT run_id, fingerprint, ROW_NUMBER() OVER "
            "  (ORDER BY started_at) AS attempt FROM runs "
            "  WHERE json_extract(slice, '$.day') = '2025-01-04') "
            "SELECT a.check_id, a.check_version = b.check_version, "
            "first.fingerprint = second.fingerprint, a.failing, b.failing, "
            "a.status, b.status "
            "FROM day first JOIN day second "
            "ON first.attempt = 1 AND second.attempt = 2 "
            "JOIN check_results a ON a.run_id = first.run_id "
            "JOIN check_results b ON b.run_id = second.run_id "
            "AND b.check_id = a.check_id ORDER BY a.check_id"
        ).fetchall()

        assert rows == [
            ("in_set:status", 1, 1, 1, 1, "failed", "failed"),
            ("not_null:order_id", 1, 1, 0, 0, "passed", "passed"),
            ("quantity_range", 0, 1, 1, 0, "failed", "passed"),
        ]

    def test_an_unread_delivery_and_its_recovery_share_their_day(
        self, history: sqlite3.Connection
    ) -> None:
        # Q7: a run that read nothing, and the day's later state.
        rows = history.execute(
            "SELECT json_extract(f.slice, '$.day'), f.error_step, f.error_type, "
            "f.rows_read, l.status, l.rows_read FROM runs f "
            "JOIN latest_runs l ON l.suite = f.suite AND l.slice = f.slice "
            "WHERE f.error_type IS NOT NULL"
        ).fetchall()

        assert rows == [("2025-01-03", "read", "not_found", None, "failed", 1)]

    def test_rewording_keeps_the_version(self, history: sqlite3.Connection) -> None:
        # Q8: two descriptions of one check, one definition.
        rows = history.execute(
            "SELECT COUNT(DISTINCT description), COUNT(DISTINCT check_version) "
            "FROM check_results WHERE check_id = 'in_set:status'"
        ).fetchall()

        assert rows == [(2, 1)]
