import csv
import json
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def fixture_opp(key="test-opp", title=None, **inputs):
    base = {
        "income_conservative_usd": 5000, "income_base_usd": 30000, "income_upside_usd": 80000,
        "operating_cost_usd_per_year": 0, "capital_usd": 0, "setup_hours": 20, "maintenance_hours_per_month": 12,
        "automation": 3, "scalability": 3, "months_to_first_revenue": 2, "max_loss_usd": 50,
        "support": {"income": [f"{key}#e2"], "hours": "assumption"},
    }
    base.update(inputs)
    return {
        "key": key, "title": title or key.replace("-", " ").title(), "category": "consulting",
        "track": "A", "income_type": "active", "legality_status": "clear",
        "summary": f"summary about {key}", "hypothesis": "h", "kill_test": "k", "estimates_basis": "b",
        "first_experiment": {"description": "d", "cost_usd": 0, "hours": 2, "success_metric": "m", "kill_threshold": "kt"},
        "inputs": base,
        "evidence": [
            {"id": f"{key}#e1", "url": f"https://www.sam.gov/opp/{key}", "kind": "demand", "claim": "RFPs exist"},
            {"id": f"{key}#e2", "url": f"https://www.bls.gov/{key}", "kind": "pricing", "claim": "wages"},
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
    def ev(self, verified=True, origin="scout", kind="demand", domain="a.com", tier="B", eid="test-opp#e2"):
        return {"id": eid, "domain": domain, "kind": kind, "origin": origin,
                "check": {"verified": verified, "supports_claim": "yes", "tier": tier} if verified is not None else None}

    def test_thresholds_and_weights(self):
        s = self.scoring.score(fixture_opp()["inputs"], [self.ev()], self.cfg)
        c = s["criteria"]
        self.assertEqual(c["net_income"], 4)          # $30K base, supported by verified e2
        self.assertEqual(c["time_roi"], 5)            # 30000 / (20 + 144) h = $183/h
        self.assertAlmostEqual(sum(v["weight"] for v in self.cfg["criteria"].values()), 1.0)

    def test_time_roi_uses_setup_plus_maintenance(self):
        s = self.scoring.score(fixture_opp()["inputs"], [self.ev()], self.cfg)
        self.assertEqual(s["year_one_hours"], 164.0)
        self.assertAlmostEqual(s["return_per_hour_usd"], round(30000 / 164, 2))

    def test_unsupported_income_drops_one_level(self):
        i = fixture_opp(support={"income": "assumption"})["inputs"]
        s = self.scoring.score(i, [self.ev()], self.cfg)
        self.assertIn("income", s["unsupported"])
        self.assertEqual(s["criteria"]["net_income"], 3)   # $30K is level 4, minus 1

    def test_unverified_support_is_unsupported(self):
        s = self.scoring.score(fixture_opp()["inputs"], [self.ev(verified=None)], self.cfg)
        self.assertIn("income", s["unsupported"])

    def test_income_cap_stops_tiny_income_ranking_high(self):
        i = fixture_opp(income_conservative_usd=500, income_base_usd=1500, income_upside_usd=3000, setup_hours=1,
                        maintenance_hours_per_month=0, automation=5, scalability=5, support={"income": ["test-opp#e2"]})["inputs"]
        s = self.scoring.score(i, [self.ev()], self.cfg)
        self.assertTrue(s["capped"]); self.assertEqual(s["income_multiplier"], 0.4)
        self.assertGreater(s["raw_score"], 60); self.assertLess(s["score"], 35)
        mid = self.scoring.score(fixture_opp(automation=2, scalability=2)["inputs"], [self.ev()], self.cfg)
        self.assertGreater(mid["score"], s["score"])   # a $30K, more effortful idea outranks it

    def test_deterministic_and_hashed(self):
        i = fixture_opp()["inputs"]
        self.assertEqual(self.scoring.score(i, [], self.cfg), self.scoring.score(dict(i), [], self.cfg))
        cfg2 = json.loads(json.dumps(self.cfg)); cfg2["criteria"]["automation"]["weight"] = 0.16
        self.assertNotEqual(self.scoring.config_hash(self.cfg), self.scoring.config_hash(cfg2))

    def test_downside_flag_caps(self):
        s = self.scoring.score(fixture_opp(downside_flags=["employment contract"])["inputs"], [], self.cfg)
        self.assertEqual(s["criteria"]["downside"], 2)

    def test_evidence_levels_need_independence_for_4(self):
        two = [self.ev(domain="a.com"), self.ev(domain="b.gov", kind="pricing", eid="x")]
        self.assertEqual(self.scoring.evidence_level(two), 3)
        two[1]["origin"] = "verifier"
        self.assertEqual(self.scoring.evidence_level(two), 4)
        self.assertEqual(self.scoring.evidence_level(two[:1]), 2)
        self.assertEqual(self.scoring.evidence_level([self.ev(verified=None)]), 1)
        two[0]["check"]["tier"] = "A"
        self.assertEqual(self.scoring.evidence_level(two), 5)

    def test_incomplete_inputs_not_scored(self):
        i = fixture_opp()["inputs"]; del i["setup_hours"]
        s = self.scoring.score(i, [], self.cfg)
        self.assertFalse(s["complete"]); self.assertIn("setup_hours", s["missing"])

    def test_v1_inputs_normalised(self):
        v1 = {"net_income_low_usd": 0, "net_income_base_usd": 10000, "net_income_high_usd": 20000, "hours_per_week": 3}
        n = self.scoring.normalize_inputs(v1)
        self.assertEqual(n["income_base_usd"], 10000); self.assertEqual(n["maintenance_hours_per_month"], 13.0)

    def test_gates(self):
        o = fixture_opp(); o["classification"] = {"legality_status": "prohibited"}
        g = self.scoring.gates(o, [self.ev()], self.cfg)
        self.assertFalse(g["qualified"]); self.assertFalse(g["legality"]["pass"])
        o = fixture_opp(max_loss_usd=20000); o["classification"] = {"legality_status": "clear"}
        self.assertFalse(self.scoring.gates(o, [self.ev()], self.cfg)["risk"]["pass"])
        o = fixture_opp(); o["classification"] = {"legality_status": "clear"}
        self.assertFalse(self.scoring.gates(o, [], self.cfg)["evidence"]["pass"])
        g = self.scoring.gates(o, [self.ev()], self.cfg)
        self.assertTrue(g["qualified"]); self.assertTrue(g["zero_cost_test"])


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
        # two verified Scout sources are not enough: validation needs one the Verifier found itself
        self.assertEqual(self.ops.ingest_verification(v2)["test-opp"], "research_candidate")
        v3 = {"run_id": "verify-3", "new_evidence": [dict(check("test-opp", "test-opp#v1"), id="test-opp#v1", url="https://www.census.gov/x", kind="market_size", claim="independent")],
              "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated"}]}
        self.assertEqual(self.ops.ingest_verification(v3)["test-opp"], "validated")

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
                                      "new_evidence": [dict(check("test-opp", "test-opp#v1"), id="test-opp#v1", url="https://www.census.gov/x", kind="market_size", claim="independent")],
                                      "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated"}]})
        assert self.st()["opps"]["test-opp"]["stage"] == "validated"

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


class TestV2Controls(Base):
    def test_scout_run_needs_v2_fields(self):
        bad = fixture_opp(); del bad["track"]; del bad["inputs"]["support"]; bad["first_experiment"].pop("kill_threshold")
        with self.assertRaises(self.ops.RuleViolation) as cm:
            self.ops.ingest_scout(scout_run(opps=[bad]))
        msg = str(cm.exception)
        self.assertIn("track", msg); self.assertIn("support", msg); self.assertIn("kill_threshold", msg)

    def test_near_duplicate_needs_new_information(self):
        self.ops.ingest_scout(scout_run(opps=[fixture_opp("county-hazard-plan-work", title="County hazard mitigation plan consulting work")]))
        dup = fixture_opp("hazard-plan-consulting", title="Hazard mitigation plan consulting work for counties")
        r = self.ops.ingest_scout(scout_run(run_id="s2", opps=[dup]))
        self.assertEqual(r["added"], []); self.assertEqual(r["skipped"][0]["near_duplicate_of"], "county-hazard-plan-work")
        dup2 = dict(dup, new_information="New state program funds plan updates in 2027")
        r = self.ops.ingest_scout(scout_run(run_id="s3", opps=[dup2]))
        self.assertEqual(r["added"], ["hazard-plan-consulting"])

    def test_blind_estimate_keeps_conservative_value(self):
        self.ops.ingest_scout(scout_run())
        self.ops.ingest_verification({"run_id": "v", "blind_estimates": {"test-opp": {"income_base_usd": 12000, "setup_hours": 60, "maintenance_hours_per_month": 4, "notes": "n"}}})
        i = self.scoring.normalize_inputs(self.st()["opps"]["test-opp"]["inputs"])
        self.assertEqual(i["income_base_usd"], 12000)   # lower than Scout's 30000 -> taken
        self.assertEqual(i["setup_hours"], 60)          # higher than Scout's 20 -> taken
        self.assertEqual(i["maintenance_hours_per_month"], 12)  # Scout's higher value kept

    def test_independent_evidence_must_be_new(self):
        self.ops.ingest_scout(scout_run())
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_verification({"run_id": "v", "new_evidence": [dict(check("test-opp", "x"), id="test-opp#v1", url="https://www.sam.gov/opp/test-opp", kind="demand", claim="c")]})

    def test_calibration_cannot_raise_income_or_cut_hours(self):
        self.ops.ingest_scout(scout_run())
        cl = {"track": "A", "income_type": "active", "legality_status": "clear"}
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_calibration({"run_id": "c1", "updates": [{"opportunity": "test-opp", "classification": cl, "inputs": {"income_base_usd": 50000}}]})
        with self.assertRaises(self.ops.RuleViolation):
            self.ops.ingest_calibration({"run_id": "c1", "updates": [{"opportunity": "test-opp", "classification": cl, "inputs": {"setup_hours": 5}}]})
        self.ops.ingest_calibration({"run_id": "c1", "updates": [{"opportunity": "test-opp", "classification": dict(cl, track="B"), "inputs": {"income_base_usd": 20000}}]})
        o = self.st()["opps"]["test-opp"]
        self.assertEqual(o["classification"]["track"], "B")

    def test_needs_review_caps_stage(self):
        o = fixture_opp(); o["legality_status"] = "needs_review"
        self.ops.ingest_scout(scout_run(opps=[o]))
        self.ops.ingest_verification({"run_id": "v", "checks": [check("test-opp", "test-opp#e1"), check("test-opp", "test-opp#e2")],
                                      "new_evidence": [dict(check("test-opp", "x"), id="test-opp#v1", url="https://www.census.gov/x", kind="market_size", claim="c")],
                                      "assessments": [{"opportunity": "test-opp", "recommended_stage": "validated"}]})
        self.assertEqual(self.st()["opps"]["test-opp"]["stage"], "research_candidate")

    def test_redact_removes_scout_numbers(self):
        from engine import analysis
        src = self.tmp / "run.json"; dst = self.tmp / "red.json"
        src.write_text(json.dumps(scout_run()))
        red = analysis.redact_run(src, dst)
        txt = dst.read_text()
        self.assertNotIn("income_base_usd", txt); self.assertNotIn("estimates_basis", txt)
        self.assertEqual(len(red["opportunities"][0]["evidence"]), 2)

    def test_sensitivity_runs(self):
        from engine import analysis
        self.ops.ingest_scout(scout_run(opps=[fixture_opp("one-opp"), fixture_opp("two-opp", income_base_usd=8000, support={"income": "assumption"})]))
        self.ops.ingest_verification({"run_id": "v", "checks": [check("one-opp", "one-opp#e2"), check("two-opp", "two-opp#e2")]})
        s = analysis.sensitivity()
        self.assertEqual(s["scenarios"], 13)  # time_to_revenue at 5% cannot drop by 5 points
        self.assertEqual(set(s["base_rank"]), {"one-opp", "two-opp"})


class TestReport(Base):
    def test_report_outputs(self):
        self.ops.ingest_scout(scout_run())
        self.ops.reject("test-opp", "saturated_market", "crowded")
        r = self.report.write_all(self.tmp / "reports")
        html = (self.tmp / "reports" / "dashboard.html").read_text()
        md = (self.tmp / "reports" / "brief.md").read_text()
        self.assertIn("saturated_market", html); self.assertIn("Rejected opportunities", md)
        self.assertIn("Track A", md)
        self.assertTrue((self.tmp / "data" / "ledger.db").exists())
        self.assertTrue(r["chain_ok"])


if __name__ == "__main__":
    unittest.main()
