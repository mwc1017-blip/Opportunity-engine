import csv
import json
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def fixture_opp(key="test-opp", **inputs):
    base = {
        "net_income_low_usd": 5000, "net_income_base_usd": 30000, "net_income_high_usd": 80000,
        "demand_signal": 3, "capital_usd": 0, "hours_per_week": 3, "automation": 3,
        "months_to_first_revenue": 2, "scalability": 3, "competition": 3, "max_loss_usd": 50,
        "p_success": 0.3, "setup_hours": 20,
    }
    base.update(inputs)
    return {
        "key": key, "title": key.replace("-", " ").title(), "category": "consulting",
        "summary": "s", "hypothesis": "h", "kill_test": "k", "estimates_basis": "b",
        "first_experiment": {"description": "d", "cost_usd": 0, "hours": 2, "success_metric": "m"},
        "inputs": base,
        "evidence": [
            {"id": f"{key}#e1", "url": "https://www.sam.gov/opp/1", "kind": "demand", "claim": "RFPs exist"},
            {"id": f"{key}#e2", "url": "https://www.bls.gov/x", "kind": "pricing", "claim": "wages"},
        ],
    }


def scout_run(run_id="scout-1", opps=None, cash=0):
    return {"run_id": run_id, "started_at": "2026-12-06T00:00:00+00:00", "categories_searched": ["consulting"],
            "opportunities": opps or [fixture_opp()], "cost": {"cash_usd": cash, "basis": "included in plan"}}


def check(opp, eid, supports="yes", tier="B", quote="quoted text", fetched=True):
    return {"opportunity": opp, "evidence_id": eid, "fetched": fetched, "retrieved_at": "2026-12-06T01:00:00Z",
            "quote_found": quote, "supports_claim": supports, "tier": tier, "notes": ""}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(REPO / "config", self.tmp / "config")
        (self.tmp / "approvals").mkdir()
        os.environ["OE_ROOT"] = str(self.tmp)
        os.environ.pop("OE_AGENT_RUN", None)
        os.environ.pop("OE_SKIP_GIT_CHECK", None)
        from engine import ops, scoring, events, state, report, clv
        self.ops, self.scoring, self.E, self.state, self.report, self.clv = ops, scoring, events, state, report, clv
        self.cfg = scoring.load_config()

    def tearDown(self):
        shutil.rmtree(self.tmp)
        os.environ.pop("OE_ROOT", None)

    def st(self):
        return self.state.fold(self.E.read_events())


class TestScoring(Base):
    def test_thresholds(self):
        s = self.scoring.score(fixture_opp()["inputs"], [], self.cfg)
        c = s["criteria"]
        self.assertEqual(c["net_income"], 4)   # $30K in 25-60K band
        self.assertEqual(c["capital"], 5)      # $0
        self.assertEqual(c["time"], 4)         # 3 h/wk
        self.assertEqual(c["time_to_revenue"], 4)
        self.assertEqual(c["downside"], 5)
        self.assertEqual(c["confidence"], 1)   # nothing verified
        self.assertTrue(s["asymmetric"])

    def test_deterministic_and_hashed(self):
        i = fixture_opp()["inputs"]
        self.assertEqual(self.scoring.score(i, [], self.cfg), self.scoring.score(dict(i), [], self.cfg))
        cfg2 = json.loads(json.dumps(self.cfg)); cfg2["groups"]["upside"]["weight"] = 0.31
        self.assertNotEqual(self.scoring.config_hash(self.cfg), self.scoring.config_hash(cfg2))

    def test_downside_flag_caps(self):
        s = self.scoring.score(fixture_opp(downside_flags=["employment contract"])["inputs"], [], self.cfg)
        self.assertEqual(s["criteria"]["downside"], 2)
        self.assertFalse(s["asymmetric"])

    def test_confidence_from_verifier_only(self):
        ev = [{"domain": "a.com", "kind": "demand", "check": {"verified": True, "supports_claim": "yes", "tier": "B"}},
              {"domain": "b.gov", "kind": "pricing", "check": {"verified": True, "supports_claim": "yes", "tier": "B"}}]
        self.assertEqual(self.scoring.confidence_level(ev), 4)
        self.assertEqual(self.scoring.confidence_level(ev[:1]), 2)
        self.assertEqual(self.scoring.confidence_level([{"domain": "a.com", "kind": "demand", "check": None}]), 1)
        ev[0]["check"]["tier"] = "A"
        self.assertEqual(self.scoring.confidence_level(ev), 5)

    def test_incomplete_inputs_not_scored(self):
        i = fixture_opp()["inputs"]; del i["competition"]
        s = self.scoring.score(i, [], self.cfg)
        self.assertFalse(s["complete"]); self.assertIn("competition", s["missing"])


class TestLedger(Base):
    def test_chain_detects_tampering(self):
        self.ops.ingest_scout(scout_run())
        p = self.E.ledger_path()
        ok, _ = self.E.verify_chain(self.E.read_events()); self.assertTrue(ok)
        lines = p.read_text().splitlines()
        lines[1] = lines[1].replace("Test Opp", "Edited Opp")
        p.write_text("\n".join(lines) + "\n")
        ok, msg = self.E.verify_chain(self.E.read_events())
        self.assertFalse(ok); self.assertIn("hash", msg)
        with self.assertRaises(self.E.LedgerError):
            self.E.append("note.added", "system", "x", {"note": "n"})

    def test_scout_validation(self):
        bad = fixture_opp(); del bad["kill_test"]
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_scout(scout_run(opps=[bad]))
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_scout(scout_run(cash=5))
        self.assertEqual(self.E.read_events(), [])

    def test_duplicates_skipped_and_logged(self):
        self.ops.ingest_scout(scout_run())
        r = self.ops.ingest_scout(scout_run(run_id="scout-2"))
        self.assertEqual(r["added"], []); self.assertEqual(r["skipped"][0]["key"], "test-opp")

    def test_gates(self):
        self.ops.ingest_scout(scout_run())
        v = {"run_id": "verify-1", "checks": [check("test-opp", "test-opp#e1")],
             "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated", "challenges": "c"}]}
        self.assertEqual(self.ops.ingest_verification(v)["test-opp"], "research_candidate")
        v2 = {"run_id": "verify-2", "checks": [check("test-opp", "test-opp#e2")],
              "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated", "challenges": "c"}]}
        self.assertEqual(self.ops.ingest_verification(v2)["test-opp"], "validated")

    def test_verifier_lower_recommendation_wins(self):
        self.ops.ingest_scout(scout_run())
        v = {"run_id": "verify-1", "checks": [check("test-opp", "test-opp#e1"), check("test-opp", "test-opp#e2")],
             "assessments": [{"opportunity": "test-opp", "recommended_stage": "speculative", "challenges": "doubt"}]}
        self.assertEqual(self.ops.ingest_verification(v)["test-opp"], "speculative")

    def test_verifier_rules(self):
        self.ops.ingest_scout(scout_run())
        with self.assertRaises(self.ops.RuleViolation):  # supporting check without quote
            self.ops.ingest_verification({"run_id": "v", "checks": [check("test-opp", "test-opp#e1", quote="")]})
        with self.assertRaises(self.ops.RuleViolation):  # cannot verify own run's evidence
            self.ops.ingest_verification({"run_id": "scout-1x", "checks": []} | {"run_id": "scout-1"})
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_verification({"run_id": "v", "checks": [], "assessments": [{"opportunity": "test-opp", "recommended_stage": "execution_ready"}]})

    def test_unsupported_evidence_not_verified(self):
        self.ops.ingest_scout(scout_run())
        self.ops.ingest_verification({"run_id": "v", "checks": [check("test-opp", "test-opp#e1", supports="no", quote="")],
                                      "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated"}]})
        o = self.st()["opps"]["test-opp"]
        self.assertEqual(o["stage"], "speculative")
        self.assertFalse(o["evidence"]["test-opp#e1"]["check"]["verified"])

    def test_rejection_needs_reason_and_note(self):
        self.ops.ingest_scout(scout_run())
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.reject("test-opp", "because", "x")
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.reject("test-opp", "saturated_market", " ")
        self.ops.reject("test-opp", "saturated_market", "five funded competitors")
        o = self.st()["opps"]["test-opp"]
        self.assertEqual(o["stage"], "rejected"); self.assertEqual(o["rejection"]["reason"], "saturated_market")

    def test_verifier_rejection_recorded(self):
        self.ops.ingest_scout(scout_run())
        self.ops.ingest_verification({"run_id": "v", "checks": [], "assessments": [
            {"opportunity": "test-opp", "reject": {"reason": "insufficient_evidence", "note": "no source loads"}}]})
        self.assertEqual(self.st()["opps"]["test-opp"]["rejection"]["actor"], "verifier")


class TestHumanGate(Base):
    def _validated(self):
        self.ops.ingest_scout(scout_run())
        self.ops.ingest_verification({"run_id": "v", "checks": [check("test-opp", "test-opp#e1"), check("test-opp", "test-opp#e2")],
                                      "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated"}]})

    def _approval(self, decision="approve", limit=50, key="test-opp"):
        f = self.tmp / "approvals" / "a.md"
        f.write_text(f"Opportunity: {key}\nDecision: {decision}\nApproved by: Matt\nSpend limit USD: {limit}\nScope: test\n")
        return f

    def test_uncommitted_approval_refused(self):
        self._validated()
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.record_decision("test-opp", str(self._approval()))

    def test_agent_cannot_approve(self):
        self._validated()
        os.environ["OE_AGENT_RUN"] = "1"; os.environ["OE_SKIP_GIT_CHECK"] = "1"
        try:
            with self.assertRaises(self.ops.RuleViolation):
                self.ops.record_decision("test-opp", str(self._approval()))
        finally:
            os.environ.pop("OE_AGENT_RUN")

    def test_approval_moves_to_execution_ready(self):
        self._validated()
        os.environ["OE_SKIP_GIT_CHECK"] = "1"
        self.assertEqual(self.ops.record_decision("test-opp", str(self._approval())), "execution_ready")

    def test_wrong_key_refused(self):
        self._validated()
        os.environ["OE_SKIP_GIT_CHECK"] = "1"
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.record_decision("test-opp", str(self._approval(key="other-opp")))

    def test_spend_rules(self):
        self._validated()
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.log_cost(10, "ads", "test ad")
        os.environ["OE_SKIP_GIT_CHECK"] = "1"
        f = self._approval(limit=50)
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.log_cost(60, "ads", "over limit", str(f), "test-opp")
        self.ops.log_cost(40, "ads", "ok", str(f), "test-opp")
        self.ops.log_cost(0, "time-only", "no cash")

    def test_experiment_only_when_execution_ready(self):
        self._validated()
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.start_experiment("test-opp", "x1", "d", 0, "k")
        os.environ["OE_SKIP_GIT_CHECK"] = "1"
        self.ops.record_decision("test-opp", str(self._approval()))
        self.ops.start_experiment("test-opp", "x1", "d", 0, "k")
        self.ops.finish_experiment("test-opp", "x1", "failure", 0, 0, "no replies")
        x = self.st()["opps"]["test-opp"]["experiments"][0]
        self.assertEqual(x["outcome"], "failure")


class TestCLV(Base):
    def _csv(self, n, edge, seed=1, other=True):
        rng = random.Random(seed)
        f = self.tmp / "bets.csv"
        with f.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["date", "odds_taken", "closing_odds", "closing_odds_other_side", "stake", "result"])
            for i in range(n):
                close = 1.91
                taken = round(close * (1 + edge), 3)
                p_true = 1 / 2.0  # fair coin, closing no-vig = 2.0
                res = "win" if rng.random() < p_true else "loss"
                w.writerow([f"2025-{1 + i % 12:02d}-{1 + i % 28:02d}", taken, close, close if other else "", 100, res])
        return f

    def test_odds_conversion(self):
        self.assertAlmostEqual(self.clv.to_decimal("-110"), 1.909, places=3)
        self.assertAlmostEqual(self.clv.to_decimal("+150"), 2.5)
        self.assertAlmostEqual(self.clv.to_decimal("1.91"), 1.91)

    def test_no_vig(self):
        fair, nv = self.clv.fair_close(1.91, 1.91)
        self.assertTrue(nv); self.assertAlmostEqual(fair, 2.0)

    def test_small_sample_insufficient(self):
        r = self.clv.audit(self._csv(100, 0.05), holdout_from="2025-06-01")
        self.assertEqual(r["verdict"]["label"], "insufficient_evidence")

    def test_positive_clv_detected(self):
        r = self.clv.audit(self._csv(1500, 0.08, seed=3), holdout_from="2025-01-01")
        self.assertGreater(r["overall"]["mean_clv"], 0)
        self.assertIn(r["verdict"]["label"], ("edge_supported", "clv_positive_roi_unproven"))

    def test_negative_clv_flagged(self):
        r = self.clv.audit(self._csv(1500, -0.06, seed=4), holdout_from="2025-01-01")
        self.assertEqual(r["verdict"]["label"], "no_edge")

    def test_no_holdout_never_supports_edge(self):
        r = self.clv.audit(self._csv(1500, 0.08, seed=3))
        self.assertEqual(r["verdict"]["label"], "insufficient_evidence")


class TestReport(Base):
    def test_report_outputs(self):
        self.ops.ingest_scout(scout_run())
        self.ops.reject("test-opp", "saturated_market", "crowded")
        r = self.report.write_all(self.tmp / "reports")
        html = (self.tmp / "reports" / "dashboard.html").read_text()
        md = (self.tmp / "reports" / "brief.md").read_text()
        self.assertIn("saturated_market", html); self.assertIn("Rejected opportunities", md)
        self.assertTrue((self.tmp / "data" / "ledger.db").exists())
        self.assertTrue(r["chain_ok"])


if __name__ == "__main__":
    unittest.main()
