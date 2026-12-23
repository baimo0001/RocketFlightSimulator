"""Profile actual GUI editing during an automatic fixed-grid dispersion."""

import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch

from rocket.dispersion import project_config
from rocket.gui import App
from rocket.preview_load import PreviewLoad
from tools import v2_curve_timing as timing


def check_preview(report, count):
    counts = report["profile"]["counts"]
    if (
        len(report["warm"]) != count
        or counts.get("shown", 0) + counts.get("primary_first", 0) != count
        or report["missing_preview"] != counts.get("primary_first", 0)
        or any(
            "chart" not in row or "including_comparison" not in row
            for row in report["warm"]
        )
    ):
        raise ValueError(("Missing preview or chart", counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--mode", choices=("baseline", "interactive", "simulate"), required=True
    )
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--check-preview", action="store_true")
    args = parser.parse_args()
    summary = dict(mode=args.mode, logical_cpus=os.cpu_count())
    if args.mode == "interactive" and (sys.platform != "win32" or os.cpu_count() != 4):
        raise RuntimeError("Expected a four-processor Windows runner")

    class ConcurrentApp(App):
        def __init__(self, root, project):
            super().__init__(root, project)
            self.batch = self.open_dispersion()
            self.batch.window.attributes("-alpha", 0.0)
            self.batch._set_config(
                project_config(project, dict(trials=20000, auto_stop=False, workers=0))
            )
            if self.batch.get_config()["numerical_preset"] != "fixed":
                raise ValueError("Expected automatic fixed-grid batch")
            override = nullcontext()
            if args.mode != "interactive":
                value = None if args.mode == "baseline" else PreviewLoad()
                override = patch("rocket.preview_load.for_desktop", return_value=value)
            with override:
                self.batch.run()
            if (self.batch.preview_load is None) != (args.mode == "baseline"):
                raise ValueError("Unexpected edit policy")
            # No Tk polling until mainloop. Consume the first few progress
            # messages so the process pool is busy before triggering edits.
            try:
                while True:
                    kind, value = self.batch.messages.get(timeout=45)
                    if kind != "progress":
                        raise RuntimeError(("Missing batch progress", kind))
                    if value[0] >= 12:
                        self.initial = value[0]
                        self.started = perf_counter()
                        break
            except BaseException:
                self.batch.close()
                raise

        def _close(self):
            summary["trials"] = int(self.batch.progress["value"]) - self.initial
            summary["wall_s"] = perf_counter() - self.started
            summary["signal"] = bool(
                self.batch.preview_load and self.batch.preview_load.until.value
            )
            super()._close()

    argv = [
        "timing",
        "tests/fixtures/v16/project.json",
        str(args.output),
        "--profile",
        "--count",
        str(args.count),
        "--timeout-s",
        "210",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with patch.object(timing, "App", ConcurrentApp), patch.object(sys, "argv", argv):
        timing.main()
    if summary["trials"] < 1 or summary["signal"] != (args.mode != "baseline"):
        raise ValueError(summary)
    out = json.loads(args.output.read_bytes())
    out["concurrent"] = summary
    args.output.write_text(json.dumps(out, indent=2) + "\n", encoding="utf8")
    print(summary, flush=True)
    if args.check_preview:
        check_preview(out, args.count)


if __name__ == "__main__":
    main()
