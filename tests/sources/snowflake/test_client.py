from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import pyarrow as pa
import pytest
from snowflake.connector import errors

from quollara.core import engine_jobs
from quollara.core.errors import (
    DatasetNotFoundError,
    ErrorType,
    ExecutionError,
    SourceError,
)
from quollara.core.result import Consistency, Step
from quollara.core.sql import SqlParameter, SqlQuery, SqlQueryError
from quollara.sources import Snowflake
from quollara.sources.snowflake._client import _failure, _text

AT = datetime(2026, 11, 12, 6, 0, 4, tzinfo=UTC)
ALTERED = datetime(2026, 11, 12, 5, 30, tzinfo=UTC)


class FakeCursor:
    def __init__(self, server: "FakeSnowflake") -> None:
        self.server = server
        self.description: list[tuple[str]] | None = None
        self.sfqid: str | None = None
        self._rows: list[dict[str, Any]] = []

    def execute(self, text: str, values: tuple[Any, ...] | None = None) -> None:
        server = self.server
        server.statements.append((text, values))
        if server.unreachable:
            raise errors.OperationalError(msg="no route", errno=250001)
        server.count += 1
        self.sfqid = f"01b-{server.count}"
        for word, failure in server.failures.items():
            if word in text:
                raise failure
        rows: list[dict[str, Any]]
        if "CURRENT_DATABASE()" in text:
            rows = [{"db": "SALES", "sch": "RAW", "version": "9.38.1"}]
        elif "INFORMATION_SCHEMA.TABLES" in text:
            rows = server.table
            if server.altered_later is not None and server.table_reads:
                rows = [{**row, "altered": server.altered_later} for row in rows]
            server.table_reads += 1
        elif "INFORMATION_SCHEMA.COLUMNS" in text:
            rows = server.columns
        elif "CURRENT_TIMESTAMP()" in text:
            rows = [{"n": 3, "at": AT}]
        elif "COUNT_IF" in text:
            rows = [{f"c{i}": n for i, n in enumerate(server.guarded)}]
        elif text.startswith("SELECT"):
            rows = server.rows
        else:
            rows = []
        self._rows = rows
        self.description = [(name,) for name in rows[0]] if rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [tuple(row.values()) for row in self._rows]

    def close(self) -> None:
        pass


class FakeSnowflake:
    """A Snowflake connection that answers the client from fixed rows."""

    def __init__(self) -> None:
        self.table: list[dict[str, Any]] = [
            {"kind": "BASE TABLE", "retention": 1, "altered": ALTERED}
        ]
        # Set, the table changes after its metadata is first read.
        self.altered_later: datetime | None = None
        self.table_reads = 0
        self.columns: list[dict[str, Any]] = [
            {
                "name": "ID",
                "type": "NUMBER",
                "precision": 38,
                "scale": 0,
                "datetime_precision": None,
                "nullable": "NO",
            }
        ]
        self.rows: list[dict[str, Any]] = [{"ID": 1}]
        self.guarded: list[int] = [0]
        self.failures: dict[str, BaseException] = {}
        self.unreachable = False
        self.statements: list[tuple[str, Any]] = []
        self.count = 0
        self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def server() -> FakeSnowflake:
    return FakeSnowflake()


def table(server: FakeSnowflake, **kwargs: Any) -> Any:
    return Snowflake(connect=lambda: server).table("ORDERS", **kwargs)


class TestOpenTable:
    def test_pins_every_query_to_one_statement(self, server: FakeSnowflake) -> None:
        with table(server).open_sql() as relation:
            pin = next(t for t, _ in server.statements if "CURRENT_TIMESTAMP()" in t)
            assert pin == (
                'SELECT COUNT(*) AS "n", CURRENT_TIMESTAMP() AS "at" '
                'FROM "SALES"."RAW"."ORDERS"'
            )
            statement = relation.snapshot.details["statement"]
            assert relation.source.text == (
                f'(SELECT "ID" FROM "SALES"."RAW"."ORDERS" AT(STATEMENT => '
                f"'{statement}')) AS _quollara_rows"
            )
            assert relation.snapshot.consistency is Consistency.TIME_TRAVEL
            assert relation.snapshot.data_as_of == AT
            assert relation.snapshot.name == "snowflake://SALES/RAW/ORDERS"
        assert "TIMEZONE = 'UTC'" in server.statements[0][0]
        assert server.closed

    def test_says_when_the_table_last_changed(self, server: FakeSnowflake) -> None:
        with table(server).open_sql() as relation:
            assert relation.snapshot.modified_at == ALTERED

    def test_a_change_while_pinning_leaves_the_time_unknown(
        self, server: FakeSnowflake
    ) -> None:
        server.altered_later = ALTERED.replace(minute=31)

        with table(server).open_sql() as relation:
            assert relation.snapshot.modified_at is None
            assert relation.snapshot.data_as_of == AT

    def test_names_its_own_database_and_schema(self, server: FakeSnowflake) -> None:
        with table(server, database="ARCHIVE", schema="OLD").open_sql() as relation:
            assert '"ARCHIVE"."OLD"."ORDERS"' in relation.source.text

    def test_flags_values_its_arrow_type_cannot_hold(
        self, server: FakeSnowflake
    ) -> None:
        server.guarded = [2]

        with table(server).open_sql() as relation:
            assert set(relation.invalid_values) == {"ID"}
            invalid = relation.invalid_values["ID"]
            assert invalid.values.expected == "a whole number that fits signed Int64"
            assert "_quollara_guarded" in relation.source.text

    def test_a_table_not_there_is_not_found(self, server: FakeSnowflake) -> None:
        server.table = []

        with (
            pytest.raises(DatasetNotFoundError, match=r"no table SALES\.RAW\.ORDERS"),
            table(server).open_sql(),
        ):
            pass

    @pytest.mark.parametrize(
        "found",
        [{"kind": "VIEW", "retention": None}, {"kind": "BASE TABLE", "retention": 0}],
    )
    def test_refuses_a_relation_without_time_travel(
        self, server: FakeSnowflake, found: dict[str, Any]
    ) -> None:
        server.table = [found]

        with (
            pytest.raises(SourceError, match="without Time Travel") as refused,
            table(server).open_sql(),
        ):
            pass
        assert refused.value.error_type is ErrorType.NOT_SUPPORTED


class TestRelation:
    def test_a_rejected_query_fails_only_itself(self, server: FakeSnowflake) -> None:
        with table(server).open_sql() as relation:
            server.failures["1/0"] = errors.ProgrammingError(
                msg="quotes the data", errno=100051, sqlstate="22012"
            )
            with pytest.raises(SqlQueryError, match="Snowflake reported 100051"):
                relation.query(SqlQuery("SELECT 1/0"))
            del server.failures["1/0"]
            assert relation.query(SqlQuery("SELECT * FROM t")) == server.rows

    def test_every_query_is_the_runs_work_by_its_snowflake_query_id(
        self, server: FakeSnowflake
    ) -> None:
        with (
            engine_jobs.recording("run-1") as log,
            table(server).open_sql() as relation,
        ):
            log.step = Step.COMPUTE
            relation.query(SqlQuery("SELECT 1"))
            server.failures["1/0"] = errors.ProgrammingError(
                msg="quotes the data", errno=100051, sqlstate="22012"
            )
            with pytest.raises(SqlQueryError):
                relation.query(SqlQuery("SELECT 1/0"))

        assert [job.job_id for job in log.jobs] == [
            f"01b-{n}" for n in range(1, server.count + 1)
        ]
        # The session, the table, its columns and the pinned moment; then
        # the check query, and the one Snowflake rejected.
        assert [job.step for job in log.jobs] == [Step.READ] * (server.count - 2) + [
            Step.COMPUTE,
            Step.COMPUTE,
        ]

    def test_a_query_snowflake_never_accepted_has_no_id(
        self, server: FakeSnowflake
    ) -> None:
        server.unreachable = True

        with (
            engine_jobs.recording("run-1") as log,
            pytest.raises(SourceError),
            table(server).open_sql(),
        ):
            pytest.fail("a read without a connection must not open")

        assert server.statements
        assert log.jobs == ()

    def test_binds_parameters_and_keeps_other_percent_signs(
        self, server: FakeSnowflake
    ) -> None:
        with table(server).open_sql() as relation:
            relation.query(
                SqlQuery(
                    "SELECT '%' FROM t WHERE x > \x01p0\x01",
                    (SqlParameter("p0", 5, pa.int64()),),
                )
            )

        assert server.statements[-1] == ("SELECT '%%' FROM t WHERE x > %s", ("5",))

    def test_is_released_after_the_read(self, server: FakeSnowflake) -> None:
        with table(server).open_sql() as relation:
            pass

        with pytest.raises(ExecutionError, match="released"):
            relation.query(SqlQuery("SELECT 1"))


class TestText:
    @pytest.mark.parametrize(
        ("value", "text"),
        [
            (None, None),
            (True, "true"),
            (float("nan"), "NaN"),
            (float("-inf"), "-inf"),
            (Decimal("1E+3"), "1000"),
            (date(2026, 11, 12), "2026-11-12"),
            (datetime(2026, 11, 12, 5, tzinfo=UTC), "2026-11-12T05:00:00+00:00"),
            (time(5, 41, 9), "05:41:09"),
        ],
    )
    def test_sends_each_literal_as_exact_text(self, value: object, text: str) -> None:
        assert _text(value) == text


class TestFailure:
    @pytest.mark.parametrize(
        ("errno", "error_type"),
        [
            (2003, ErrorType.NOT_FOUND),
            (3001, ErrorType.PERMISSION_DENIED),
            (630, ErrorType.TIMED_OUT),
            (250001, ErrorType.PERMISSION_DENIED),
        ],
    )
    def test_says_what_a_code_means(self, errno: int, error_type: ErrorType) -> None:
        error = _failure(errors.ProgrammingError(msg="quotes the data", errno=errno))

        assert error.error_type is error_type
        assert "quotes the data" not in str(error)
