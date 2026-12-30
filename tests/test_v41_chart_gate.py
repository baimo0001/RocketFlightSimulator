"""The chart gate uses all warm timings, independently of preview and launch."""

import hashlib

import pytest

from tools.benchmark_chart_phases import summarize, validate_timeline
from tools.ci import chart_gate


def record(limit, system="Darwin", arch="x86_64"):
    def row(seconds):
        return dict(
            primary=0.1,
            chart=seconds,
            comparison=0.45,
            including_comparison=max(seconds, 0.45),
        )

    return dict(
        system=system,
        architecture=arch,
        packaged=True,
        translated=False,
        unit="seconds",
        trigger="edit and immediately run",
        first_trigger_ms=500,
        warmup="after map",
        input_sha256=hashlib.sha256(chart_gate.FIXTURE.read_bytes()).hexdigest(),
        below_normal=False,
        logical_cpus=4,
        background=[dict(flights=8, cpu_s=1, wall_s=2), dict(flights=10, cpu_s=1, wall_s=2)],
        cold=row(4.0),
        warm=[row(limit) for _ in range(20)],
        p95=dict(chart=limit),
    )


@pytest.mark.parametrize(
    ("system", "arch", "limit"),
    [
        ("Windows", "AMD64", 0.502),
        ("Darwin", "arm64", 0.735),
        ("Darwin", "x86_64", 1.0),
    ],
)
def test_platform_ceilings(monkeypatch, system, arch, limit):
    monkeypatch.setattr(chart_gate.platform, "system", lambda: system)
    monkeypatch.setattr(chart_gate.platform, "machine", lambda: arch)
    report = record(limit, system, arch)
    assert chart_gate.check_measurement(report, packaged=True) == limit
    next_over = record(limit + 0.0001, system, arch)
    with pytest.raises(ValueError, match="exceeds"):
        chart_gate.check_measurement(next_over, packaged=True)


def test_recomputes_linear_percentile_and_checks_every_row(monkeypatch):
    monkeypatch.setattr(chart_gate.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(chart_gate.platform, "machine", lambda: "x86_64")
    report = record(0.7)
    report["warm"][1].update(chart=1.7, including_comparison=1.7)
    with pytest.raises(ValueError, match="raw measurements"):
        chart_gate.check_measurement(report, packaged=True)
    report["p95"]["chart"] = 0.75
    assert chart_gate.check_measurement(report, packaged=True) == pytest.approx(0.75)
    for changes in (
        dict(packaged=False),
        dict(architecture="arm64"),
        dict(warm=report["warm"][:-1]),
        dict(background=[]),
        dict(background=[dict(flights=4, cpu_s=0, wall_s=2)] * 2),
        dict(logical_cpus=0),
        dict(translated=True),
        dict(first_trigger_ms=10_000),
        dict(input_sha256="changed"),
        dict(below_normal=True),
    ):
        with pytest.raises(ValueError):
            chart_gate.check_measurement(dict(report, **changes), packaged=True)
    for bad in (float("inf"), float("nan"), -0.1):
        report["warm"][1]["chart"] = bad
        with pytest.raises(ValueError):
            chart_gate.check_measurement(report, packaged=True)


def test_per_edit_intervals_precede_percentiles():
    # A slow computation and a slow paint on opposite edits.
    rows = []
    for start, paint in [(0.7, 0.1), (0.2, 0.6)]:
        rows.append(
            dict(
                edit_s=0.0,
                submit_s=0.02,
                worker_start_s=0.05,
                compute_done_s=start,
                worker_cpu_s=0.12,
                returned_s=start,
                apply_s=start,
                applied_s=start,
                render_submit_s=start,
                prepare_s=start,
                render_s=start,
                prepared_s=start,
                render_done_s=start + paint,
                curve_s=start + paint,
            )
        )
    phases = summarize(rows)
    assert phases["paint"]["p95_s"] == pytest.approx(0.575)
    assert phases["compute"]["median_s"] == pytest.approx(0.4)


def test_platform_replay_accepts_only_matching_fixture_and_native_measurement():
    data = chart_gate.FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    report = record(0.48, "Windows", "AMD64")
    for fixture in (data, data.replace(b"\n", b"\r\n")):
        report["input_sha256"] = hashlib.sha256(fixture).hexdigest()
        assert chart_gate.check_measurement(report, packaged=True, target="Windows-x64") == 0.48
    with pytest.raises(ValueError):
        chart_gate.check_measurement(report, packaged=True, target="macOS-arm64")
    report = record(0.85)
    report["input_sha256"] = hashlib.sha256(data).hexdigest()
    assert chart_gate.check_measurement(report, packaged=True, target="macOS-x86_64") == 0.85
    with pytest.raises(ValueError):
        chart_gate.check_measurement(dict(report, translated=True), packaged=True, target="macOS-x86_64")


def test_reused_canvas_tracks_parallel_application_and_rendering():
    row = dict(
        edit_s=0., debounce_end_s=.01, submit_s=.02, worker_start_s=.03,
        compute_done_s=.06, worker_cpu_s=.03, returned_s=.07, apply_s=.08,
        applied_s=.14, render_submit_s=.09, prepare_s=.10, prepared_s=.11,
        render_s=.12, render_done_s=.13, curve_s=.15, reused=True,
    )
    validate_timeline(row)
    validate_timeline(dict(row, applied_s=.115))
    validate_timeline(dict(row, applied_s=.085, reused=False))
    phases = summarize([row])
    assert phases["layout_queue"]["median_s"] == pytest.approx(.01)
    assert phases["apply_render_overlap"]["median_s"] == pytest.approx(.03)
    for changes in (dict(reused=False), dict(render_submit_s=.075), dict(prepare_s=.088),
                    dict(applied_s=.16), dict(render_done_s=.16), dict(curve_s=.135),
                    dict(render_s=.105), dict(submit_s=float("nan"))):
        with pytest.raises(ValueError, match="Non-monotone"):
            validate_timeline(dict(row, **changes))
