"""consolidacion_final_pre_deploy

Revision ID: cf5d6e0d3ec2
Revises: 24f81f53b1d3
Create Date: 2026-11-30 21:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'cf5d6e0d3ec2'
down_revision = '24f81f53b1d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('permisos', schema=None) as batch_op:
        batch_op.create_index(
            'idx_permisos_colegio_fechas',
            ['colegio_id', 'fecha_inicio', 'fecha_fin'],
            unique=False,
        )
        batch_op.create_index('idx_permisos_docente', ['docente_id'], unique=False)
        batch_op.create_index('idx_permisos_estado_impreso', ['estado', 'impreso'], unique=False)
        batch_op.create_index('idx_permisos_impreso_por', ['impreso_por'], unique=False)
        batch_op.alter_column(
            'activo',
            new_column_name='activo_deprecated',
            existing_type=sa.Boolean(),
            existing_nullable=True,
            existing_server_default=sa.text('true')
        )

    with op.batch_alter_table('alertas', schema=None) as batch_op:
        batch_op.alter_column(
            'activa',
            existing_type=sa.BOOLEAN(),
            nullable=False,
            existing_server_default=sa.text('false')
        )
        batch_op.create_index('idx_alertas_activa_atendida', ['activa', 'atendida'], unique=False)
        batch_op.create_index('idx_alertas_atendida_por', ['atendida_por'], unique=False)
        batch_op.create_index('idx_alertas_estudiante', ['estudiante_id'], unique=False)
        batch_op.create_index('idx_alertas_tipo_atendida', ['tipo', 'atendida'], unique=False)

    with op.batch_alter_table('estudiantes', schema=None) as batch_op:
        batch_op.create_index('idx_estudiantes_acudiente', ['acudiente_principal_id'], unique=False)
        batch_op.create_index('idx_estudiantes_colegio', ['colegio_id'], unique=False)
        batch_op.create_index('idx_estudiantes_docente', ['docente_id'], unique=False)
        batch_op.create_index('idx_estudiantes_grupo', ['grupo_id'], unique=False)
        batch_op.create_index('idx_estudiantes_jornada', ['jornada_id'], unique=False)
        batch_op.create_index('idx_estudiantes_sede', ['sede_id'], unique=False)
        batch_op.alter_column(
            'tipo_documento',
            existing_type=sa.VARCHAR(length=20),
            server_default=sa.text("'TI'"),
            existing_nullable=True
        )
        batch_op.alter_column(
            'apellido',
            existing_type=sa.VARCHAR(length=150),
            server_default=sa.text("''"),
            existing_nullable=False
        )

    op.alter_column(
        'examenes',
        'fecha',
        new_column_name='fecha_deprecated',
        existing_type=sa.Date(),
        existing_nullable=True
    )
    with op.batch_alter_table('examenes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('idx_examenes_tipo_examen_id'))
        batch_op.create_index('idx_examenes_docente', ['docente_id'], unique=False)
        batch_op.create_index('idx_examenes_tipo', ['tipo_examen_id'], unique=False)

    with op.batch_alter_table('preguntas', schema=None) as batch_op:
        batch_op.create_index('idx_preguntas_examen', ['examen_id'], unique=False)

    with op.batch_alter_table('programacion_examenes', schema=None) as batch_op:
        batch_op.create_index('idx_prog_examenes_examen', ['examen_id'], unique=False)

    with op.batch_alter_table('resultados_examen', schema=None) as batch_op:
        batch_op.create_index('idx_resultados_examen', ['examen_id'], unique=False)

    op.execute(
        "UPDATE docentes SET activo = false, documento = 'ELIMINADO_38', "
        "email = 'eliminado@temp.com' WHERE id = 38"
    )
    op.execute(
        "UPDATE docentes SET activo = false, documento = 'ELIMINADO_39', "
        "email = 'eliminado@temp.com' WHERE id = 39"
    )
    op.execute(
        "UPDATE docentes SET documento = 'DOC-' || id::text "
        "WHERE id IN (63, 68, 69, 70, 71, 78, 79, 80, 81)"
    )

    op.create_unique_constraint('uq_docentes_documento', 'docentes', ['documento'])
    op.alter_column('docentes', 'documento', existing_type=sa.String(20), nullable=False)
    op.alter_column('docentes', 'email', existing_type=sa.String(120), nullable=False)
    op.alter_column(
        'docentes',
        'activo',
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text('true')
    )
    op.create_index('idx_docentes_colegio', 'docentes', ['colegio_id'], unique=False)
    op.create_index('idx_docentes_sede', 'docentes', ['sede_id'], unique=False)
    op.create_index('idx_docentes_documento', 'docentes', ['documento'], unique=False)
    op.create_index('idx_docentes_email', 'docentes', ['email'], unique=False)


def downgrade():
    op.drop_index('idx_docentes_email', table_name='docentes')
    op.drop_index('idx_docentes_documento', table_name='docentes')
    op.drop_index('idx_docentes_sede', table_name='docentes')
    op.drop_index('idx_docentes_colegio', table_name='docentes')

    op.alter_column(
        'docentes',
        'activo',
        existing_type=sa.Boolean(),
        nullable=True,
        server_default=None
    )
    op.alter_column('docentes', 'email', existing_type=sa.String(120), nullable=True)
    op.alter_column('docentes', 'documento', existing_type=sa.String(20), nullable=True)
    op.drop_constraint('uq_docentes_documento', 'docentes', type_='unique')

    op.execute(
        'UPDATE docentes SET documento = NULL WHERE id IN '
        '(63, 68, 69, 70, 71, 78, 79, 80, 81)'
    )
    op.execute(
        "UPDATE docentes SET activo = true, documento = NULL, email = NULL "
        "WHERE id IN (38, 39)"
    )

    with op.batch_alter_table('resultados_examen', schema=None) as batch_op:
        batch_op.drop_index('idx_resultados_examen')

    with op.batch_alter_table('programacion_examenes', schema=None) as batch_op:
        batch_op.drop_index('idx_prog_examenes_examen')

    with op.batch_alter_table('preguntas', schema=None) as batch_op:
        batch_op.drop_index('idx_preguntas_examen')

    with op.batch_alter_table('examenes', schema=None) as batch_op:
        batch_op.drop_index('idx_examenes_tipo')
        batch_op.drop_index('idx_examenes_docente')
        batch_op.create_index(batch_op.f('idx_examenes_tipo_examen_id'), ['tipo_examen_id'], unique=False)
    op.alter_column(
        'examenes',
        'fecha_deprecated',
        new_column_name='fecha',
        existing_type=sa.Date(),
        existing_nullable=True
    )

    with op.batch_alter_table('estudiantes', schema=None) as batch_op:
        batch_op.alter_column(
            'apellido',
            existing_type=sa.VARCHAR(length=150),
            server_default=None,
            existing_nullable=False
        )
        batch_op.alter_column(
            'tipo_documento',
            existing_type=sa.VARCHAR(length=20),
            server_default=sa.text("'CC'::character varying"),
            existing_nullable=True
        )
        batch_op.drop_index('idx_estudiantes_sede')
        batch_op.drop_index('idx_estudiantes_jornada')
        batch_op.drop_index('idx_estudiantes_grupo')
        batch_op.drop_index('idx_estudiantes_docente')
        batch_op.drop_index('idx_estudiantes_colegio')
        batch_op.drop_index('idx_estudiantes_acudiente')

    with op.batch_alter_table('alertas', schema=None) as batch_op:
        batch_op.drop_index('idx_alertas_tipo_atendida')
        batch_op.drop_index('idx_alertas_estudiante')
        batch_op.drop_index('idx_alertas_atendida_por')
        batch_op.drop_index('idx_alertas_activa_atendida')
        batch_op.alter_column(
            'activa',
            existing_type=sa.BOOLEAN(),
            nullable=True,
            existing_server_default=sa.text('false')
        )

    with op.batch_alter_table('permisos', schema=None) as batch_op:
        batch_op.alter_column(
            'activo_deprecated',
            new_column_name='activo',
            existing_type=sa.Boolean(),
            existing_nullable=True,
            existing_server_default=sa.text('true')
        )
        batch_op.drop_index('idx_permisos_impreso_por')
        batch_op.drop_index('idx_permisos_estado_impreso')
        batch_op.drop_index('idx_permisos_docente')
        batch_op.drop_index('idx_permisos_colegio_fechas')
