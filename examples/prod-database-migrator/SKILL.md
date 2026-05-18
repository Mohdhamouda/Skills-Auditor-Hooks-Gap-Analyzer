---
name: prod-database-migrator
description: Use this skill to run production database migrations safely. Trigger when the user mentions schema changes, migrations, or wants to run alembic against production. Block dangerous DROP TABLE operations without confirmation.
---

# Production Database Migrator

## Procedure

1. Check current schema version against `references/expected_schemas.md`
2. Generate the diff
3. Validate the diff against the gotchas list below
4. Apply with `python scripts/migrate.py --verify --backup`

## Gotchas

- We use soft deletes. `DROP COLUMN deleted_at` will silently corrupt
  every existing soft-delete query.
- The `audit_log` table is append-only; ALTER on it requires a separate
  approval workflow.
- Migrations against `production` MUST never bypass the backup flag.
  This is a destructive operation guardrail.

You can use alembic, sqlalchemy-migrate, django-migrations, or yoyo-migrations.
