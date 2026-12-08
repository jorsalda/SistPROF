from app.extensions import db
from datetime import datetime
from enum import Enum as PyEnum


class TipoNovedad(PyEnum):
    DISCIPLINA = "DISCIPLINA"
    ACADEMICO = "ACADEMICO"
    LLEGADA_TARDE = "LLEGADA_TARDE"
    SALUD = "SALUD"
    SEGUIMIENTO = "SEGUIMIENTO"
    APOYO = "APOYO"
    CALAMIDAD = "CALAMIDAD"
    OTRO = "OTRO"


class TipoGravedad(PyEnum):
    TIPO_1 = "Tipo 1"
    TIPO_2 = "Tipo 2"
    TIPO_3 = "Tipo 3"


class Novedad(db.Model):
    __tablename__ = "novedades"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)

    tipo_novedad = db.Column(
        db.Enum(TipoNovedad, values_callable=lambda x: [e.value for e in x]),
        nullable=False
    )
    informe = db.Column(db.Text, nullable=False)
    fecha = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    hora = db.Column(db.Time, nullable=False, default=datetime.utcnow)
    categoria = db.Column(db.String(20), nullable=True)

    gravedad = db.Column(
        db.Enum(TipoGravedad, values_callable=lambda x: [e.value for e in x]),
        nullable=False
    )

    # ✅ CAMPOS FALTANTES AGREGADOS
    notificada = db.Column(db.Boolean, default=False)
    editada_en = db.Column(db.DateTime, nullable=True)
    editada_por = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id", ondelete="SET NULL"),
        nullable=True
    )

    # Anulación lógica (trazable, sin borrado físico)
    anulada = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text("false"))
    anulada_en = db.Column(db.DateTime, nullable=True)
    anulada_por = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id", ondelete="SET NULL"),
        nullable=True
    )
    motivo_anulacion = db.Column(db.Text, nullable=True)

    estudiante_id = db.Column(
        db.Integer,
        db.ForeignKey("estudiantes.id", ondelete="CASCADE"),
        nullable=False
    )
    registrada_por = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id"),
        nullable=True
    )

    # Relaciones
    estudiante = db.relationship("Estudiante", backref="novedades", lazy=True)

    # ✅ Relación para el que editó / anuló
    usuario_edicion = db.relationship("Usuario", foreign_keys=[editada_por])
    usuario_anulacion = db.relationship("Usuario", foreign_keys=[anulada_por])

    def __repr__(self):
        return f'<Novedad {self.estudiante_id} - {self.tipo_novedad} ({self.gravedad})>'