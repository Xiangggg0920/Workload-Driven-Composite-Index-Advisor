"""Prepare fresh local benchmark databases or check a saved 3A acceptance."""
from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import duckdb
import psycopg
from dotenv import load_dotenv
from psycopg import sql

from advisor.statistics import read_statistics
from analysis.sf1_budget import require_acceptance
from dataset import tpch
from dataset.prepare_sf1 import (
    EXPECTED_ROWS, GIB, ROOT, SMOKE, SOURCE, TARGET, check_space,
    read_rows, smoke_snapshot, verify_target,
)
from dataset import prepare_sf1, verify_sf1


DEFAULT_ACCEPTANCE = ROOT / "benchmark/results/setup/acceptance.json"
SMOKE_CSV = SOURCE.parent / "sf0.01"
SMOKE_ROWS = (15000, 60175)


def inspect_server():
    with psycopg.connect(dbname="postgres", autocommit=True, connect_timeout=5) as db:
        db.read_only = True
        address, standby, data_directory = read_rows(
            db, "SELECT inet_server_addr()::text, pg_is_in_recovery(), current_setting('data_directory')"
        )[0]
        if not address or not ipaddress.ip_interface(address).ip.is_loopback or standby:
            raise ValueError("Use a local PostgreSQL primary for the experiment.")
        databases = dict(read_rows(
            db, "SELECT datname, pg_encoding_to_char(encoding) = 'UTF8' AND datlocprovider = 'c' "
                "FROM pg_database WHERE datname IN (%s, %s, 'template0')", (SMOKE, TARGET)
        ))
    return databases, Path(data_directory)


def check_existing(acceptance_path, databases, data_directory, budgets_path=None):
    acceptance = json.loads(acceptance_path.read_text(encoding="utf-8-sig"))
    require_acceptance(acceptance)
    if not databases.get(TARGET):
        raise ValueError("advisor_benchmark is missing or is not UTF8/libc.")
    if not all(item["sufficient"] for item in check_space((ROOT, data_directory), 10 * GIB).values()):
        raise ValueError("Keep at least 10 GiB free on the project and database volumes.")
    if any(acceptance[table]["rows"] != count for table, count in EXPECTED_ROWS.items()):
        raise ValueError("3A acceptance has unexpected SF1 row counts.")
    verify_target()
    with psycopg.connect(dbname=TARGET, autocommit=True, connect_timeout=5) as db:
        db.read_only = True
        if [list(row) for row in verify_sf1.schema(db)] != acceptance["schema"]:
            raise ValueError("Current schema differs from the 3A acceptance.")
        if budgets_path:
            budgets = json.loads(budgets_path.read_text(encoding="utf-8-sig"))
            with db.transaction(force_rollback=True):
                catalog = {name: asdict(table) for name, table in read_statistics(db).items()}
            if budgets.get("database") != TARGET or budgets.get("catalog") != catalog:
                raise ValueError("3B statistics changed. Omit -Budgets to make a new budget report.")
    print(f"SF1 ready. Acceptance: {acceptance_path}")


def prepare_smoke(databases):
    if SMOKE not in databases:
        if not SMOKE_CSV.exists():
            tpch.generate(Decimal("0.01"), SMOKE_CSV)
        # A duplicate database error must abort before COPY, even on a concurrent setup.
        with psycopg.connect(dbname="postgres", autocommit=True, connect_timeout=5) as db:
            db.execute(sql.SQL("CREATE DATABASE {} WITH TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER libc")
                       .format(sql.Identifier(SMOKE)))
        tpch.load(SMOKE_CSV, f"dbname={SMOKE}")
    snapshot = smoke_snapshot()
    if tuple(snapshot["counts"]) != SMOKE_ROWS or snapshot["indexes"]:
        raise ValueError("Existing smoke data does not match the index-free SF0.01 baseline.")
    # An existing smoke database may have been created in another checkout.
    cache = SOURCE.parent / ".duckdb-extensions"
    cache.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(":memory:", config={"extension_directory": str(cache)}) as generator:
        generator.execute("INSTALL tpch")


def setup_fresh(databases, data_directory, acceptance):
    if acceptance.exists() or SOURCE.exists():
        raise ValueError("An SF1 directory or acceptance file already exists. Review the previous setup first.")
    if not databases.get(SMOKE, databases.get("template0", False)):
        raise ValueError("Smoke setup needs a UTF8/libc database template or an existing UTF8/libc smoke database.")
    if not all(item["sufficient"] for item in check_space((ROOT, data_directory), 20 * GIB).values()):
        raise ValueError("Keep at least 20 GiB free on the project and database volumes.")
    if input("Prepare SF0.01 if needed and create advisor_benchmark? Type SETUP: ") != "SETUP":
        print("Setup cancelled.")
        return
    prepare_smoke(databases)

    work = acceptance.parent / ("setup-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
                                + "-" + uuid4().hex[:8])
    work.mkdir(parents=True)
    preflight = work / "preflight.json"
    smoke_before = work / "smoke-before.json"
    load = work / "load.json"
    if prepare_sf1.main(["--output", str(preflight)]) != 0:
        raise ValueError(f"SF1 preflight did not pass. See {preflight}.")
    with smoke_before.open("x", encoding="utf-8") as stream:
        json.dump({"tables": verify_sf1.smoke_digest()}, stream, indent=2)
    if prepare_sf1.main(["--execute", "--confirm-database", TARGET, "--output", str(load)]) != 0:
        raise ValueError(f"SF1 load did not finish. See {load}.")
    if verify_sf1.main(["--load-report", str(load), "--start-state", str(preflight),
                       "--smoke-before", str(smoke_before), "--output", str(acceptance)]) != 0:
        raise ValueError(f"SF1 acceptance did not pass. See {acceptance}.")
    print(f"SF1 ready. Acceptance: {acceptance}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acceptance", type=Path, default=DEFAULT_ACCEPTANCE)
    parser.add_argument("--check", action="store_true", help="check an existing SF1 database without writing")
    parser.add_argument("--budgets", type=Path, help="check current statistics against a saved 3B report")
    args = parser.parse_args(argv)
    if args.budgets and not args.check:
        parser.error("--budgets requires --check")
    load_dotenv(ROOT / ".env")
    try:
        databases, data_directory = inspect_server()
        if args.check or TARGET in databases:
            check_existing(args.acceptance, databases, data_directory, args.budgets)
        else:
            setup_fresh(databases, data_directory, args.acceptance)
    except (ValueError, TypeError, RuntimeError, OSError, KeyError, EOFError, duckdb.Error, psycopg.Error) as exc:
        message = (exc.diag.message_primary or type(exc).__name__) if isinstance(exc, psycopg.Error) else str(exc)
        print(f"Setup check failed: {message}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
