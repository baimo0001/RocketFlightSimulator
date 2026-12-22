"""Give interactive Windows plots a short head start over automatic batches."""

import multiprocessing
import os
import sys
from time import perf_counter

# The preview worker has a 200 ms budget. Include 50 ms for dispatch.
HOLD_S = 0.25


def for_desktop(config):
    cpus = os.cpu_count()
    if (
        sys.platform == "win32"
        and cpus in (3, 4)
        and config["workers"] == 0
        and config["trials"] > 1
    ):
        return PreviewLoad()
    return None


class PreviewLoad:
    """One per batch, shared only by the parent and its spawned pool."""

    def __init__(self):
        ctx = multiprocessing.get_context("spawn")
        self.until = ctx.Value("d", 0.0)
        self.unrestricted = ctx.Semaphore(1)

    def edit(self):
        self.until.value = perf_counter() + HOLD_S

    def worker(self, stop):
        # The first worker stays runnable for the life of this pool. The rest
        # cooperate at existing cancellation checks, never inside a native step.
        if self.unrestricted.acquire(False):
            return stop
        return _YieldDuringPreview(stop, self.until)


class _YieldDuringPreview:
    def __init__(self, stop, until):
        self.stop, self.until = stop, until

    def is_set(self):
        remaining = self.until.value - perf_counter()
        if remaining > 0:
            # Cancellation wakes the worker immediately. A deadline, not a Tk
            # callback, restores full concurrency if a window exits or stalls.
            return self.stop.wait(min(remaining, HOLD_S))
        return self.stop.is_set()
