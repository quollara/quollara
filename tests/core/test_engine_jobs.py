import contextvars

import pytest

from quollara.core import engine_jobs
from quollara.core.result import EngineJob, Step


class TestLog:
    def test_records_work_under_the_step_the_run_is_in(self) -> None:
        log = engine_jobs.Log("run-1")
        log.sent("q-1")
        log.step = Step.COMPUTE
        log.sent("q-2")
        log.sent("q-3")
        log.step = Step.CLEAN_UP
        log.sent("q-4")

        assert log.jobs == (
            EngineJob(Step.READ, "q-1"),
            EngineJob(Step.COMPUTE, "q-2"),
            EngineJob(Step.COMPUTE, "q-3"),
            EngineJob(Step.CLEAN_UP, "q-4"),
        )

    def test_its_jobs_cannot_be_changed_from_outside(self) -> None:
        log = engine_jobs.Log("run-1")
        log.sent("q-1")

        assert isinstance(log.jobs, tuple)


class TestRecording:
    def test_opens_a_log_for_the_run_and_closes_it_after(self) -> None:
        with engine_jobs.recording("run-1") as log:
            assert engine_jobs.run_id() == "run-1"
            engine_jobs.sent("q-1")
        engine_jobs.sent("q-2")

        assert engine_jobs.run_id() is None
        assert log.jobs == (EngineJob(Step.READ, "q-1"),)

    def test_closes_the_log_when_the_run_raises(self) -> None:
        with pytest.raises(RuntimeError), engine_jobs.recording("run-1"):
            raise RuntimeError

        assert engine_jobs.run_id() is None

    def test_a_run_inside_another_keeps_its_own_log(self) -> None:
        with engine_jobs.recording("outer") as outer:
            with engine_jobs.recording("inner") as inner:
                engine_jobs.sent("q-inner")
            engine_jobs.sent("q-outer")
            assert engine_jobs.run_id() == "outer"

        assert inner.jobs == (EngineJob(Step.READ, "q-inner"),)
        assert outer.jobs == (EngineJob(Step.READ, "q-outer"),)

    def test_a_run_in_another_context_is_not_seen(self) -> None:
        with engine_jobs.recording("run-1") as log:
            # A thread or task that did not inherit the run's context.
            contextvars.Context().run(engine_jobs.sent, "elsewhere")
            found = contextvars.Context().run(engine_jobs.run_id)

        assert found is None
        assert log.jobs == ()


class TestSent:
    def test_outside_a_run_does_nothing(self) -> None:
        engine_jobs.sent("q-1")

        assert engine_jobs.run_id() is None

    @pytest.mark.parametrize(
        ("job_id", "error"), [("", ValueError), (None, TypeError), (7, TypeError)]
    )
    def test_refuses_an_id_that_is_not_text(
        self, job_id: object, error: type[Exception]
    ) -> None:
        with pytest.raises(error, match="job ID"), engine_jobs.recording("run-1"):
            engine_jobs.sent(job_id)  # type: ignore[arg-type]


class TestRunId:
    def test_is_none_outside_a_run(self) -> None:
        assert engine_jobs.run_id() is None

    def test_is_the_id_of_the_run_in_progress(self) -> None:
        with engine_jobs.recording("2f1c9d3e-run"):
            assert engine_jobs.run_id() == "2f1c9d3e-run"
