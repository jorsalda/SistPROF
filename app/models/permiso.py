from app.extensions import db
from datetime import datetime


class Permiso(db.Model):
    __tablename__ = 'permisos'

    id = db.Column(db.Integer, primary_key=True)
    docente_id = db.Column(db.Integer, db.ForeignKey('docentes.id'), nullable=False)
    colegio_id = db.Column(db.Integer, db.ForeignKey('colegios.id'), nullable=False)

    fecha_inicio = db.Column(db.Date, nullable=False)
    fecha_fin = db.Column(db.Date, nullable=False)
    tipo = db.Column(db.String(100), nullable=False)
    observacion = db.Column(db.Text, nullable=True)
    estado = db.Column(db.String(20), nullable=False, default='pendiente')

    # ✅ NUEVAS COLUMNAS PARA LA PLANILLA
    total_dias = db.Column(db.Integer, nullable=True)
    total_horas = db.Column(db.Numeric(5, 2), nullable=True)
    hora_inicio = db.Column(db.Time, nullable=True)
    hora_fin = db.Column(db.Time, nullable=True)
    fecha_solicitud = db.Column(db.Date, nullable=True)

    impreso = db.Column(db.Boolean, nullable=False, default=False)
    fecha_impresion = db.Column(db.DateTime, nullable=True)
    impreso_por = db.Column(
        db.Integer,
        db.ForeignKey('usuarios.id', ondelete='SET NULL'),
        nullable=True
    )
    impreso_por_rel = db.relationship(
        'Usuario',
        foreign_keys=[impreso_por],
        lazy=True
    )

    __table_args__ = (
        db.CheckConstraint('fecha_fin >= fecha_inicio', name='chk_permiso_fechas'),
        db.Index('idx_permisos_impreso_por', 'impreso_por'),
        db.Index('idx_permisos_estado_impreso', 'estado', 'impreso'),
        db.Index('idx_permisos_colegio_fechas', 'colegio_id', 'fecha_inicio', 'fecha_fin'),
        db.Index('idx_permisos_docente', 'docente_id'),
    )

    # ... (tus relaciones con docente, colegio, etc.)