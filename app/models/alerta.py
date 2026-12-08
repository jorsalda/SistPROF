from datetime import datetime
from app.extensions import db


class Alerta(db.Model):
    __tablename__ = "alertas"

    id = db.Column(db.Integer, primary_key=True)
    estudiante_id = db.Column(db.Integer, db.ForeignKey("estudiantes.id", ondelete="CASCADE"), nullable=False)
    tipo = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.Text, nullable=False)

    activa = db.Column(db.Boolean, default=True, nullable=False)
    fecha_creacion = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Destinatario explícito (superior inmediato / responsable de tratamiento)
    destinatario_usuario_id = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id", ondelete="SET NULL"),
        nullable=True
    )
    destinatario_rol = db.Column(db.String(30), nullable=True)
    sede_id = db.Column(
        db.Integer,
        db.ForeignKey("sedes.id", ondelete="SET NULL"),
        nullable=True
    )
    citacion_id = db.Column(
        db.Integer,
        db.ForeignKey("citaciones_acudiente.id", ondelete="SET NULL"),
        nullable=True
    )
    novedad_id = db.Column(
        db.Integer,
        db.ForeignKey("novedades.id", ondelete="SET NULL"),
        nullable=True
    )

    # Columnas de atención (quién atendió / resolvió realmente)
    atendida = db.Column(db.Boolean, default=False, nullable=False)
    atendida_por = db.Column(db.Integer, db.ForeignKey("usuarios.id", ondelete="SET NULL"), nullable=True)
    fecha_atencion = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.Index('idx_alertas_estudiante', 'estudiante_id'),
        db.Index('idx_alertas_activa_atendida', 'activa', 'atendida'),
        db.Index('idx_alertas_tipo_atendida', 'tipo', 'atendida'),
        db.Index('idx_alertas_atendida_por', 'atendida_por'),
        db.Index('idx_alertas_destinatario_usuario', 'destinatario_usuario_id'),
        db.Index('idx_alertas_destinatario_rol', 'destinatario_rol'),
        db.Index('idx_alertas_sede', 'sede_id'),
        db.Index('idx_alertas_citacion', 'citacion_id'),
        db.Index('idx_alertas_novedad', 'novedad_id'),
    )

    # Relaciones
    estudiante = db.relationship("Estudiante", backref=db.backref("alertas", lazy=True, cascade="all, delete-orphan"))
    usuario_atencion = db.relationship("Usuario", foreign_keys=[atendida_por])
    destinatario_usuario = db.relationship("Usuario", foreign_keys=[destinatario_usuario_id])
    sede = db.relationship("Sede", foreign_keys=[sede_id])
    citacion = db.relationship("CitacionAcudiente", foreign_keys=[citacion_id])
    novedad = db.relationship("Novedad", foreign_keys=[novedad_id])