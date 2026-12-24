"""Python 3.10+ / standard library. Replay six sanitized cases and a health sequence."""

import json
import unittest
from pathlib import Path
from copy import deepcopy
from triage65 import timeline
from health65 import Trend, LABEL

DATA = json.loads(Path(__file__).with_name("cases.json").read_bytes())


def samples():
    roles = ("detector", "vlm")
    for row in DATA["samples"]:
        yield dict(
            available=True,
            session_id="demo",
            boot_id="boot-a",
            batch_id="run-a",
            observed_at_utc=row["at"],
            age_seconds=0,
            detector_running=True,
            vlm_running=True,
            model_health=dict(ready=row["ready"], listener_owned=row["listener"]),
            role_log_connection_verified={r: True for r in roles},
            roles={
                r: dict(pid=i, start_ticks=i, program_sha256="example", boot_id="boot-a")
                for i, r in enumerate(roles, 1)
            },
        )


def results():
    tracker = Trend()
    return [tracker.update(p) for p in samples()]


class ReplayTest(unittest.TestCase):
    def test_outcomes(self):
        for item in DATA["cases"]:
            with self.subTest(name=item["name"]):
                outcome = timeline(item["case"], item["review"])
                self.assertEqual(outcome["state"], item["expected"])
                self.assertFalse(outcome["allows_action"])

    def test_wrong_case(self):
        x = deepcopy(DATA["cases"][1])
        x["case"]["traces"][0]["case_id"] = "another"
        self.assertEqual(timeline(x["case"], x["review"])["state"], "unknown")

    def test_altered_status(self):
        x = deepcopy(DATA["cases"][1])
        x["case"]["traces"][0]["result"]["fresh"] = False
        self.assertEqual(timeline(x["case"], x["review"])["state"], "unknown")

    def test_recovery(self):
        self.assertEqual(
            results(),
            ["unknown"] + ["ready"] * 4 + ["unknown", "unready", "unknown"] + ["recovered"] * 3,
        )

    def test_duplicate(self):
        tracker = Trend()
        sample = next(samples())
        self.assertEqual(tracker.update(sample), "unknown")
        self.assertEqual(tracker.update(sample), "unknown")

    def test_change_of_session(self):
        tracker = Trend()
        a, b = list(samples())[:2]
        tracker.update(a)
        self.assertEqual(tracker.update(dict(b, session_id="another")), "unknown")



    def test_control_pair(self):
        for item, expected in zip(DATA["cases"][4:], [False, True], strict=True):
            traces = item["case"]["traces"]
            self.assertIs(traces[0]["result"]["process_evidence"]["available"], expected)
            self.assertIs(traces[1]["result"]["available"], expected)
            result = timeline(item["case"], item["review"])
            self.assertEqual(result["state"], "confirmed")
            self.assertEqual(any("缺少独立进程" in x for x in result["notes"]), not expected)

    def test_missing_receipt(self):
        x = deepcopy(DATA["cases"][5])
        x["case"]["traces"][-1]["result"]["callback_receipts"].clear()
        self.assertEqual(timeline(x["case"], x["review"])["state"], "unknown")

    def test_change_of_boot(self):
        trend = Trend()
        a,b = list(samples())[:2]
        trend.update(a)
        self.assertEqual(trend.update(dict(b, boot_id="boot-b")), "unknown")

    def test_response_whitelist(self):
        from triage65 import compact
        x = deepcopy(DATA["cases"][5]["case"]["traces"][0]["result"])
        x["internal_only"] = "sentinel"
        x["process_evidence"]["raw"] = "sentinel"
        self.assertNotIn("sentinel", json.dumps(compact(x)))

if __name__ == "__main__":
    for item in DATA["cases"]:
        outcome = timeline(item["case"], item["review"])
        print(item["name"], outcome["state"], " ".join(outcome["notes"]))
    for data, state in zip(DATA["samples"], results()):
        print(data["sequence"], state, LABEL[state])
    unittest.main(verbosity=2)
