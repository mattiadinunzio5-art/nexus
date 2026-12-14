"""Restrict public database roles to the server-only API architecture.

Revision ID: 0022
Revises: 0021
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    # Browser clients never access the public schema directly; NEXUS uses its server DB connection.
    # Vanilla PostgreSQL may not define Supabase's anon/authenticated roles, so guard those revokes.
    op.execute("""
    DO $$
    DECLARE public_roles text;
    BEGIN
      SELECT string_agg(quote_ident(rolname), ', ' ORDER BY rolname)
        INTO public_roles FROM pg_roles WHERE rolname IN ('anon', 'authenticated');
      IF public_roles IS NOT NULL THEN
        EXECUTE format('REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM %s', public_roles);
        EXECUTE format('REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM %s', public_roles);
        EXECUTE format('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM %s', public_roles);
        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL PRIVILEGES ON TABLES FROM %s', public_roles);
        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL PRIVILEGES ON SEQUENCES FROM %s', public_roles);
        EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM %s', public_roles);
      END IF;
      REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
      ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
    END $$;
    """)


def downgrade() -> None:
    # Deliberately do not grant broad privileges back. Restoring managed Supabase defaults is an
    # operator decision and must be done with the exact grants recorded before upgrade.
    pass
