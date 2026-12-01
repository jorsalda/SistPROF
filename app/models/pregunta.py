# app/models/pregunta.py
from app.extensions import db
from datetime import datetime
from sqlalchemy.dialects.postgresql import JSONB


class Pregunta(db.Model):
    __tablename__ = "preguntas"
    __table_args__ = (
        db.Index('idx_preguntas_examen', 'examen_id'),
    )

    id = db.Column(db.Integer, primary_key=True)
    tipo = db.Column(db.String(20), default='icfes', nullable=False)
    texto = db.Column(db.Text, nullable=False)
    opciones = db.Column(JSONB)
    respuesta_correcta = db.Column(db.String(300))
    rubrica_ia = db.Column(db.Text)
    puntos_maximos = db.Column(db.Integer, default=0)
    explicacion = db.Column(db.Text)
    tema = db.Column(db.String(100))
    dificultad = db.Column(db.String(20))
    materia_id = db.Column(db.Integer, db.ForeignKey("materias.id"))

    # NUEVAS COLUMNAS PARA EL BANCO DE PREGUNTAS
    docente_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=True)
    colegio_id = db.Column(db.Integer, db.ForeignKey('colegios.id'), nullable=True)  # ✅ NUEVO
    examen_id = db.Column(db.Integer, db.ForeignKey('examenes.id'), nullable=True)

    url_contexto = db.Column(db.String(300), nullable=True)
    tipo_contexto = db.Column(db.String(20), nullable=True)

    # Contexto en formato JSONB (conserva datos historicos)
    contexto = db.Column(JSONB, nullable=True)

    # ✅ NUEVO: Vínculo con el indicador de logro para calificación por competencia
    indicador_logro_id = db.Column(
        db.Integer,
        db.ForeignKey("indicadores_logro.id", ondelete="SET NULL"),
        nullable=True
    )

    fecha_creacion = db.Column(db.DateTime, default=datetime.utcnow)
    activo = db.Column(db.Boolean, default=True)

    # Relaciones
    materia = db.relationship("Materia", backref="preguntas")
    docente = db.relationship("Usuario", backref="preguntas_creadas", foreign_keys=[docente_id])
    colegio = db.relationship("Colegio", backref="preguntas_colegio")  # ✅ NUEVO
    examen = db.relationship("Examen", backref="preguntas_asignadas", foreign_keys=[examen_id])

    # ✅ RELACIÓN CON INDICADOR DE LOGRO
    indicador_logro = db.relationship("IndicadorLogro", backref="preguntas_vinculadas")

    def to_dict(self):
        return {
            'id': self.id,
            'tipo': self.tipo,
            'texto': self.texto,
            'opciones': self.opciones,
            'respuesta_correcta': self.respuesta_correcta,
            'explicacion': self.explicacion,
            'tema': self.tema,
            'dificultad': self.dificultad,
            'materia_id': self.materia_id,
            'docente_id': self.docente_id,
            'colegio_id': self.colegio_id,  # ✅ NUEVO
            'examen_id': self.examen_id,
            'url_contexto': self.url_contexto,
            'tipo_contexto': self.tipo_contexto,
            'contexto': self.contexto,
            'indicador_logro_id': self.indicador_logro_id
        }

    def __repr__(self):
        return f"<Pregunta {self.id} - {self.tema}>"