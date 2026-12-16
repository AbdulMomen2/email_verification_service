# Connect a hosted PostgreSQL database

The API, verification worker, and recovery command load the same Pydantic
settings. Each process uses a bounded SQLAlchemy connection pool with a
connection health check at checkout. PostgreSQL queries use psycopg, including
CSV `COPY` and streaming exports.

## Database access

Ask your database administrator for the server hostname from the PostgreSQL
certificate, the trusted CA certificate in PEM format, and a rotated password
for the application role. An IP address works when the certificate covers that
address. The server must accept connections from the deployment host, and the
API and worker must be able to read the CA and the password file.

Keep the password file outside version control and accessible only to the
service account. For a local launch, this Bash snippet records the password
without putting it in the shell history.

```bash
mkdir -p -m 700 ~/.config/oikko
(
  umask 077
  read -rsp "PostgreSQL application password: " oikko_pg_password
  printf '%s\n' "$oikko_pg_password" > ~/.config/oikko/postgresql-password
)
chmod 600 ~/.config/oikko/postgresql-password
```

Set these variables in the API and worker environments. Replace the example
hostname and certificate path with the values supplied by your administrator.

```bash
unset OIKKO_JOBS_DSN
export OIKKO_JOBS_HOST=db.example.org
export OIKKO_JOBS_PORT=5432
export OIKKO_JOBS_DATABASE=oikkoai
export OIKKO_JOBS_USER=dev_user
export OIKKO_JOBS_PASSWORD_FILE="$HOME/.config/oikko/postgresql-password"
export OIKKO_JOBS_SSLROOTCERT="$HOME/.config/oikko/postgresql-ca.pem"
```

Alternatively, keep these settings in a private `.env` file (mode 600, gitignored;
see `.env.example`) and launch each process with `uv run --locked --env-file .env ...`.
Store only the password file's path in `.env`, never the password.

This configuration requires certificate and hostname verification and TLS 1.2
or later. The password file accepts PostgreSQL passwords containing reserved
URI characters. Local deployments can continue to set `OIKKO_JOBS_DSN` alone.

For PostgreSQL client certificate authentication, use the database role
assigned to the certificate and set `OIKKO_JOBS_SSLCERT` to the client
certificate and `OIKKO_JOBS_SSLKEY` to its private key. Keep the private key
outside version control with permissions `0600`, readable by the service
account. Keep `OIKKO_JOBS_SSLROOTCERT` set to the CA used to verify the server.
Leave `OIKKO_JOBS_PASSWORD_FILE` unset when the role authenticates with its
certificate alone.

## Migration and launch

1. Confirm the destination database and schema with the administrator. Take a
   backup before migrating an existing database. Run migrations with a role
   that can create and alter Oikko tables and indexes in the target schema.
   Provision the runtime role with schema usage and access to Oikko tables
   and any sequences it uses.
2. With the destination environment loaded, run
   `uv run --locked python -m oikko_email.jobs.worker --migrate`.
3. Point the API and worker at the same destination and restart both services.
   Check that `GET /readyz` returns HTTP 204, then create or sign into an Oikko
   workspace and run a small synthetic CSV through the worker.

On an empty database, use **Create workspace** to register the first application
account. Database switching does not copy users, sessions, lists, jobs, or
campaigns. Plan a backup and restore if you want to move existing Oikko data.

## Pool capacity

The defaults per process are five pooled connections, five overflow connections,
and two seconds to wait for a free checkout. Set `OIKKO_JOBS_POOL_SIZE`,
`OIKKO_JOBS_POOL_OVERFLOW`, and `OIKKO_JOBS_POOL_TIMEOUT` to tune them. Count
all API and worker processes when allocating PostgreSQL connections and reserve
capacity for maintenance. Restart both services after rotating the password.
