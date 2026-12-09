"""Agents: tools, redaction, structured-output retries, the LangGraph loop, tracing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from agents.graph import run_incident
from agents.llm import InvalidModelOutputError, ask_json, extract_json
from agents.state import Alert, Usage
from agents.tools.base import ToolRegistry, ToolSpec, redact
from agents.tools.builtin import build_registry
from agents.tracing import LangfuseTracer, NoopTracer, Recorder
from gateway import AllModelsFailedError, LLMResult
from ml.dataset.sources import LogLine, Series
from tests.agents_fakes import (
    AS_OF,
    FINAL,
    FINAL_CHANGE,
    TRIAGE,
    FakeLoki,
    FakeProm,
    ScriptedLLM,
    deploy_line,
    final_answer,
    make_context,
    make_deps,
    tool_step,
)

ALERT = Alert(
    id="inc-1", title="HighErrorRate", description="orders 5xx", fired_at=AS_OF - 60, as_of=AS_OF
)


# ------------------------------------------------------------------------------------- tools


def test_redact_masks_secret_values_but_keeps_keys() -> None:
    text = 'PAYMENTS_DB_PASSWORD=hunter2 and {"api_key": "sk-123"} token: abc plain=ok'
    out = redact(text)
    assert "hunter2" not in out and "sk-123" not in out and "abc" not in out
    assert "PAYMENTS_DB_PASSWORD=<redacted>" in out and "plain=ok" in out


def test_registry_validates_args_and_never_raises() -> None:
    class Args(BaseModel):
        n: int

    def boom(a: Any) -> str:
        raise RuntimeError("kaput")

    reg = ToolRegistry(
        [
            ToolSpec("ok", "returns n", Args, lambda a: "x" * a.n),
            ToolSpec("bad", "fails", Args, boom),
        ],
        max_chars=50,
    )
    assert reg.call("ok", {"n": 3}) == ("xxx", False)
    text, err = reg.call("ok", {"n": 500})
    assert err is False and len(text) < 120 and "truncated" in text
    assert reg.call("ok", {"n": "many"})[1] is True
    assert "Unknown tool" in reg.call("nope", {})[0]
    assert "kaput" in reg.call("bad", {"n": 1})[0]
    assert "ok (" not in reg.describe() and "n (integer" in reg.describe()


def test_get_service_config_redacts_secrets_and_scopes_to_service(tmp_path: Path) -> None:
    ctx = make_context(
        tmp_path,
        env="PAYMENTS_DB_PASSWORD=autosre_old\nORDERS_DB_POOL_SIZE=1\nPAYMENTS_PROVIDER_MS=3\n",
    )
    reg = build_registry(ctx, use_ml=False)
    out, err = reg.call("get_service_config", {"service": "payments"})
    assert not err and "autosre_old" not in out and "PAYMENTS_DB_PASSWORD=<redacted>" in out
    assert "ORDERS_DB_POOL_SIZE" not in out and "PAYMENTS_PROVIDER_MS=3" in out
    assert "default configuration" in reg.call("get_service_config", {"service": "inventory"})[0]
    assert reg.call("get_service_config", {"service": "evil; DROP"})[1] is True


def test_get_recent_deploys_filters_by_time_and_service(tmp_path: Path) -> None:
    ctx = make_context(
        tmp_path,
        deploys=[
            deploy_line(500, "orders", "code", "aaaaaaa", "old release"),
            deploy_line(3, "payments", "config", "config-abc", "rotate credential"),
            deploy_line(2, "inventory", "code", "bbbbbbb", "bulk discount"),
        ],
    )
    reg = build_registry(ctx, use_ml=False)
    out = reg.call("get_recent_deploys", {"minutes": 30})[0]
    assert "rotate credential" in out and "bulk discount" in out and "old release" not in out
    assert out.index("bulk discount") < out.index("rotate credential")  # newest first
    only = reg.call("get_recent_deploys", {"service": "payments", "minutes": 30})[0]
    assert "rotate credential" in only and "bulk discount" not in only


def test_git_diff_rejects_non_sha_refs(tmp_path: Path) -> None:
    reg = build_registry(make_context(tmp_path), use_ml=False)
    assert "not a commit sha" in reg.call("git_diff", {"ref": "config-abc"})[0]
    text, _err = reg.call("git_diff", {"ref": "--output=/etc/passwd"})
    assert "not a commit sha" in text  # option injection never reaches git


def test_query_metrics_summarises_recent_vs_prior_and_checks_service(tmp_path: Path) -> None:
    pts = [(AS_OF - 1200 + i * 60, 0.0 if i < 10 else 0.5) for i in range(21)]
    prom = FakeProm([Series({"service": "payments"}, pts)])
    reg = build_registry(make_context(tmp_path, prom=prom), use_ml=False)
    out = reg.call("query_metrics", {"metric": "error_ratio", "service": "payments"})[0]
    assert "payments: now=0.5" in out and "before: mean=0" in out
    assert 'service="payments"' in prom.queries[0]
    assert reg.call("query_metrics", {"metric": "error_ratio", "service": 'x"} or 1'})[1] is True
    assert reg.call("query_metrics", {"metric": "made_up"})[1] is True
    empty = build_registry(make_context(tmp_path, prom=FakeProm()), use_ml=False)
    assert "No data" in empty.call("query_metrics", {"metric": "up"})[0]


def log(ts: float, service: str, doc: dict[str, Any] | str) -> LogLine:
    line = doc if isinstance(doc, str) else json.dumps(doc)
    return LogLine(int(ts * 1e9), service, "", line)


def test_search_logs_ranks_errors_and_flags_new_patterns(tmp_path: Path) -> None:
    old, new = AS_OF - 900, AS_OF - 60
    lines = [
        log(
            old + i,
            "payments",
            {"level": "INFO", "msg": "request", "route": "/charge", "status": 200},
        )
        for i in range(30)
    ]
    lines += [
        log(
            new + i / 10,
            "payments",
            {"level": "INFO", "msg": "request", "route": "/charge", "status": 200},
        )
        for i in range(20)
    ]
    lines += [
        log(
            new + i / 10,
            "payments",
            {"level": "INFO", "msg": "request", "route": "/charge", "status": 500},
        )
        for i in range(12)
    ]
    lines += [
        log(
            new + 1,
            "payments",
            "psycopg.OperationalError: password authentication failed for user x",
        )
    ]
    reg = build_registry(make_context(tmp_path, loki=FakeLoki(lines)), use_ml=False)
    out = reg.call("search_logs", {"service": "payments"})[0]
    first = out.splitlines()[1]
    assert first.startswith("  ERR NEW") or "ERR" in first
    assert "status=internal_error" in out and "password authentication failed" in out
    assert "x12/0" in out  # 12 recent, 0 prior
    quiet = [ln for ln in out.splitlines() if "status=ok" in ln and "ERR" not in ln]
    assert quiet and "NEW" not in quiet[0]  # the healthy pattern existed before


def test_search_logs_escapes_the_filter(tmp_path: Path) -> None:
    loki = FakeLoki([])
    build_registry(make_context(tmp_path, loki=loki), use_ml=False).call(
        "search_logs", {"service": "orders", "contains": 'a"b\\c'}
    )
    assert loki.queries[0] == '{service="orders"} |= "a\\"b\\\\c"'


# ------------------------------------------------------------------------- structured output


class Out(BaseModel):
    x: int


def test_extract_json_handles_fences_and_prose() -> None:
    assert extract_json('Sure!\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_ask_json_retries_with_the_error_then_succeeds() -> None:
    llm = ScriptedLLM(["", '{"x": "not an int"}', '{"x": 7}'])
    usage = Usage()
    rec = Recorder()
    out, _ = ask_json(
        llm,
        "t",
        [{"role": "user", "content": "go"}],
        Out,
        retries=2,
        max_tokens=100,
        usage=usage,
        recorder=rec,
    )
    assert out.x == 7 and usage.llm_calls == 3
    assert usage.prompt_tokens == 30 and usage.cost_usd == pytest.approx(0.003)
    assert "not valid" in llm.calls[2]["messages"][-1]["content"]
    assert [e.kind for e in rec.events] == ["llm", "llm", "llm"]


def test_ask_json_gives_up_after_retries() -> None:
    llm = ScriptedLLM(["junk", "junk"])
    with pytest.raises(InvalidModelOutputError):
        ask_json(
            llm,
            "t",
            [{"role": "user", "content": "go"}],
            Out,
            retries=1,
            max_tokens=100,
            usage=Usage(),
            recorder=Recorder(),
        )


# ------------------------------------------------------------------------------- the graph


def test_graph_triage_investigate_diagnose(tmp_path: Path) -> None:
    ctx = make_context(
        tmp_path, deploys=[deploy_line(2, "payments", "config", "config-abc", "rotate credential")]
    )
    llm = ScriptedLLM(
        [
            TRIAGE,
            tool_step("get_recent_deploys", minutes=30),
            tool_step("get_service_config", service="payments"),
            FINAL_CHANGE,
        ]
    )
    state = run_incident(ALERT, make_deps(llm, ctx))
    assert state.status == "diagnosed" and state.diagnosis is not None
    assert (
        state.diagnosis.root_cause_service == "payments"
        and state.diagnosis.fix_class == "config_change"
    )
    assert state.triage is not None and state.triage.severity == "sev1"
    assert [c.tool for c in state.tool_calls] == ["get_recent_deploys", "get_service_config"]
    assert "rotate credential" in state.tool_calls[0].observation
    assert state.usage.llm_calls == 5 and state.usage.prompt_tokens == 50  # 4 + the postmortem
    kinds = [e.kind for e in state.trace]
    assert kinds.count("llm") == 5 and kinds.count("tool") == 2 and "node" in kinds
    assert state.postmortem is not None and "## Timeline" in state.postmortem
    # the Investigator sees each observation, tagged with its id, in the next prompt
    assert "[t1] get_recent_deploys" in llm.calls[2]["messages"][-1]["content"]
    # the system prompt lists the tools and the budget but no placeholder is left unfilled
    system = llm.calls[1]["messages"][0]["content"]
    assert (
        "get_recent_deploys" in system and "{tools}" not in system and "{max_steps}" not in system
    )


def test_budget_exhaustion_forces_a_final_answer(tmp_path: Path) -> None:
    llm = ScriptedLLM(
        [TRIAGE]
        + [tool_step("get_recent_deploys", minutes=m) for m in (5, 10)]
        + [FINAL]  # reply to the forced "budget spent" prompt
    )
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=2))
    assert state.status == "diagnosed" and state.steps == 2 and len(state.tool_calls) == 2
    last_agent_call = [c for c in llm.calls if c["task"] != "writer"][-1]
    assert "budget is spent" in last_agent_call["messages"][-1]["content"]


def test_final_answer_before_any_probe_is_rejected(tmp_path: Path) -> None:
    # The model answers without looking (it cannot have evidence): refuse, and make it probe.
    llm = ScriptedLLM([TRIAGE, FINAL, tool_step("get_recent_deploys", minutes=30), FINAL])
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=4))
    assert state.status == "diagnosed" and state.diagnosis is not None
    assert [c.tool for c in state.tool_calls] == ["get_recent_deploys"]
    assert state.steps == 2  # the refused answer cost a step
    assert "not requested any probe" in llm.calls[2]["messages"][-1]["content"]
    assert any(e.error and "rejected final answer" in e.output for e in state.trace)


def test_blaming_a_change_requires_reading_it_first(tmp_path: Path) -> None:
    # Timing alone (deploys) is not enough to name a change; the mechanism must come from the
    # diff or config. The first answer is refused, the model reads the config, then it passes.
    ctx = make_context(
        tmp_path, deploys=[deploy_line(2, "payments", "config", "config-abc", "rotate credential")]
    )
    blames_unread = final_answer("config_change", "config-abc", "deployed 2 min ago [t1]")
    llm = ScriptedLLM(
        [
            TRIAGE,
            tool_step("get_recent_deploys", minutes=30),
            blames_unread,
            tool_step("get_service_config", service="payments"),
            FINAL_CHANGE,
        ]
    )
    state = run_incident(ALERT, make_deps(llm, ctx, max_steps=5))
    assert state.status == "diagnosed" and state.diagnosis is not None
    assert [c.tool for c in state.tool_calls] == ["get_recent_deploys", "get_service_config"]
    assert "have not read it" in llm.calls[3]["messages"][-1]["content"]


def test_forced_final_answer_is_flagged_when_unverified(tmp_path: Path) -> None:
    # Budget spent; the model blames a config change it never read. It is kept (no steps left to
    # ask again) but marked UNVERIFIED with capped confidence.
    llm = ScriptedLLM(
        [TRIAGE]
        + [tool_step("get_recent_deploys", minutes=m) for m in (5, 10)]
        + [FINAL_CHANGE.replace("[t2]", "[t1]")]
    )
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=2))
    d = state.diagnosis
    assert state.status == "diagnosed" and d is not None
    assert d.confidence == 0.3 and d.evidence[-1].startswith("UNVERIFIED: You blame change")


def test_failed_llm_step_costs_a_step_but_does_not_abort(tmp_path: Path) -> None:
    # step 1 gets only junk (3 tries); step 2 works, so the investigation still gets its probes
    llm = ScriptedLLM(
        [TRIAGE, "junk", "junk", "junk", tool_step("get_recent_deploys", minutes=30), FINAL]
    )
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=4))
    assert state.status == "diagnosed" and state.steps == 2
    assert [c.tool for c in state.tool_calls] == ["get_recent_deploys"]


def test_unknown_verdict_needs_a_minimum_of_probes(tmp_path: Path) -> None:
    gives_up = final_answer("none", None, "nothing found [t1]").replace('"payments"', '"unknown"')
    llm = ScriptedLLM(
        [
            TRIAGE,
            tool_step("get_recent_deploys", minutes=30),
            gives_up,  # refused: 1 probe < 3
            tool_step("get_recent_deploys", minutes=60),
            tool_step("get_recent_deploys", minutes=90),
            gives_up,  # accepted: 3 probes run
        ]
    )
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=6))
    assert state.status == "diagnosed" and state.diagnosis is not None
    assert state.diagnosis.root_cause_service == "unknown" and len(state.tool_calls) == 3
    assert "giving up" in llm.calls[3]["messages"][-1]["content"]


def test_final_answer_citing_a_missing_result_is_rejected(tmp_path: Path) -> None:
    invented = FINAL.replace("[t1]", "[t9]")
    llm = ScriptedLLM([TRIAGE, tool_step("get_recent_deploys", minutes=30), invented, FINAL])
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path), max_steps=4))
    assert state.status == "diagnosed" and state.diagnosis is not None
    assert (
        "t9" in llm.calls[3]["messages"][-1]["content"]
        and "never received" in (llm.calls[3]["messages"][-1]["content"])
    )
    assert "[t1]" in state.diagnosis.evidence[0]


def test_probe_name_written_in_the_action_field_is_forgiven(tmp_path: Path) -> None:
    sloppy = json.dumps({"action": "get_recent_deploys", "args": {"minutes": 30}})
    llm = ScriptedLLM([TRIAGE, sloppy, FINAL])
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    assert [c.tool for c in state.tool_calls] == ["get_recent_deploys"]
    assert state.status == "diagnosed" and state.usage.llm_calls == 4  # no retry; +postmortem


def test_unparseable_model_ends_inconclusive_not_crashed(tmp_path: Path) -> None:
    llm = ScriptedLLM([TRIAGE] + ["garbage"] * 12)
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    assert state.status == "inconclusive" and state.error
    assert state.diagnosis is not None and state.diagnosis.root_cause_service == "unknown"


def test_llm_outage_ends_inconclusive_instead_of_crashing(tmp_path: Path) -> None:
    class Down:
        def complete(self, task: str, messages: list[dict[str, Any]], **kw: Any) -> LLMResult:
            raise AllModelsFailedError("every model is rate limited")

    deps = make_deps(ScriptedLLM([]), make_context(tmp_path))
    deps.gateway = Down()
    state = run_incident(ALERT, deps)
    assert state.status == "inconclusive"
    assert state.error is not None and "no model available" in state.error
    assert state.triage is not None and state.triage.hypothesis == "triage failed"


def test_duplicate_tool_calls_are_not_re_executed(tmp_path: Path) -> None:
    prom = FakeProm([Series({"service": "orders"}, [(AS_OF - 30, 1.0)])])
    llm = ScriptedLLM(
        [
            TRIAGE,
            tool_step("query_metrics", metric="up"),
            tool_step("query_metrics", metric="up"),
            FINAL,
        ]
    )
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path, prom=prom), max_steps=4))
    assert len(prom.queries) == 1
    assert "already ran exactly this call" in state.tool_calls[1].observation


def test_tool_errors_are_fed_back_so_the_model_can_recover(tmp_path: Path) -> None:
    llm = ScriptedLLM([TRIAGE, tool_step("query_metrics", metric="bogus"), FINAL])
    state = run_incident(ALERT, make_deps(llm, make_context(tmp_path)))
    assert state.tool_calls[0].error and "Invalid arguments" in state.tool_calls[0].observation
    assert state.status == "diagnosed"


def test_llm_only_mode_hides_the_ml_tool(tmp_path: Path) -> None:
    ctx = make_context(tmp_path)
    assert "rank_root_causes" not in build_registry(ctx, use_ml=True).names()  # no ranker loaded
    ctx.ranker = object()  # type: ignore[assignment]
    assert "rank_root_causes" in build_registry(ctx, use_ml=True).names()
    assert "rank_root_causes" not in build_registry(ctx, use_ml=False).names()


# ------------------------------------------------------------------------------- tracing


class FakeObservation:
    def __init__(self, log: list[Any]) -> None:
        self.log = log

    def update(self, **kw: Any) -> None:
        self.log.append(("update", kw))


class FakeLangfuse:
    def __init__(self, fail: bool = False) -> None:
        self.log: list[Any] = []
        self.fail = fail

    def start_as_current_observation(self, **kw: Any) -> Any:
        if self.fail:
            raise ConnectionError("langfuse down")
        log = self.log
        log.append(("open", kw["name"], kw["as_type"]))
        obs = FakeObservation(log)

        class CM:
            def __enter__(self) -> FakeObservation:
                return obs

            def __exit__(self, *exc: Any) -> None:
                log.append(("close", kw["name"], exc[0] is not None))

        return CM()


def test_langfuse_tracer_maps_kinds_and_reports_llm_usage() -> None:
    client = FakeLangfuse()
    rec = Recorder(LangfuseTracer(client))
    with rec.span("node", "triage", "in"), rec.span("llm", "triage#1", "prompt") as s:
        s.set(output="reply", model="m", prompt_tokens=5, completion_tokens=2, cost_usd=0.01)
    opens = [e for e in client.log if e[0] == "open"]
    assert opens == [("open", "triage", "span"), ("open", "triage#1", "generation")]
    update = next(e[1] for e in client.log if e[0] == "update" and "model" in e[1])
    assert update["usage_details"] == {"input": 5, "output": 2} and update["cost_details"] == {
        "total": 0.01
    }
    assert client.log[-1] == ("close", "triage", False)  # inner closed first, outer last


def test_tracing_failures_never_break_the_investigation() -> None:
    rec = Recorder(LangfuseTracer(FakeLangfuse(fail=True)))
    with rec.span("tool", "x", "in") as s:
        s.set(output="fine")
    assert rec.events[0].output == "fine"


def test_span_records_exceptions_and_reraises() -> None:
    rec = Recorder(NoopTracer())
    with pytest.raises(ValueError), rec.span("tool", "x", "in"):
        raise ValueError("boom")
    assert rec.events[0].error and "boom" in rec.events[0].output
