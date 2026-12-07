# `alembic upgrade head` fails on a `create_all` database: stamp first

## Signal

The live `data/winnie.db` reported:

```
$ python -m alembic current
1e9c3d5a7b42
```

while its schema already contained the tables of `b7c1e4d92a30` and
`a9d3c7e15b48` — the two revisions after it. Running `alembic upgrade head`
from there tries to `CREATE TABLE error_incidents` and fails, because the
table exists and was created by `Base.metadata.create_all()`, not by Alembic.

## Why it happens

`database.auto_create_tables: true` makes the runtime call `create_all()` on
startup. `create_all` adds missing tables and does nothing to
`alembic_version`, so the version row stops advancing the moment the app
boots on a fresh checkout. The schema keeps moving with the models; the
revision marker does not.

## The check that catches it

Never trust `alembic current` alone. Compare it with the schema, then rehearse:

```bash
# 1. rehearse on a COPY, with a config pointing at it
cp data/winnie.db /tmp/rehearsal.db
WINNIE_CONFIG=/tmp/rehearsal.yaml python -m alembic current
WINNIE_CONFIG=/tmp/rehearsal.yaml python -m alembic stamp <revision-matching-the-schema>
WINNIE_CONFIG=/tmp/rehearsal.yaml python -m alembic upgrade head
```

Only after the copy upgrades cleanly, run the same two commands against the
live file — with a `.backup` snapshot taken first, as the oss/backup rule
requires.

## Choosing the revision to stamp

The schema equals the metadata the app was running when the database was last
written. If `alembic heads` and `alembic current` differ, list the revisions
between them and match their `op.create_table` calls against the actual
tables; stamp the newest one whose tables all exist.

## Alternative worth considering

Set `auto_create_tables: false` in the deployed config and run migrations
explicitly. That removes the drift by construction, at the cost of a startup
that fails loudly on an unmigrated database. Not done yet; it is a separate
change.

The general rule and the reasoning are also in the global lessons index:
`~/.agents/lessons/20261208-alembic-stamp-before-upgrade.md`.
