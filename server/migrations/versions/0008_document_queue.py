"""Allow documents to report their durable queued state."""
from alembic import op

revision = "0008_document_queue"
down_revision = "0007_evaluations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_index_status_check")
    op.execute("ALTER TABLE documents DROP CONSTRAINT IF EXISTS ck_documents_index_status")
    op.create_check_constraint("documents_index_status_check", "documents", "index_status IN ('unbuilt', 'pending_rebuild', 'queued', 'building', 'failed', 'updated')")


def downgrade() -> None:
    op.execute("UPDATE documents SET index_status = 'pending_rebuild' WHERE index_status = 'queued'")
    op.drop_constraint("documents_index_status_check", "documents", type_="check")
    op.create_check_constraint("documents_index_status_check", "documents", "index_status IN ('unbuilt', 'pending_rebuild', 'building', 'failed', 'updated')")
