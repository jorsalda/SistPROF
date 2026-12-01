from app.extensions import db

class GrupoArea(db.Model):
    __tablename__ = "grupo_areas"
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    grupo_id = db.Column(db.Integer, db.ForeignKey("grupos.id", ondelete="CASCADE"), nullable=False)
    area_id = db.Column(db.Integer, db.ForeignKey("areas_gestion.id", ondelete="CASCADE"), nullable=False)
    docente_id = db.Column(db.Integer, db.ForeignKey("docentes.id", ondelete="SET NULL"))
    horario = db.Column(db.String(100))
    salon = db.Column(db.String(50))
    activo = db.Column(db.Boolean)
    fecha_asignacion = db.Column(db.DateTime)