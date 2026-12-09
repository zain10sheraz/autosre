"""What the Fixer is told when the sandbox tests fail."""

from __future__ import annotations

from agents.fix.sandbox import clean_output

REPORT = "\n".join(
    [
        "tests/test_inventory.py .F",
        "=================================== FAILURES ===================================",
        "____________ test_reserve_decrements_stock_and_prices_lines ____________",
        ">       assert r.json()['total_cents'] == 2 * 1899 + 899",
        "E       assert 4319 == ((2 * 1899) + 899)",
        "=========================== short test summary info ============================",
        "FAILED tests/test_inventory.py::test_reserve_decrements_stock_and_prices_lines",
        "1 failed, 5 passed in 4.30s",
    ]
)
NOISE = "\n".join(
    '{"ts": "2026-12-09T08:19:16", "msg": "request", "status": 200}' for _ in range(80)
)


def test_failure_feedback_drops_request_log_noise_and_keeps_the_assertion() -> None:
    """Seen live: the app's JSON request logs trailed the pytest report, so the last N characters
    were logs and the Fixer never saw which assertion failed."""
    out = clean_output(REPORT + "\n" + NOISE)
    assert "E       assert 4319 ==" in out and "1 failed, 5 passed" in out
    assert '{"ts"' not in out
    assert " FAILURES " in out.splitlines()[0]  # starts at the failure section...
    assert "tests/test_inventory.py .F" not in out  # ...not at the progress line


def test_output_without_a_failure_section_is_just_the_tail() -> None:
    assert clean_output("plain output") == "plain output"
    assert len(clean_output("x" * 10_000)) == 3000
    assert clean_output("timed out after 180s") == "timed out after 180s"
