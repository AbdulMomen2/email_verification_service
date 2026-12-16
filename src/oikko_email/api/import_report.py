"""Create a dashboard snapshot from an Oikko full.jsonl report."""

import argparse
from pathlib import Path

from oikko_email.api.reports import import_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    import_report(args.report, args.database)


if __name__ == "__main__":
    main()
