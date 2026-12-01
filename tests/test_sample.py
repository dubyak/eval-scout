import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eval_scout.sample import sample_traces
from eval_scout.types import Trace


def t(i, site, error=False):
    return Trace(
        id=f"t{i:02d}",
        site_id=site,
        input={},
        output={},
        meta={"error": error, "synthetic": True},
    )


class SampleTest(unittest.TestCase):
    def test_stratifies_and_is_deterministic(self):
        traces = [t(i, "a") for i in range(1, 11)] + [t(i, "b") for i in range(11, 21)]
        traces.append(t(21, "a", error=True))
        first = sample_traces(traces, n=8, seed=42)
        second = sample_traces(traces, n=8, seed=42)
        third = sample_traces(traces, n=8, seed=7)
        self.assertEqual([x.id for x in first], [x.id for x in second])
        self.assertNotEqual([x.id for x in first], [x.id for x in third])
        sites = {item.site_id for item in first}
        self.assertEqual(sites, {"a", "b"})
        self.assertIn("t21", {item.id for item in first})

    def test_returns_all_when_n_is_larger(self):
        traces = [t(i, "a") for i in range(3)]
        self.assertEqual(len(sample_traces(traces, n=10, seed=42)), 3)


if __name__ == "__main__":
    unittest.main()
