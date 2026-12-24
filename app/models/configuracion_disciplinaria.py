from app.extensions import db


class ConfiguracionDisciplinaria(db.Model):
    __tablename__ = "configuracion_disciplinaria"

    id = db.Column(db.Integer, primary_key=True)

    dias_prescripcion = db.Column(
        db.Integer,
        default=30
    )

    max_tipo1 = db.Column(
        db.Integer,
        default=3
    )

    max_tipo2 = db.Column(
        db.Integer,
        default=3
    )

    # Opciones de citación automática al acudiente
    citar_conversion_tipo1_tipo2 = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text('false')
    )

    citar_tipo2 = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text('false')
    )

    citar_tipo3 = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text('false')
    )

    # Opciones de llegada tarde (conteo por novedad LLEGADA_TARDE en ventana de prescripción)
    max_llegadas_tarde = db.Column(
        db.Integer,
        nullable=False,
        default=3,
        server_default=db.text('3')
    )

    # Se almacena como int (1/0) por compatibilidad con la columna real en BD (integer).
    citar_llegada_tarde_umbral = db.Column(
        db.Integer,
        nullable=False,
        default=0,
        server_default=db.text('0')
    )

    citar_cada_llegada_tarde = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
        server_default=db.text('false')
    )

    colegio_id = db.Column(
        db.Integer,
        db.ForeignKey("colegios.id", ondelete="CASCADE"),
        nullable=False
    )

    colegio = db.relationship(
        "Colegio",
        backref="configuracion_disciplinaria"
    )