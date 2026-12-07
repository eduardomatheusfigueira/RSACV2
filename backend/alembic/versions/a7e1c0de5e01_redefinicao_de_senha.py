"""redefinição de senha pela tela de login

Cria `password_reset_tokens`, os pedidos de "Esqueci minha senha": o hash do
token enviado por e-mail, quando vence e quando foi usado.

Revision ID: a7e1c0de5e01
Revises: cb01a1e80f24
Create Date: 2026-12-07 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7e1c0de5e01'
down_revision: Union[str, Sequence[str], None] = 'cb01a1e80f24'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Mesmo cuidado das migrações de convite e feedback: um banco local que já
    # criou a tabela por `create_all` não pode ficar preso atrás desta linha.
    inspetor = sa.inspect(op.get_bind())
    if 'password_reset_tokens' in inspetor.get_table_names():
        return

    op.create_table(
        'password_reset_tokens',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('client_host', sa.String(length=64), nullable=False, server_default=''),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index(
        'ix_password_reset_tokens_user_created',
        'password_reset_tokens',
        ['user_id', 'created_at'],
        unique=False,
    )


def downgrade() -> None:
    inspetor = sa.inspect(op.get_bind())
    if 'password_reset_tokens' not in inspetor.get_table_names():
        return

    op.drop_index('ix_password_reset_tokens_user_created', table_name='password_reset_tokens')
    op.drop_table('password_reset_tokens')
