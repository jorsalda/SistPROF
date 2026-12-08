from app.extensions import db
from datetime import datetime


class CitacionAcudiente(db.Model):
    __tablename__ = "citaciones_acudiente"

    id = db.Column(db.Integer, primary_key=True)

    motivo = db.Column(db.Text, nullable=False)

    fecha_citacion = db.Column(db.DateTime, nullable=False)

    estado = db.Column(
        db.String(20),
        nullable=False,
        default="PENDIENTE",
        server_default=db.text("'PENDIENTE'")
    )

    # ✅ NUEVA COLUMNA AGREGADA (Conciliación con BD)
    fecha_notificacion = db.Column(db.DateTime)

    # ✅ COLUMNAS FALTANTES AGREGADAS (Conciliación con BD)
    asistio = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    observaciones = db.Column(db.Text)
    fecha = db.Column(db.Date, server_default=db.func.current_date())
    notificado_inasistencia = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text("false")
    )
    registrado_por = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id", ondelete="SET NULL")
    )
    fecha_asistencia = db.Column(db.DateTime)

    fecha_creacion = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    # Origen de la citación (TIPO_1->TIPO_2, TIPO_2, TIPO_3, etc.)
    tipo_origen = db.Column(
        db.String(50),
        nullable=True
    )

    estudiante_id = db.Column(
        db.Integer,
        db.ForeignKey("estudiantes.id", ondelete="CASCADE"),
        nullable=False
    )

    acudiente_id = db.Column(
        db.Integer,
        db.ForeignKey("acudientes.id", ondelete="CASCADE"),
        nullable=False
    )

    novedad_id = db.Column(
        db.Integer,
        db.ForeignKey("novedades.id", ondelete="SET NULL")
    )

    estudiante = db.relationship(
        "Estudiante",
        backref="citaciones"
    )

    acudiente = db.relationship(
        "Acudiente",
        backref="citaciones"
    )

    novedad = db.relationship(
        "Novedad",
        backref="citacion"
    )

    registrado_por_usuario = db.relationship(
        "Usuario",
        foreign_keys=[registrado_por]
    )

    __table_args__ = (
        db.Index('idx_citaciones_estudiante', 'estudiante_id'),
        db.Index('idx_citaciones_acudiente', 'acudiente_id'),
        db.Index('idx_citaciones_novedad', 'novedad_id'),
        db.Index('idx_citaciones_estado', 'estado'),
        db.Index('idx_citaciones_tipo_origen', 'tipo_origen'),
        db.Index('idx_citaciones_registrado_por', 'registrado_por'),
    )

    def __repr__(self):
        return f"<CitacionAcudiente {self.id}>"