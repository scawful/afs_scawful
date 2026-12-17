import pytest

from scripts import host_pressure as host


def test_aggregate_counts_and_wrap():
    assert host.delta((5, 6), (35, 76)) == 30
    assert host.delta((2**32 - 1, 20), (3, 26), 32) == 40
    assert host.delta((2, 9), (2, 9)) is None
    assert host.delta(None, (1, 2)) is None
    assert host.delta((3, 0), (1, 1)) is None


@pytest.mark.parametrize(
    "busy,memory,thermal,expected",
    [
        (24, "normal", "nominal", "normal"),
        (80, "normal", "nominal", "light"),
        (40, "normal", "fair", "light"),
        (5, "normal", "serious", "files"),
        (10, "normal", "critical", "files"),
        (21, "warning", "nominal", "files"),
        (20, "critical", "fair", "files"),
        (None, "normal", "unavailable", "light"),
        (20, "normal", "unknown", "light"),
        (45, "normal", "unavailable", "normal"),
    ],
)
def test_heat_memory_and_busy_decisions(busy, memory, thermal, expected):
    assert host.decide(busy, memory, thermal)[0] == expected


def test_failed_probes_never_report_idle(monkeypatch):
    def missing():
        raise OSError("measurements unavailable")

    for name in ("_ticks", "_memory", "_thermal"):
        monkeypatch.setattr(host, name, missing)
    state = host.snapshot(0)
    assert state["cpu_busy_percent"] is None and state["mode"] == "light"


def test_top_reports_no_arguments(monkeypatch):
    monkeypatch.setattr(host.sys, "platform", "darwin")

    def sample(argv, **kw):
        assert argv == ["/bin/ps", "-Aco", "pcpu=,comm="]
        return "  70.5 clang\n  9.0 ps\n  68.5 clang\n  12.5 Window Server\n"

    monkeypatch.setattr(host.subprocess, "check_output", sample)
    assert host.top_macos()[0] == {"process": "clang", "cores": 1.39}
    assert host.top_macos()[1]["process"] == "Window Server"
