# Render PostgreSQL setup

The app uses PostgreSQL when `DATABASE_URL` is set and keeps SQLite as the
local-development default. The `psycopg2-binary` driver is already listed in
`requirements.txt`.

## Configure Render

The repository's `render.yaml` defines a Render PostgreSQL database and links
its internal connection URL to the web service as `DATABASE_URL`. Sync the
Blueprint in Render to create or connect these resources, then deploy. The
database uses Render's smallest paid plan; review its current pricing before
syncing.

The app creates its tables on startup. This does not copy data from an
existing SQLite database.

## Migrate existing SQLite data

Run this once from this folder, before writing data to the new PostgreSQL
database. For a migration run from your computer, use the database's
**external** connection URL so your computer can reach it:

```powershell
$env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST/DBNAME"
python migrate_to_postgres.py
```

By default, the script reads `instance/attendance.db`. To migrate a different
SQLite file, pass `--sqlite-path`. The migration creates the app tables,
copies existing rows (including users and permissions), resets PostgreSQL
integer ID sequences, and checks row counts. It refuses to merge into app
tables that already contain data. Keep a backup of the SQLite file and unset
the environment variable after the migration.

Do not use the external URL for the deployed web service; use Render's
internal URL there. Never commit either URL or share it publicly.

## Recover administrator access

If the hosted sign-in page reports invalid credentials, run the reset utility
from the web service's Render Shell so it uses that service's `DATABASE_URL`:

```text
python attendance_web_app/reset_admin.py
```

Enter the existing administrator username and the new password when prompted.
The password is entered privately and is not included in the command. If the
account is disabled, the utility asks before reactivating it. Do not run this
against a local SQLite database when you intend to reset the hosted account.
