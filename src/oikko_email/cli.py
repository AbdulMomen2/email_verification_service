"""Command-line entry point."""

import argparse
import csv
import json
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict
from functools import partial
from importlib.metadata import version
from io import StringIO
from pathlib import Path

from oikko_email.calibration import evaluate_file
from oikko_email.campaigns.profile import PROFILES
from oikko_email.campaigns.suppression import load_suppression
from oikko_email.feasibility import FIELDS, run_scorecard, summarize
from oikko_email.lists.report import verify_file
from oikko_email.verification.address import inspect_address
from oikko_email.verification.engine import Verifier
from oikko_email.verification.identity import check_health, identity_from_environment
from oikko_email.verification.local_smtp import run_lab
from oikko_email.verification.routing import make_lookup
from oikko_email.verification.smtp_fixture import fixture_verifier, running_fixture
from oikko_email.verification.smtp_probe import SmtpProber
from oikko_email.workflow import evaluate_address


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Oikko AI campaign readiness engine.")
    parser.add_argument("--version", action="version", version=version("oikko-email"))
    parser.add_argument("--log-level", choices=("WARNING", "INFO", "DEBUG"), default="WARNING")
    commands = parser.add_subparsers(dest="command")
    scorecard = commands.add_parser("feasibility-scorecard", help="Summarize Stage 0 results.")
    scorecard.add_argument("observations", type=Path)
    calibration = commands.add_parser("evaluate-scores", help="Evaluate scores on labeled cases.")
    calibration.add_argument("observations", type=Path)
    calibration.add_argument("--risk-threshold", type=int, default=30)
    lab = commands.add_parser("verify-lab", help="Run the isolated local SMTP verification lab.")
    lab.add_argument("--observations", type=Path, help="Write a new Stage 0 observations CSV.")
    domain = commands.add_parser("check-domain", help="Inspect domain-level DNS routing.")
    domain.add_argument("domain")
    single = commands.add_parser(
        "verify-email",
        help="Verify email addresses (valid, invalid, accept_all, risky, unknown, do_not_mail).",
    )
    single.add_argument("email", nargs="+")
    single.add_argument("--dns", action="store_true", help="Legacy campaign mode: query DNS.")
    single.add_argument(
        "--live",
        action="store_true",
        help="Run the SMTP RCPT probe (needs OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM).",
    )
    single.add_argument(
        "--fixture", action="store_true", help="Probe the built-in loopback fixture server."
    )
    single.add_argument("--no-steps", action="store_true", help="Omit the evidence trail.")
    commands.add_parser("probe-health", help="Check port 25, PTR, identity and blocklists.")
    find = commands.add_parser("find-email", help="Find a person's work email (then verify it).")
    find.add_argument("name", help='Person name, e.g. "Jane Doe"')
    target = find.add_mutually_exclusive_group(required=True)
    target.add_argument("--domain")
    target.add_argument("--website")
    target.add_argument("--company-email", help="Any work email at the company")
    run_list = commands.add_parser(
        "run-list", help="Verify or find emails for any CSV, TSV, XLSX or JSON list."
    )
    run_list.add_argument("input", type=Path)
    run_list.add_argument("--output", type=Path, required=True)
    run_list.add_argument(
        "--mode", choices=("auto", "verify", "find", "find_missing"), default="auto"
    )
    run_list.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="FIELD=COLUMN",
        help="Override detected columns, e.g. --map full_name='Contact Person'",
    )
    for command in (find, run_list):
        command.add_argument("--live", action="store_true", help="Probe real mail servers.")
        command.add_argument("--fixture", action="store_true", help="Use the loopback fixture.")
        command.add_argument("--no-web", action="store_true", help="Skip company website evidence.")
    worker = commands.add_parser(
        "list-worker", help="Run the list-job worker (needs the job database)."
    )
    worker.add_argument("--threads", type=int, default=8)
    mcp = commands.add_parser("mcp", help="Run the MCP server for the finder and verifier.")
    mcp.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    mcp.add_argument("--api-url", help="Proxy to a hosted Oikko API (key in OIKKO_API_KEY).")
    mcp.add_argument("--port", type=int, default=8765, help="HTTP port (http transport).")
    mcp_mode = mcp.add_mutually_exclusive_group()
    mcp_mode.add_argument("--live", action="store_true", help="Probe real mail servers.")
    mcp_mode.add_argument("--fixture", action="store_true", help="Use the loopback fixture.")
    suppress = commands.add_parser(
        "suppression", help="Manage the hashed list of people who must never be contacted."
    )
    suppress.add_argument("action", choices=("add", "remove", "check", "count"))
    suppress.add_argument("email", nargs="*", help="Addresses, or '-' to read one per line.")
    suppress.add_argument(
        "--reason", choices=("opt_out", "complaint", "spam_trap", "data_request"), default="opt_out"
    )
    credits = commands.add_parser("credits", help="Show or add the credits of a workspace.")
    credits.add_argument("action", choices=("show", "add"))
    credits.add_argument("account", help="Email of an account in the workspace, or its tenant id.")
    credits.add_argument("amount", nargs="?", type=int, help="Negative to take credits back.")
    credits.add_argument("--note", default="", help="Shown to the client in the history.")
    requests = commands.add_parser(
        "requests", help="Requests from the website: invitations and privacy questions."
    )
    requests.add_argument("action", choices=("list", "done"), nargs="?", default="list")
    requests.add_argument("id", nargs="?", type=int, help="With done: the request handled.")
    limits = commands.add_parser("limits", help="Show or change what a workspace may use.")
    limits.add_argument("action", choices=("show", "set", "release"), help="release: let lists"
                        " stopped for quality go on")  # fmt: skip
    limits.add_argument("account", help="Email of an account in the workspace, or its tenant id.")
    limits.add_argument("--daily-leads", type=int)
    limits.add_argument("--active-lists", type=int)
    learned = commands.add_parser(
        "report", help="Bounces, unknown answers, refusals and checks per earned credit."
    )
    learned.add_argument("--days", type=int, default=30)
    load = commands.add_parser(
        "load-test", help="Rehearse thousands of clients against simulated mail servers."
    )
    load.add_argument("folder", type=Path, help="New folder for its database, logs and report.")
    load.add_argument("--clients", type=int, default=2000)
    load.add_argument("--leads", type=int, default=500_000)
    load.add_argument("--big", type=int, default=100_000, help="Size of the largest list.")
    load.add_argument("--arrive", type=float, default=300, help="Seconds over which lists arrive.")
    load.add_argument("--port", type=int, default=55439)
    egress = commands.add_parser("egress", help="Show or change our sending addresses.")
    egress.add_argument("action", nargs="?", choices=("show", "resume", "cap"), default="show")
    egress.add_argument("address", nargs="?", help="Host name of the address.")
    egress.add_argument("cap", nargs="?", type=int, help="New daily cap.")
    commands.add_parser("canaries", help="Check every configured provider canary now.")
    bench = commands.add_parser("benchmark", help="Measure accuracy on a labeled CSV.")
    bench.add_argument(
        "--finder",
        action="store_true",
        help="Find rate on people (full_name,domain,mailbox) with simulated mail servers.",
    )
    bench.add_argument("cases", type=Path, help="CSV with email,truth(good|bad)[,note]")
    mode = bench.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="Probe real mail servers.")
    mode.add_argument("--fixture", action="store_true", help="Use the loopback fixture.")
    prove = commands.add_parser(
        "prove", help="Measure the finder and verifier on real companies, within hard limits."
    )
    prove.add_argument("part", choices=("finder", "verifier"))
    prove.add_argument("people", type=Path, help="List with names and company domains.")
    prove.add_argument("--folder", type=Path, required=True, help="Private folder for results.")
    prove.add_argument("--dry-run", action="store_true", help="DNS and websites only.")
    prove.add_argument("--limit", type=int, help="Stop after this many people or addresses.")
    prove.add_argument("--retry", action="store_true", help="Ask again where no answer is final.")
    prove.add_argument("--own", type=Path, help="Mailboxes you own, one per line.")
    prove.add_argument("--per-company", type=int, default=8, help="Recipient checks per company.")
    prove.add_argument(
        "--accept-listed",
        action="store_true",
        help="Go on although this address is on a blocklist; refusals are expected.",
    )
    prove.add_argument("--total", type=int, default=700, help="Recipient checks in total.")
    prove.add_argument(
        "--workers",
        type=int,
        choices=range(1, 33),
        default=2,
        metavar="1-32",
        help="Companies checked at once. Each company and provider keeps its own limit.",
    )
    board = commands.add_parser(
        "scoreboard", help="Our finder next to other tools on the same leads."
    )
    board_actions = board.add_subparsers(dest="action", required=True)
    ours = board_actions.add_parser("ours", help="Answers of a proof run.")
    ours.add_argument("people", type=Path, help="The lead file the proof run read.")
    ours.add_argument("finder_log", type=Path, help="Its finder.jsonl.")
    ours.add_argument("--out", type=Path, required=True)
    fetch = board_actions.add_parser("fetch", help="Ask another tool; asks each lead once.")
    fetch.add_argument("tool", choices=("hunter", "anymailfinder"))
    fetch.add_argument("people", type=Path)
    fetch.add_argument("--key-file", type=Path, required=True, help="File with the API key.")
    fetch.add_argument("--out", type=Path, required=True)
    fetch.add_argument("--limit", type=int, help="Ask at most this many leads now.")
    truth = board_actions.add_parser("truth", help="Bounces and deliveries from Instantly.")
    truth.add_argument("--key-file", type=Path, required=True, help="Read-only Instantly key.")
    truth.add_argument("--out", type=Path, required=True)
    report = board_actions.add_parser("report", help="Score every tool the same way.")
    report.add_argument("people", type=Path)
    report.add_argument("--answers", nargs="+", required=True, metavar="TOOL=FILE")
    report.add_argument("--truth", type=Path)
    outcomes = commands.add_parser(
        "outcomes", help="Learn from what happened to sent mail (Instantly)."
    )
    outcomes.add_argument("--key-file", type=Path, required=True, help="Instantly API key file.")
    outcomes.add_argument("--tenant", required=True, help="Workspace the bounces belong to.")
    key = commands.add_parser(
        "answer-key", help="Replay ranking on confirmed addresses (a fixed test set)."
    )
    key.add_argument("file", type=Path, help="answer key (.jsonl), kept outside the repo")
    key.add_argument("--min-top3", type=float, help="Fail below this share in the top 3.")
    bulk = commands.add_parser("verify-file", help="Generate email-only reports.")
    bulk.add_argument("input", type=Path)
    bulk.add_argument("--email-column", default="Official Business Email")
    bulk.add_argument("--output", type=Path, required=True)
    bulk.add_argument("--dns", action="store_true")
    single.add_argument("--suppression", type=Path)
    bulk.add_argument("--suppression", type=Path)
    single.add_argument(
        "--profile", choices=PROFILES, help="Legacy campaign mode: decide with this profile."
    )
    bulk.add_argument("--profile", default="conservative", choices=PROFILES)
    args = parser.parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(message)s")

    if args.command is None:
        parser.print_help()
        return 0

    try:
        if args.command == "feasibility-scorecard":
            run_scorecard(args.observations, sys.stdout)
        elif args.command == "evaluate-scores":
            print(json.dumps(evaluate_file(args.observations, args.risk_threshold), indent=2))
        elif args.command == "verify-lab":
            observations, cases = run_lab()
            buffer = StringIO()
            writer = csv.DictWriter(buffer, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(observations)
            buffer.seek(0)
            summary = summarize(buffer)
            if args.observations:
                with args.observations.open("x", encoding="utf-8", newline="") as output:
                    output.write(buffer.getvalue())
            print(json.dumps({"mode": "synthetic_loopback", "cases": cases, "scorecard": summary}))
        elif args.command == "probe-health":
            report = check_health(identity_from_environment())
            print(
                json.dumps(
                    {
                        "ready": report.ready,
                        "summary": report.summary,
                        "public_ip": report.public_ip,
                        "checks": [asdict(check) for check in report.checks],
                    }
                )
            )
            return 0 if report.ready else 1
        elif args.command == "benchmark":
            return _benchmark(args)
        elif args.command == "scoreboard":
            return _scoreboard(args)
        elif args.command == "outcomes":
            return _outcomes(args)
        elif args.command == "answer-key":
            from oikko_email.proof import answer_key

            report = answer_key.check(answer_key.read(args.file))
            print(json.dumps(report, indent=2))
            return 1 if args.min_top3 is not None and report["top3"] < args.min_top3 else 0
        elif args.command in {"find-email", "run-list"}:
            return _with_services(args)
        elif args.command == "suppression":
            return _suppression(args)
        elif args.command == "credits":
            return _credits(args)
        elif args.command == "requests":
            return _requests(args)
        elif args.command == "load-test":
            return _load_test(args)
        elif args.command == "report":
            from oikko_email.saas.learning_store import report

            print(json.dumps(report(_job_store(), args.days), indent=1, default=str))
            return 0
        elif args.command == "limits":
            return _limits(args)
        elif args.command == "egress":
            return _egress(args)
        elif args.command == "prove":
            return _prove(args)
        elif args.command == "canaries":
            return _canaries()
        elif args.command == "mcp":
            return _mcp(args)
        elif args.command == "list-worker":
            from oikko_email.pipeline.worker import main as worker_main

            worker_main(args.threads)
            return 0
        elif args.command == "verify-email" and args.profile is None and not args.dns:
            return _verify_emails(args)
        elif args.command == "check-domain":
            candidate = args.domain.strip()
            address = inspect_address(f"routing@{candidate}") if "@" not in candidate else None
            if address is None or address.domain is None:
                raise ValueError("Invalid mail domain")
            print(
                json.dumps(
                    {"domain": address.domain, "routing": asdict(make_lookup()(address.domain))}
                )
            )
        else:
            profile = PROFILES[args.profile or "conservative"]
            suppression = load_suppression(args.suppression) if args.suppression else None
            lookup = make_lookup() if args.dns else None
            if args.command == "verify-email":
                address = inspect_address(args.email[0])
                payload = {
                    "original_email": args.email[0],
                    **asdict(address),
                    **asdict(evaluate_address(address, lookup, suppression, profile=profile)),
                }
            else:
                payload = verify_file(
                    args.input, args.email_column, args.output, lookup, suppression, profile=profile
                )
            print(json.dumps(payload, ensure_ascii=False))
    except UnicodeError:
        parser.exit(2, "Error: Input is not valid UTF-8.\n")
    except OSError as error:
        parser.exit(2, f"Error: File operation failed (errno {error.errno}).\n")
    except (ValueError, csv.Error) as error:
        parser.exit(2, f"Error: {error}\n")
    return 0


def _print_results(results, steps: bool) -> None:
    for result in results:
        payload = result.to_dict()
        if not steps:
            payload.pop("steps")
        print(json.dumps(payload, ensure_ascii=False))


def _verify_emails(args) -> int:
    steps = not args.no_steps
    if args.fixture:
        with running_fixture() as server:
            _print_results(fixture_verifier(server).verify_many(args.email), steps)
        return 0
    prober = None
    if args.live:
        identity = identity_from_environment()
        if identity is None:
            print(
                "Error: set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM for live probing.",
                file=sys.stderr,
            )
            return 2
        prober = SmtpProber(identity)
    _print_results(Verifier(prober=prober).verify_many(args.email), steps)
    return 0


def _key(path: Path) -> str:
    """An API key from a file only its owner can read; never from the command line."""
    if path.stat().st_mode & 0o077:
        raise ValueError(f"{path} can be read by others: run chmod 600 {path}")
    key = path.read_text().strip()
    if not key:
        raise ValueError(f"{path} is empty")
    return key


def _outcomes(args) -> int:
    import httpx

    from oikko_email.proof.scoreboard import instantly_leads
    from oikko_email.saas.send_results import apply, instantly_items
    from oikko_email.saas.verifier_store import (
        PostgresPatternStore,
        PostgresSegmentStore,
        PostgresVerifierCache,
    )

    store = _job_store()
    if store is None:
        raise ValueError("Set OIKKO_JOBS_DSN")
    store.migrate()
    with httpx.Client() as client:
        items = list(instantly_items(instantly_leads(client, _key(args.key_file))))
    counts = apply(
        items,
        patterns=PostgresPatternStore(store),
        segments=PostgresSegmentStore(store),
        bounces=lambda addresses: PostgresVerifierCache(store, args.tenant).add_bounces(
            addresses, source="instantly"
        ),
    )
    print(json.dumps(dict(counts), indent=2))
    return 0


def _scoreboard(args) -> int:
    import httpx

    from oikko_email.proof import scoreboard as board
    from oikko_email.proof.runner import read_people

    if args.action == "ours":
        answers = board.ours_from_proof(read_people(args.people), args.finder_log)
        done = {answer.key for answer in board.read_answers(args.out)}
        for answer in answers:
            if answer.key not in done:
                board.write_answer(args.out, answer)
        print(json.dumps({"added": len(answers) - len(done & {a.key for a in answers})}))
    elif args.action == "fetch":
        with httpx.Client() as client:
            lookup = board.TOOLS[args.tool](client, _key(args.key_file))
            counts = board.fetch(read_people(args.people), args.out, lookup, limit=args.limit)
        print(json.dumps(dict(counts), indent=2))
    elif args.action == "truth":
        with httpx.Client() as client:
            leads = board.instantly_leads(client, _key(args.key_file))
            print(json.dumps(dict(board.collect_truth(leads, args.out)), indent=2))
    else:
        leads = len(read_people(args.people))
        truth = board.read_truth(args.truth)
        tools = {}
        for item in args.answers:
            name, _, path = item.partition("=")
            tools[name] = board.read_answers(Path(path))
        report = {name: board.score(answers, truth, leads) for name, answers in tools.items()}
        report["agreement"] = board.agreement(tools)
        report["truth_addresses"] = len(truth)
        print(json.dumps(report, indent=2))
    return 0


def _benchmark(args) -> int:
    if args.finder:
        from oikko_email.finder.benchmark import run_finder_benchmark

        print(json.dumps(run_finder_benchmark(args.cases), ensure_ascii=False, indent=2))
        return 0

    from oikko_email.benchmark import load_cases, run_benchmark

    cases = load_cases(args.cases)
    if args.fixture:
        with running_fixture() as server:
            report = run_benchmark(cases, fixture_verifier(server))
    else:
        identity = identity_from_environment() if args.live else None
        if args.live and identity is None:
            print("Error: set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM.", file=sys.stderr)
            return 2
        report = run_benchmark(cases, Verifier(prober=SmtpProber(identity) if identity else None))
    print(json.dumps(report, indent=2))
    return 0


def _credits(args) -> int:
    from oikko_email.saas.credit_store import CreditStore

    store = _job_store()
    credits = CreditStore(store, _tenant_of(store, args.account))
    if args.action == "add":
        if not args.amount:
            raise ValueError("Give the number of credits to add")
        credits.grant(args.amount, args.note)
    print(json.dumps(credits.balance()))
    return 0


def _requests(args) -> int:
    from oikko_email.saas.access_requests import AccessRequests

    requests = AccessRequests(_job_store())
    if args.action == "done":
        if args.id is None:
            raise ValueError("Give the id of the request that was handled")
        if not requests.done(args.id):
            raise ValueError(f"No request {args.id}")
        print(f"Request {args.id} removed")
        return 0
    for item in requests.open():
        note = f"  {item['note']}" if item["note"] else ""
        print(f"{item['id']}\t{item['at'][:16]}\t{item['kind']}\t{item['email']}{note}")
    return 0


def _limits(args) -> int:
    from oikko_email.saas.limits_store import LimitStore

    store = _job_store()
    limits = LimitStore(store, _tenant_of(store, args.account))
    if args.action == "set":
        if min(args.daily_leads or 1, args.active_lists or 1) < 1:
            raise ValueError("Limits are at least 1")
        limits.set(daily_leads=args.daily_leads, active_lists=args.active_lists)
    elif args.action == "release":
        print(f"{limits.release()} lists released")
    print(json.dumps(limits.show()))
    return 0


def _tenant_of(store, account: str) -> str:
    tenant = account
    if "@" in tenant:
        with store.connect() as connection:
            row = connection.execute(
                "SELECT w.tenant FROM app_users u JOIN app_memberships m ON m.user_id = u.id"
                " JOIN app_workspaces w ON w.id = m.workspace_id WHERE u.email = %s",
                (tenant.strip().lower(),),
            ).fetchone()
        if row is None:
            raise ValueError("No account has this email")
        tenant = row["tenant"]
    return tenant


def _load_test(args) -> int:
    from oikko_email.loadtest.run import LoadTest, Plan, own_database, table

    args.folder.mkdir(parents=True)
    say = partial(print, flush=True)
    plan = Plan(args.clients, args.leads, args.big, arrive_s=args.arrive)
    with own_database(args.folder.resolve(), args.port) as (dsn, restart):
        found = LoadTest(plan, dsn, args.folder.resolve(), restart, say).run()
    (args.folder / "report.json").write_text(json.dumps(found, indent=1))
    print(table(found))
    return 0 if found["passed"] else 1


def _egress(args) -> int:
    from oikko_email.saas.pacing_store import EgressStore

    addresses = EgressStore(_job_store())
    if args.action == "resume":
        addresses.change(args.address, resume=True)
    elif args.action == "cap":
        if not args.cap or args.cap < 1:
            raise ValueError("Give the new daily cap")
        addresses.change(args.address, cap=args.cap)
    print(json.dumps(addresses.all(), indent=1, default=str))
    return 0


def _prove(args) -> int:
    from oikko_email.proof.runner import ProofServices, Run, company_of, read_people, summary
    from oikko_email.verification.identity import listed_on

    identity = None if args.dry_run else identity_from_environment()
    if identity is None and not args.dry_run:
        raise ValueError("Set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM, or use --dry-run")
    people = read_people(args.people)
    own = [line.strip() for line in args.own.read_text().splitlines()] if args.own else []
    own = [email for email in own if email]
    domains = {company_of(person) for person in people} - {None}
    domains |= {email.rsplit("@", 1)[1] for email in own}
    args.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = _job_store()
    if store is None:
        raise ValueError("Set OIKKO_JOBS_DSN to a database used only for this")
    store.migrate()
    services = ProofServices(
        store,
        domains,
        args.folder,
        identity=identity,
        per_domain=args.per_company,
        total=args.total,
        accept_listed=args.accept_listed,
        sessions=min(args.workers, 16),
    )
    folder = args.folder / "dry-run" if args.dry_run else args.folder
    folder.mkdir(mode=0o700, exist_ok=True)
    run = Run(
        services,
        people,
        folder,
        check_ip=lambda: None if args.dry_run or args.accept_listed else listed_on(identity),
        workers=args.workers,
    )
    started = time.monotonic()
    if args.part == "finder":
        entries = run.find(args.limit, args.retry)
    else:
        entries = run.verify(run.cases(own), args.limit, args.retry)
    guard = services.guard
    report = {
        "done_now": len(entries),
        "statuses": dict(summary(entries)),
        "recipient_checks": sum(guard.used.values()) if guard else 0,
        "stopped": guard.stopped if guard else None,
        "seconds": round(time.monotonic() - started, 1),
        "waited_for_turn_s": round(services.pacer.waited_s, 1),
    }
    print(json.dumps(report, indent=2))
    return 0


def _with_services(args) -> int:
    from oikko_email.pipeline.services import Services
    from oikko_email.verification.smtp_fixture import start_fixture

    if args.live and identity_from_environment() is None:
        print("Error: set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM.", file=sys.stderr)
        return 2
    fixture = start_fixture() if args.fixture else None
    services = Services(
        None,
        identity=identity_from_environment() if args.live else None,
        fixture=fixture,
        web=not args.no_web and not args.fixture,
    )
    try:
        if args.command == "find-email":
            return _find_email(args, services)
        return _run_list(args, services)
    finally:
        if fixture is not None:
            fixture.shutdown()
            fixture.server_close()


def _find_email(args, services) -> int:
    from oikko_email.finder.engine import PersonQuery

    query = PersonQuery(
        full_name=args.name,
        domain=args.domain or "",
        website=args.website or "",
        email=args.company_email or "",
    )
    print(json.dumps(services.finder("cli").find(query).to_dict(), ensure_ascii=False))
    return 0


def _run_list(args, services) -> int:
    from collections import Counter

    from oikko_email.ingest import Mapping, detect_mapping, read_table, records
    from oikko_email.pipeline.export import stream_csv
    from oikko_email.pipeline.runner import handle_chunk, list_knowledge

    table = read_table(args.input.read_bytes(), args.input.name)
    mapping = detect_mapping(table)
    if args.map:
        chosen = {name: (table.columns[i] if i is not None else None)
                  for name, i in mapping.fields.items()}  # fmt: skip
        for item in args.map:
            name, _, column = item.partition("=")
            chosen[name.strip()] = column.strip() or None
        mapping = Mapping.from_columns(table.columns, chosen)
    mode = args.mode
    if mode == "auto":
        mode = (
            "find_missing"
            if mapping.can_find and mapping.can_verify
            else ("find" if mapping.can_find else "verify")
        )
    if (mode == "verify" and not mapping.can_verify) or (mode != "verify" and not mapping.can_find):
        detected = mapping.to_dict(table.columns)["fields"]
        raise ValueError(f"Mode {mode} needs more columns; detected {json.dumps(detected)}")
    recs = list(records(table, mapping))
    verifier = services.verifier("cli")
    finder = services.finder("cli") if mode != "verify" else None
    pairs, shared = list_knowledge(recs) if finder else ([], set())
    results = []
    for start in range(0, len(recs), 25):
        chunk = recs[start : start + 25]
        here = {index - start for index in shared}
        results += handle_chunk(mode, chunk, verifier, finder, pairs, shared=here)
        logging.info("processed %d/%d rows", min(start + 25, len(recs)), len(recs))
    args.output.mkdir(parents=True, exist_ok=False)
    job_type = "verify" if mode == "verify" else "find"
    groups = {"full": None}
    for status in {status for status, _ in results}:
        groups[status] = {status}
    for name, statuses in groups.items():
        selected = [
            (number, result)
            for number, (status, result) in enumerate(results)
            if statuses is None or status in statuses
        ]
        with (args.output / f"{name}.csv").open("x", encoding="utf-8", newline="") as output:
            for part in stream_csv(table.columns, table.rows, iter(selected), job_type):
                output.write(part)
    with (args.output / "results.jsonl").open("x", encoding="utf-8") as output:
        for number, (status, result) in enumerate(results):
            output.write(json.dumps({"row": recs[number].source_row, "status": status,
                                     "result": result}, ensure_ascii=False) + "\n")  # fmt: skip
    summary = {
        "mode": mode,
        "probe_mode": services.mode,
        "rows": len(results),
        "counts": dict(Counter(status for status, _ in results)),
        "mapping": mapping.to_dict(table.columns),
        "output": str(args.output),
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def _job_store():
    from oikko_email.jobs.database import DatabaseSettings
    from oikko_email.jobs.store import JobStore

    database = DatabaseSettings.from_environment()
    if database is None:
        raise ValueError("Configure the job database (OIKKO_JOBS_*)")
    store = JobStore.from_settings(database)
    store.migrate()
    return store


def _suppression(args) -> int:
    from oikko_email.saas.suppression_store import SuppressionStore, normalize

    suppression = SuppressionStore(_job_store())
    emails = [line.strip() for line in sys.stdin if line.strip()] if args.email == ["-"] else (
        args.email
    )  # fmt: skip
    if args.action == "count":
        result = suppression.counts()
    elif not emails:
        raise ValueError("Give at least one address, or '-' to read them from standard input")
    elif args.action == "add":
        result = suppression.add(emails, args.reason, "operator")
    elif args.action == "remove":
        result = {"removed": sum(suppression.remove(email) for email in emails)}
    else:
        found = suppression.match(normalize(email) for email in emails)
        result = {email: normalize(email) in found for email in emails}
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _canaries() -> int:
    from oikko_email.pipeline.maintenance import run_canaries
    from oikko_email.pipeline.services import Services

    services = Services.from_environment(_job_store())
    if services.mode == "offline":
        raise ValueError("Set OIKKO_PROBE_HELO and OIKKO_PROBE_MAIL_FROM to run canaries")
    reports = run_canaries(services)
    print(json.dumps([asdict(report) for report in reports]))
    return 0 if all(report.status == "ok" for report in reports) else 1


def _mcp(args) -> int:
    import os

    from oikko_email.mcp_server.backends import HttpBackend, LocalBackend
    from oikko_email.mcp_server.server import build_server

    if args.api_url:
        key = os.environ.get("OIKKO_API_KEY", "")
        if not key:
            print("Error: set OIKKO_API_KEY to use --api-url.", file=sys.stderr)
            return 2
        backend = HttpBackend(args.api_url, key)
    else:
        from oikko_email.jobs.database import DatabaseSettings
        from oikko_email.jobs.store import JobStore
        from oikko_email.pipeline.services import Services
        from oikko_email.verification.smtp_fixture import start_fixture

        settings = DatabaseSettings.from_environment()
        store = JobStore.from_settings(settings) if settings else None
        if store is not None:
            store.migrate()
        services = Services(
            store,
            identity=identity_from_environment() if args.live or not args.fixture else None,
            fixture=start_fixture() if args.fixture else None,
            web=not args.fixture,
        )
        if store is not None:
            from oikko_email.pipeline.store import ListStore
            from oikko_email.pipeline.worker import start_list_worker

            start_list_worker(ListStore(store), services, "mcp")
        backend = LocalBackend(services)
    server = build_server(backend, http=args.transport == "http")
    if args.transport == "http":
        server.settings.port = args.port
        server.settings.streamable_http_path = "/mcp"
        server.run("streamable-http")
    else:
        # stdout carries the protocol; logs go to stderr.
        server.run("stdio")
    return 0
