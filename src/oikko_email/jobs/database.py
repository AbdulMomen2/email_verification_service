"""Shared PostgreSQL configuration and connection lifecycle for the workspace."""

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import Annotated, Self, cast

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import DictRow, dict_row, tuple_row
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FilePath,
    SecretStr,
    StringConstraints,
    model_validator,
)
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError, TimeoutError

NonEmpty = Annotated[str, StringConstraints(min_length=1)]
TcpHost = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.:-]*$")]


class DatabasePoolSettings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    size: Annotated[int, Field(ge=1, le=64)] = 5
    overflow: Annotated[int, Field(ge=0, le=64)] = 5
    timeout: Annotated[float, Field(gt=0, le=30)] = 2


class HostedDatabaseSettings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    host: TcpHost
    port: Annotated[int, Field(ge=1, le=65535)] = 5432
    database: NonEmpty
    user: NonEmpty
    password_file: FilePath | None = None
    sslrootcert: FilePath
    sslcert: FilePath | None = None
    sslkey: FilePath | None = None

    @model_validator(mode="after")
    def validate_authentication(self) -> Self:
        if (self.sslcert is None) != (self.sslkey is None):
            raise ValueError("Set both OIKKO_JOBS_SSLCERT and OIKKO_JOBS_SSLKEY")
        if self.password_file is None and self.sslcert is None:
            raise ValueError("Configure a PostgreSQL password file or client certificate")
        return self

    def connection_string(self) -> SecretStr:
        return SecretStr(
            make_conninfo(
                host=self.host,
                port=self.port,
                dbname=self.database,
                user=self.user,
                password=self._read_password(),
                sslmode="verify-full",
                sslrootcert=str(self.sslrootcert),
                sslcert=str(self.sslcert) if self.sslcert else None,
                sslkey=str(self.sslkey) if self.sslkey else None,
                ssl_min_protocol_version="TLSv1.2",
                gssencmode="disable",
            )
        )

    def _read_password(self) -> str | None:
        if self.password_file is None:
            return None
        try:
            password = self.password_file.read_text(encoding="utf-8").rstrip("\r\n")
        except (OSError, UnicodeError):
            raise ValueError("Cannot read OIKKO_JOBS_PASSWORD_FILE as UTF-8") from None
        if not password or "\x00" in password:
            raise ValueError("OIKKO_JOBS_PASSWORD_FILE must contain a database password")
        return password


class DatabaseSettings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    dsn: SecretStr
    pool: DatabasePoolSettings

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> "DatabaseSettings | None":
        env = os.environ if env is None else env
        hosted_fields = {
            "host": "OIKKO_JOBS_HOST",
            "port": "OIKKO_JOBS_PORT",
            "database": "OIKKO_JOBS_DATABASE",
            "user": "OIKKO_JOBS_USER",
            "password_file": "OIKKO_JOBS_PASSWORD_FILE",
            "sslrootcert": "OIKKO_JOBS_SSLROOTCERT",
            "sslcert": "OIKKO_JOBS_SSLCERT",
            "sslkey": "OIKKO_JOBS_SSLKEY",
        }
        hosted = {field: env[key] for field, key in hosted_fields.items() if key in env}
        dsn = env.get("OIKKO_JOBS_DSN")
        if dsn and hosted:
            raise ValueError("Set OIKKO_JOBS_DSN or the hosted database settings")
        if not dsn and not hosted:
            return None

        pool_fields = {
            "size": "OIKKO_JOBS_POOL_SIZE",
            "overflow": "OIKKO_JOBS_POOL_OVERFLOW",
            "timeout": "OIKKO_JOBS_POOL_TIMEOUT",
        }
        pool = DatabasePoolSettings.model_validate(
            {field: env[key] for field, key in pool_fields.items() if key in env}
        )
        secret = (
            SecretStr(dsn)
            if dsn
            else HostedDatabaseSettings.model_validate(hosted).connection_string()
        )
        return cls(dsn=secret, pool=pool)


class JobDatabase:
    def __init__(self, dsn: str, transport: dict[str, str], settings: DatabasePoolSettings) -> None:
        self._engine = create_engine(
            "postgresql+psycopg://",
            creator=partial(
                psycopg.connect,
                dsn,
                connect_timeout=5,
                options="-c statement_timeout=30000 -c lock_timeout=5000",
                **transport,
            ),
            pool_size=settings.size,
            max_overflow=settings.overflow,
            pool_timeout=settings.timeout,
            pool_pre_ping=True,
            hide_parameters=True,
        )

    @contextmanager
    def connect(self) -> Iterator[psycopg.Connection[DictRow]]:
        try:
            lease = self._engine.raw_connection()
        except TimeoutError:
            raise psycopg.OperationalError("Job database connection pool is busy") from None
        except (DBAPIError, psycopg.Error):
            raise psycopg.OperationalError("Job database connection unavailable") from None

        connection = cast("psycopg.Connection[DictRow]", lease.driver_connection)
        # The SQLAlchemy dialect expects tuples for connection initialization and pre-ping.
        connection.row_factory = dict_row
        try:
            yield connection
            connection.commit()
        finally:
            connection.row_factory = tuple_row
            if connection.closed:
                lease.invalidate()
            # The pool rolls back any uncommitted work before the next checkout.
            lease.close()

    def close(self) -> None:
        self._engine.dispose()
