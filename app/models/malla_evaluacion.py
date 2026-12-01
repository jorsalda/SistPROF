from app.extensions import db
from datetime import datetime

class MallaEvaluacion(db.Model):
    __tablename__ = "malla_evaluacion"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    colegio_id = db.Column(db.Integer, db.ForeignKey("colegios.id"), nullable=False)
    docente_id = db.Column(db.Integer, db.ForeignKey("docentes.id"), nullable=False)
    materia_id = db.Column(db.Integer, db.ForeignKey("materias.id"), nullable=False)
    grado = db.Column(db.String(20), nullable=False)
    periodo_id = db.Column(db.Integer, db.ForeignKey("periodos_academicos.id"), nullable=False)
    anio_lectivo = db.Column(db.Integer, nullable=False)
    plantilla_id = db.Column(db.Integer, db.ForeignKey("malla_plantilla.id"))
    fecha_creacion = db.Column(db.DateTime, server_default=db.func.current_timestamp())
    fecha_actualizacion = db.Column(db.DateTime, onupdate=datetime.utcnow)
    activo = db.Column(db.Boolean, default=True, server_default=db.text("true"))

    detalles = db.relationship("MallaEvaluacionDetalle", backref="malla", lazy=True)

class MallaEvaluacionDetalle(db.Model):
    __tablename__ = "malla_evaluacion_detalle"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    malla_id = db.Column(db.Integer, db.ForeignKey("malla_evaluacion.id"), nullable=False)
    orden = db.Column(db.Integer, nullable=False)
    competencia_id = db.Column(db.Integer, db.ForeignKey("competencias.id"))
    indicador_id = db.Column(db.Integer, db.ForeignKey("indicadores_logro.id"))
    competencia_texto = db.Column(db.Text)
    indicador_texto = db.Column(db.Text)
    planeacion_texto = db.Column(db.Text)
    registro_texto = db.Column(db.Text)
    rubrica_texto = db.Column(db.Text)
    resultados_texto = db.Column(db.Text)
    plan_apoyo_texto = db.Column(db.Text)
    analisis_texto = db.Column(db.Text)

class MallaPlantilla(db.Model):
    __tablename__ = "malla_plantilla"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    colegio_id = db.Column(db.Integer, db.ForeignKey("colegios.id"), nullable=False)
    nombre = db.Column(db.String(100), nullable=False)
    descripcion = db.Column(db.Text)
    creado_por = db.Column(db.Integer, db.ForeignKey("usuarios.id"), nullable=False)
    fecha_creacion = db.Column(db.DateTime, server_default=db.func.current_timestamp())
    activo = db.Column(db.Boolean, default=True, server_default=db.text("true"))

    columnas = db.relationship("MallaPlantillaColumna", backref="plantilla", lazy=True)

class MallaPlantillaColumna(db.Model):
    __tablename__ = "malla_plantilla_columna"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    plantilla_id = db.Column(db.Integer, db.ForeignKey("malla_plantilla.id"), nullable=False)
    orden = db.Column(db.Integer, nullable=False)
    clave = db.Column(db.String(50), nullable=False)
    titulo = db.Column(db.String(150), nullable=False)
    tipo = db.Column(db.String(30), server_default=db.text("'texto'"))
    requerida = db.Column(db.Boolean, default=False, server_default=db.text("false"))