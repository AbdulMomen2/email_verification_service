"""Approve a browser recovery request as the local database operator."""

import argparse
from uuid import UUID

import psycopg

from oikko_email.jobs.database import DatabaseSettings
from oikko_email.jobs.store import JobStore
from oikko_email.jobs.workspace_access import WorkspaceAccess


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request_id", type=UUID, help="Request ID displayed in the browser")
    args = parser.parse_args()
    try:
        settings = DatabaseSettings.from_environment()
        if settings is None:
            parser.error("Configure the private workspace database")
        store = JobStore.from_settings(settings)
    except ValueError:
        parser.error("Invalid workspace database configuration")
    try:
        approved = WorkspaceAccess(store).approve_recovery(args.request_id)
    except psycopg.Error:
        parser.exit(
            1, "Could not approve recovery in the workspace database. Check the connection.\n"
        )
    if not approved:
        parser.exit(1, "Recovery request was expired, already approved, or did not exist.\n")
    print("Recovery approved. Return to New verification in the browser that requested it.")


if __name__ == "__main__":
    main()
