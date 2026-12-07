# A Uuid column read with sqlite3 has no dashes; the copies around it do

## Signal

A verification script asked the live database for the owner and then used that
value with the project service:

```python
owner = sqlite3.connect(db).execute("SELECT id FROM users LIMIT 1").fetchone()[0]
# -> 'f473e95a8fcd4f70b3e6e3aa9582f866'
```

Every call came back empty: `list_projects` said "No projects." and `resolve_task`
said "no task matches". The board had 18 projects at the time.

## Cause

- `users.id` is a SQLAlchemy `Uuid` column. On SQLite the driver stores it as 32
  hex characters **without dashes**, so a raw read returns that form.
- `project_tasks.user_id` and `projects.user_id` are `String(128)` copies, and
  the application writes them as `str(user.id)`, which **has** dashes.
- `get_user_id` in the API returns the dashed form. Raw SQL does not.

So the script tested an ownership check the application never performs.

## The check

When reproducing an application query by hand, convert the type the way the
application does:

```python
import uuid
raw = sqlite3.connect(db).execute("SELECT id FROM users LIMIT 1").fetchone()[0]
owner = str(uuid.UUID(raw))   # what get_user_id returns: with dashes
```

Better: read `user_id` from the table whose ownership you are testing
(`SELECT DISTINCT user_id FROM projects`) and use that exact string, rather than
deriving it from another table.

## Why it matters

An empty result looks like a data-loss bug, not a type mismatch. This one was
one `str(uuid.UUID(...))` away from being reported as "the import lost every
project".
