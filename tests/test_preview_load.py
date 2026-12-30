"""Windows automatic batch cooperation must never change the flight sample."""

import threading
from unittest.mock import Mock, patch

from rocket.dispersion import run_dispersion
from rocket.preview_load import HOLD_S, PreviewLoad, for_desktop
from rocket.project import default_project


def test_only_small_windows_auto_pools():
    for platform, cores, workers, trials, expected in [
        ("win32", 4, 0, 500, True),
        ("win32", 3, 0, 500, True),
        ("win32", 4, 0, 1, False),
        ("win32", 4, 2, 500, False),
        ("win32", 8, 0, 500, False),
        ("win32", 2, 0, 500, False),
        ("darwin", 4, 0, 500, False),
        ("linux", 4, 0, 500, False),
    ]:
        with (
            patch("rocket.preview_load.sys", Mock(platform=platform)),
            patch("rocket.preview_load.os.cpu_count", return_value=cores),
        ):
            load = for_desktop(dict(workers=workers, trials=trials))
            assert (load is not None) is expected


def test_one_worker_keeps_running_and_others_resume_or_cancel():
    load = PreviewLoad()
    stop = Mock(wraps=threading.Event())
    assert load.worker(stop) is stop
    other = load.worker(stop)
    with patch("rocket.preview_load.perf_counter", return_value=10):
        load.edit()
        assert load.until.value == 10 + HOLD_S
        assert not stop.is_set()
        stop.set()
        assert other.is_set()
        stop.wait.assert_called_once_with(HOLD_S)
        stop.clear()
    with patch("rocket.preview_load.perf_counter", return_value=10 + HOLD_S):
        assert not other.is_set()
        stop.wait.assert_called_once()


def test_spawn_order_and_audits_match():
    p = default_project()
    opts = dict(workers=2, trials=12, seed=107, auto_stop=False)
    base = run_dispersion(p, opts)
    load = PreviewLoad()

    def changed(n, requested):
        if n == 1:
            load.edit()

    active = run_dispersion(p, opts, progress=changed, preview_load=load)
    assert load.until.value > 0
    assert active["trials"] == base["trials"]
    assert active["summary"] == base["summary"]
    assert active["workers"] == 2 and active["completed"] == 12


def test_cancel_wakes_paused_spawn_workers():
    load = PreviewLoad()
    cancel = threading.Event()

    def stop(n, requested):
        if n:
            load.edit()
            cancel.set()

    result = run_dispersion(
        default_project(),
        dict(trials=120, workers=2),
        cancel=cancel,
        progress=stop,
        preview_load=load,
    )
    assert result["cancelled"] and 0 < result["completed"] < 120
    ids = [row["index"] for row in result["trials"]]
    assert ids == sorted(set(ids))
    assert all(row["status"] == "landed" for row in result["trials"])


def flight_poll():
    import queue
    from concurrent.futures import Future
    from rocket.gui import App

    app = App.__new__(App)
    app.cancel = threading.Event()
    app.result_signal = None
    app.workers = Mock()
    app.messages = queue.SimpleQueue()
    preview, primary = Future(), Future()
    app._watch_flight(preview, primary)
    return app, preview, primary


def test_two_arrivals_between_tk_polls_preserve_preview_order():
    app, preview, primary = flight_poll()
    app._poll_flight()
    assert app.messages.empty()
    preview.set_result([(0., 0.)])
    primary.set_result("full")
    app._poll_flight()
    assert app.messages.get_nowait() == ("curve_preview", [(0., 0.)])
    app._poll_flight()
    assert app.messages.get_nowait() == ("result", "full")
    assert app.flight_future is app.curve_future is None


def test_primary_first_drops_the_later_preview():
    app, preview, primary = flight_poll()
    primary.set_result("full")
    preview.set_result([(0., 0.)])
    app._poll_flight()
    assert app.messages.get_nowait() == ("result", "full")
    app._poll_flight()
    assert app.messages.empty()


def test_cancelled_futures_cannot_signal_a_new_edit():
    from concurrent.futures import Future

    app, old_preview, old_primary = flight_poll()
    assert old_primary.set_running_or_notify_cancel()
    app.cancel.set()
    app._poll_flight()
    app.workers.cancel.assert_called_once()
    assert app.messages.get_nowait()[0] == "error"
    app.cancel.clear()
    preview, primary = Future(), Future()
    app._watch_flight(preview, primary)
    old_preview.set_result([(1., 1.)])
    old_primary.set_result("old")
    app._poll_flight()
    assert app.messages.empty()
    preview.set_exception(ValueError("No preview"))
    primary.set_result("current")
    app._poll_flight()
    app._poll_flight()
    assert app.messages.get_nowait() == ("result", "current")
    assert app.messages.empty()
