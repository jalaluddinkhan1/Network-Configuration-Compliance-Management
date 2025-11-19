"""Initial migration

Revision ID: 001
Revises:
Create Date: 2024-01-01 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = '001'
down_revision = None
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        'device_configs',
        sa.Column('id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('device_id', sa.String(length=255), nullable=False, index=True, unique=True),
        sa.Column('config_hash', sa.String(length=64), nullable=False),
        sa.Column('config_text', sa.Text(), nullable=False),
        sa.Column('vendor', sa.String(length=50), nullable=False),
        sa.Column('last_seen', sa.DateTime(), nullable=False),
        sa.Column('applied_at', sa.DateTime(), nullable=False),
        sa.Column('drift_detected', sa.DateTime(), nullable=True),
        sa.Column('compliance_status', sa.String(length=20), default='pending')
    )
   
    op.create_table(
        'audit_logs',
        sa.Column('id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('span_id', sa.String(length=36), nullable=False, index=True),
        sa.Column('device_id', sa.String(length=255), nullable=False, index=True),
        sa.Column('action', sa.String(length=100), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('details', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), default=sa.func.now())
    )
   
    op.create_table(
        'eol_predictions',
        sa.Column('id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('device_id', sa.String(length=255), nullable=False, index=True),
        sa.Column('predicted_eol', sa.DateTime(), nullable=False),
        sa.Column('days_remaining', sa.Integer(), nullable=False),
        sa.Column('risk_level', sa.String(length=20), nullable=False),
        sa.Column('confidence_score', sa.Float(), nullable=False),
        sa.Column('created_at', sa.DateTime(), default=sa.func.now())
    )
    
    op.create_table(
        'software_images',
        sa.Column('id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('device_id', sa.String(length=255), nullable=False, index=True),
        sa.Column('image_name', sa.String(length=255), nullable=False),
        sa.Column('version', sa.String(length=100), nullable=False),
        sa.Column('file_path', sa.String(length=500)),
        sa.Column('file_hash', sa.String(length=64), nullable=False),
        sa.Column('vendor', sa.String(length=50), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(), default=sa.func.now()),
        sa.Column('uploaded_by', sa.String(length=100)),
        sa.Column('verified', sa.Boolean(), default=False),
        sa.Column('size_bytes', sa.Integer()),
        sa.ForeignKeyConstraint(['device_id'], ['device_configs.device_id'])
    )
    
    op.create_table(
        'image_deployments',
        sa.Column('id', sa.Integer(), nullable=False, primary_key=True),
        sa.Column('deployment_id', sa.String(length=36), nullable=False, unique=True, index=True),
        sa.Column('device_id', sa.String(length=255), nullable=False, index=True),
        sa.Column('image_id', sa.Integer(), nullable=False),
        sa.Column('previous_version', sa.String(length=100)),
        sa.Column('target_version', sa.String(length=100), nullable=False),
        sa.Column('status', sa.String(length=20), default='pending'),
        sa.Column('started_at', sa.DateTime(), default=sa.func.now()),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('rollback_available', sa.Boolean(), default=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('deployed_by', sa.String(length=100)),
        sa.ForeignKeyConstraint(['image_id'], ['software_images.id'])
    )
    
    # Index for 7-year audit retention queries
    op.create_index('idx_audit_logs_created_at', 'audit_logs', ['created_at'])

def downgrade() -> None:
    op.drop_table('image_deployments')
    op.drop_table('software_images')
    op.drop_table('eol_predictions')
    op.drop_table('audit_logs')
    op.drop_table('device_configs')


