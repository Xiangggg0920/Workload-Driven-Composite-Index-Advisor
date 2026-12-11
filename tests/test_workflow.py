"""Offline checks for the setup gate and descriptive result files."""
import hashlib
import io
import json
import os
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from analysis import strategy_progress, strategy_results
from dataset import setup_environment as setup
from strategy_benchmark.artifacts import cell_filename
from strategy_benchmark.engine import execute
from strategy_benchmark.plan import seal
from tests.test_strategy_benchmark import FakeDatabase, SOURCE, fixture
from tests.test_strategy_progress import complete_runner


class SetupWorkflowTests(unittest.TestCase):
    def test_existing_target_checks_acceptance_instead_of_building(self):
        databases = {setup.TARGET: True}
        with patch.object(setup, "inspect_server", return_value=(databases, Path("pgdata"))), \
             patch.object(setup, "check_existing") as check, \
             patch.object(setup, "setup_fresh") as fresh:
            self.assertEqual(setup.main(["--acceptance", "existing.json"]), 0)
        check.assert_called_once_with(Path("existing.json"), databases, Path("pgdata"), None)
        fresh.assert_not_called()

    def test_read_only_check_cannot_fall_through_to_building(self):
        with patch.object(setup, "inspect_server", return_value=({}, Path("pgdata"))), \
             patch.object(setup, "setup_fresh") as fresh, \
             patch("psycopg.connect") as connect:
            self.assertEqual(setup.main(["--check", "--acceptance", "missing.json"]), 2)
        fresh.assert_not_called()
        connect.assert_not_called()

    def test_fresh_setup_preserves_preflight_snapshot_load_acceptance_order(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            acceptance = root / "setup" / "acceptance.json"
            order = []

            def prepare(args):
                order.append("load" if "--execute" in args else "preflight")
                return 0

            def verify(args):
                order.append("acceptance")
                snapshot = Path(args[args.index("--smoke-before") + 1])
                self.assertEqual(json.loads(snapshot.read_text()), {"tables": {"smoke": "check"}})
                self.assertEqual(Path(args[-1]), acceptance)
                return 0

            with patch.object(setup, "SOURCE", root / "sf1"), \
                 patch.object(setup, "check_space", return_value={"drive": {"sufficient": True}}), \
                 patch("builtins.input", return_value="SETUP"), \
                 patch.object(setup, "prepare_smoke", side_effect=lambda _: order.append("smoke")), \
                 patch.object(setup.prepare_sf1, "main", side_effect=prepare), \
                 patch.object(setup.verify_sf1, "smoke_digest", return_value={"smoke": "check"}), \
                 patch.object(setup.verify_sf1, "main", side_effect=verify):
                setup.setup_fresh({"template0": True}, root, acceptance)
            self.assertEqual(order, ["smoke", "preflight", "load", "acceptance"])

    def test_stale_budget_report_is_rejected(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            acceptance, budgets = root / "acceptance.json", root / "budget.json"
            acceptance.write_text(json.dumps({
                "database": setup.TARGET, "passed": True, "checks": {"ok": True},
                "schema": [["orders"]], **{k: {"rows": v} for k, v in setup.EXPECTED_ROWS.items()},
            }))
            budgets.write_text(json.dumps({"database": setup.TARGET, "catalog": {"old": {}}}))
            with patch.object(setup, "check_space", return_value={"drive": {"sufficient": True}}), \
                 patch.object(setup, "verify_target"), \
                 patch.object(setup.verify_sf1, "schema", return_value=[("orders",)]), \
                 patch.object(setup, "read_statistics", return_value={}), \
                 patch("psycopg.connect"):
                with self.assertRaisesRegex(ValueError, "statistics changed"):
                    setup.check_existing(acceptance, {setup.TARGET: True}, root, budgets)


class WorkflowResultTests(unittest.TestCase):
    def test_descriptive_run_keeps_ids_and_can_be_read_by_analysis_and_progress(self):
        plan, _ = fixture(rounds=1)
        plan["artifact_naming"] = "descriptive-v1"
        plan["measurement"].update(warmup=0, repeats=3)
        plan["plan_sha256"] = seal(plan)
        shared = {"indexes": [], "builds": 0, "cleanup_attempts": 0}

        def runner(connection, statements, report, config):
            raw = complete_runner(connection, statements, report, config)
            for query in raw["queries"]:
                query["sql_sha256"] = hashlib.sha256(query["sql"].encode()).hexdigest()
                for sample in query["measurements"]:
                    sample["started_at"] = "2026-01-01T00:00:00Z"
            return raw

        with TemporaryDirectory() as temp, redirect_stdout(io.StringIO()) as stdout:
            run = Path(temp) / "run"
            execute(plan, SOURCE, run, plan["plan_sha256"], runner=runner,
                    database_factory=lambda **kw: FakeDatabase(plan, shared, **kw))
            first = plan["schedule"][0]
            name = cell_filename(plan, first)
            expected = f"round-01_{first['budget_mib']:04d}MiB_{first['strategy']}_{first['id']}.json"
            self.assertEqual(name, expected)
            self.assertTrue((run / name).is_file())
            self.assertTrue((run / cell_filename(plan, first, runner=True)).is_file())
            self.assertEqual(cell_filename({}, first), first["id"] + ".json")
            for path in run.glob("round-*.json"):
                os.utime(path, (time.time() - 4, time.time() - 4))
            with patch("sys.argv", ["progress", "--run-dir", str(run)]):
                strategy_progress.main()
            self.assertEqual(json.loads(stdout.getvalue())["completed_cell_files"], 12)
            output = Path(temp) / "analysis"
            strategy_results.main(["--run-dir", str(run), "--output-dir", str(output)])
            report = json.loads((output / "experiment-summary.json").read_text())
            self.assertEqual(report["successful_measurements"], 12 * 20 * 3)
            self.assertEqual(report["artifact_issues"], [])
            self.assertIn("3 query measurements", report["method"]["replication_unit"])
            self.assertIn(name, (output / "measurement-attempts.csv").read_text())
            self.assertTrue((output / "exp3-storage-vs-time-saved.png").is_file())
