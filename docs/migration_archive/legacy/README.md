# Archived Alembic history

These four revisions are retained for reference outside `alembic/versions/` so
they cannot create a second head in the active migration graph:

`45c3b72ed626` → `7bc699959907` → `d123d22b32f2` → `f42a1bc23456`

The current active chain remains the 12-revision chain ending at
`d71a6c4f208e`. The archived chain is not automatically upgrade-compatible with
the current chain. A database stamped at an archived revision may be rejected
by the current Alembic environment because the revision is not in its active
version location. Do not stamp such a database to the current head or run a
current upgrade until its schema and revision have been inspected and a
separately reviewed bridge has been tested. This archive is historical source,
not a compatibility migration runner.

No known local database needs the archived chain: the permanent database and
QA database have recorded revision `d71a6c4f208e`; the owner verified all 12
migrations completed for the isolated Docker smoke database. External or
unreported installations have not been inventoried and may still use an
archived revision.
