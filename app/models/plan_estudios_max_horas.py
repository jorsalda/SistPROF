from app.extensions import db


class PlanEstudiosMaxHoras(db.Model):
    __tablename__ = "plan_estudios_max_horas"
    __table_args__ = (
        db.UniqueConstraint("colegio_id", "grado_key", name="uq_plan_max_horas_colegio_grado"),
        {"extend_existing": True},
    )

    id = db.Column(db.Integer, primary_key=True)

    colegio_id = db.Column(
        db.Integer,
        db.ForeignKey("colegios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    grado_key = db.Column(db.String(60), nullable=False)

    max_horas = db.Column(db.Integer, nullable=True)

    colegio = db.relationship("Colegio", backref="plan_estudios_max_horas")

    def __repr__(self):
        return f"<PlanEstudiosMaxHoras colegio={self.colegio_id} grado={self.grado_key} max={self.max_horas}>"
