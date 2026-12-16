import os

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from oikko_email.jobs.database import DatabasePoolSettings, DatabaseSettings, JobDatabase


def test_hosted_configuration_encodes_password_and_requires_trusted_certificate(tmp_path):
    cert = tmp_path / "root ca.crt"
    password_file = tmp_path / "pg-password"
    password = "$synthetic@@: /'\\fixture"
    password_file.write_text(f"{password}\n")
    env = {
        "OIKKO_JOBS_HOST": "db.example.org",
        "OIKKO_JOBS_USER": "dev_user",
        "OIKKO_JOBS_DATABASE": "oikkoai",
        "OIKKO_JOBS_PASSWORD_FILE": str(password_file),
        "OIKKO_JOBS_SSLROOTCERT": str(cert),
        "OIKKO_JOBS_POOL_SIZE": "3",
        "OIKKO_JOBS_POOL_OVERFLOW": "0",
    }
    with pytest.raises(ValueError, match="sslrootcert"):
        DatabaseSettings.from_environment(env)

    cert.touch()
    settings = DatabaseSettings.from_environment(env)
    connection = conninfo_to_dict(settings.dsn.get_secret_value())
    assert connection == {
        "host": "db.example.org",
        "user": "dev_user",
        "dbname": "oikkoai",
        "port": "5432",
        "password": password,
        "sslmode": "verify-full",
        "sslrootcert": str(cert),
        "ssl_min_protocol_version": "TLSv1.2",
        "gssencmode": "disable",
    }
    assert settings.pool.size == 3
    assert settings.pool.overflow == 0
    assert "synthetic" not in repr(settings)
    assert "synthetic" not in settings.model_dump_json()


def test_database_configuration_preserves_local_dsn_and_rejects_ambiguous_settings():
    dsn = "host=/tmp/postgres dbname=postgres"
    assert DatabaseSettings.from_environment({}) is None
    assert DatabaseSettings.from_environment({"OIKKO_JOBS_DSN": dsn}).dsn.get_secret_value() == dsn
    with pytest.raises(ValueError, match="or the hosted"):
        DatabaseSettings.from_environment({"OIKKO_JOBS_DSN": dsn, "OIKKO_JOBS_HOST": "localhost"})
    with pytest.raises(ValueError, match="overflow"):
        DatabaseSettings.from_environment({"OIKKO_JOBS_DSN": dsn, "OIKKO_JOBS_POOL_OVERFLOW": "-1"})


def test_hosted_configuration_accepts_certificate_authentication_without_password(tmp_path):
    ca = tmp_path / "root.crt"
    client = tmp_path / "client.crt"
    key = tmp_path / "client.key"
    for path in (ca, client, key):
        path.touch(mode=0o600)
    env = {
        "OIKKO_JOBS_HOST": "db.example.org",
        "OIKKO_JOBS_USER": "fixture",
        "OIKKO_JOBS_DATABASE": "oikkoai",
        "OIKKO_JOBS_SSLROOTCERT": str(ca),
    }
    with pytest.raises(ValueError, match="password file or client certificate"):
        DatabaseSettings.from_environment(env)
    env["OIKKO_JOBS_SSLCERT"] = str(client)
    with pytest.raises(ValueError, match="SSLCERT and OIKKO_JOBS_SSLKEY"):
        DatabaseSettings.from_environment(env)

    env["OIKKO_JOBS_SSLKEY"] = str(key)
    settings = DatabaseSettings.from_environment(env)
    options = conninfo_to_dict(settings.dsn.get_secret_value())
    assert options["sslcert"] == str(client)
    assert options["sslkey"] == str(key)
    assert options["sslmode"] == "verify-full"
    assert "password" not in options


def test_database_pool_bounds_checkouts_and_rolls_back_failed_transactions():
    dsn = os.getenv("OIKKO_TEST_JOBS_DSN")
    if not dsn:
        pytest.skip("Set OIKKO_TEST_JOBS_DSN to a disposable PostgreSQL database")
    database = JobDatabase(dsn, {}, DatabasePoolSettings(size=1, overflow=0, timeout=0.01))
    try:
        with database.connect() as connection:
            pid = connection.info.backend_pid
            connection.execute("CREATE TEMP TABLE pool_fixture (value integer)")
            with (
                pytest.raises(psycopg.OperationalError, match="pool is busy"),
                database.connect(),
            ):
                pytest.fail("Checked out a second connection from a one-connection pool")

        with pytest.raises(psycopg.errors.DivisionByZero), database.connect() as connection:
            assert connection.info.backend_pid == pid
            connection.execute("INSERT INTO pool_fixture VALUES (1)")
            connection.execute("SELECT 1 / 0")

        with database.connect() as connection:
            assert connection.info.backend_pid == pid
            assert connection.execute("SELECT count(*) FROM pool_fixture").fetchone()["count"] == 0
    finally:
        database.close()
