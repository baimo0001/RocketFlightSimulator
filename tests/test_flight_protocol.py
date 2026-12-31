import unittest
from tools.research.flight_score import roles, score, unique


class Protocol(unittest.TestCase):
    def setUp(self):
        groups = roles([f"g{i:02}" for i in range(15)])
        self.manifest = [
            dict(record_id=f"{group}-{j}", configuration_id=group, role=role, lot_id="lot-" + group)
            for group, role in groups.items()
            for j in range(4)
        ]
        self.test = {r["record_id"]: 100.0 for r in self.manifest if r["role"] == "validation"}

    def test_blinded_interval_coverage_never_changes_primary_score(self):
        intervals = dict.fromkeys(self.test, [100., 110.])
        intervals[next(iter(self.test))] = [80., 99.]
        result = score(self.manifest, self.test, self.test, intervals)
        self.assertEqual(result.pop("interval90"), dict(covered=39, n=40, coverage=.975, median_width_m=10.))
        self.assertEqual(result, score(self.manifest, self.test, self.test))
        for invalid in ([1, 0], [0, float("nan")], [True, 2], [1]):
            with self.assertRaises(ValueError):
                score(self.manifest, self.test, self.test, dict.fromkeys(self.test, invalid))
        with self.assertRaises(ValueError):
            score(self.manifest, self.test, self.test, {})

    def test_boundary_and_clusters(self):
        self.assertEqual(len(self.test), 40)
        result = score(self.manifest, dict.fromkeys(self.test, 110.0), self.test)
        self.assertEqual(result["cluster_bootstrap95_pct"], [10.0, 10.0])
        self.assertEqual(result["decision"], "met")
        self.assertEqual(
            score(self.manifest, dict.fromkeys(self.test, 111.0), self.test)["decision"], "missed"
        )
        mixed = {k: (120.0 if i < 20 else 100.0) for i, k in enumerate(self.test)}
        self.assertEqual(score(self.manifest, mixed, self.test)["decision"], "inconclusive")

    def test_role_or_batch_leakage_and_missing_flights(self):
        with self.assertRaises(ValueError):
            score(self.manifest, dict(self.test, training=90.0), self.test)
        with self.assertRaises(ValueError):
            score(self.manifest[:-1], self.test, self.test)
        with self.assertRaises(ValueError):
            score(self.manifest, self.test, dict.fromkeys(self.test, float("nan")))
        with self.assertRaises(ValueError):
            unique([("id", 1), ("id", 2)])
        with self.assertRaises(ValueError):
            score(
                [dict(self.manifest[0], lot_id="lot-g01 "), *self.manifest[1:]],
                self.test,
                self.test,
            )
        with self.assertRaises(ValueError):
            score(
                [dict(self.manifest[0], lot_id=self.manifest[-1]["lot_id"]), *self.manifest[1:]],
                self.test,
                self.test,
            )
        with self.assertRaises(ValueError):
            score(
                [dict(self.manifest[0], role="unspecified"), *self.manifest[1:]],
                self.test,
                self.test,
            )

    def test_order_independent_signed_and_absolute_errors(self):
        predicted = dict.fromkeys(self.test, 93.0)
        result = score(self.manifest, predicted, self.test)
        self.assertEqual(score(self.manifest[::-1], predicted, self.test), result)
        self.assertEqual(result["median_signed_pct"], -7)
        self.assertEqual(result["p90_pct"], 7)
        self.assertEqual(result["cluster_bootstrap95_pct"], [7, 7])
