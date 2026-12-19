from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import unittest

from rocket.accelerator import Point
from rocket.dispersion import sample_inputs
from tools.research.sampling_curve import (
    FIRST,
    METHODS,
    SIZES,
    batch,
    initialize,
    metrics,
    summarize,
)


class SamplingExperiment(unittest.TestCase):
    def test_nested_prefixes(self):
        for method in METHODS:

            def draws(n, method=method):
                return sample_inputs(
                    dict(seed=FIRST, sampling=method, trials=n, auto_stop=False)
                )

            full = draws(2048)
            for n in SIZES[:-1]:
                self.assertEqual(draws(n), full[:n])
        with self.assertRaises(ValueError):
            summarize([])

    @unittest.skipUnless(Point, "optional Cython extension")
    def test_spawn_backend_and_pointwise_differences(self):
        inputs = sample_inputs(dict(trials=8, sampling="sobol", seed=FIRST))
        values = []
        for backend, expected in (("fixed", "fixed-DOP853"), ("lsoda", "LSODA")):
            with ProcessPoolExecutor(
                1,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=initialize,
                initargs=(backend,),
            ) as pool:
                rows = pool.submit(batch, inputs).result()
            self.assertEqual(
                {(r["calc_path"], r["solver_id"]) for r in rows},
                {("compiled", expected)},
            )
            values.append([r["north_m"] for r in rows])
        self.assertNotEqual(*values)
        with self.assertRaises(ValueError):
            metrics([dict(rows[0], valid=False), *rows[1:]])
