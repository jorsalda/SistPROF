from app.extensions import db
from datetime import datetime


class Docente(db.Model):
    __tablename__ = "docentes"
    __table_args__ = (
        db.Index('idx_docentes_colegio', 'colegio_id'),
        db.Index('idx_docentes_sede', 'sede_id'),
        db.Index('idx_docentes_documento', 'documento'),
        db.Index('idx_docentes_email', 'email'),
        db.UniqueConstraint('documento', name='uq_docentes_documento'),
        {'extend_existing': True}
    )

    # ========== COLUMNAS ==========
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(100), nullable=False)

    # ✅ NUEVO CAMPO
    segundo_nombre = db.Column(db.String(100), nullable=True)

    apellido = db.Column(db.String(100), nullable=True)  # ✅ NUEVO

    # ✅ NUEVO CAMPO
    segundo_apellido = db.Column(db.String(100), nullable=True)

    documento = db.Column(db.String(20), nullable=False)
    telefono = db.Column(db.String(20), nullable=True)
    email = db.Column(db.String(120), nullable=False)
    direccion = db.Column(db.String(200), nullable=True)  # ✅ NUEVO
    activo = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text('true'))
    fecha_creacion = db.Column(db.DateTime, default=datetime.now)

    # ========== CLAVES FORÁNEAS ==========
    colegio_id = db.Column(
        db.Integer,
        db.ForeignKey("colegios.id"),
        nullable=False
    )
    usuario_id = db.Column(
        db.Integer,
        db.ForeignKey("usuarios.id", ondelete="CASCADE"),
        nullable=True,
        unique=True
    )
    sede_id = db.Column(
        db.Integer,
        db.ForeignKey("sedes.id", ondelete="RESTRICT"),
        nullable=True
    )

    # ========== RELACIONES ==========

    # Colegio
    colegio = db.relationship(
        "Colegio",
        foreign_keys=[colegio_id],
        back_populates="docentes",
        lazy=True
    )

    # Usuario
    usuario = db.relationship(
        "Usuario",
        foreign_keys=[usuario_id],
        lazy=True
    )

    # Sede
    sede = db.relationship(
        "Sede",
        foreign_keys=[sede_id],
        back_populates="docentes_sede",
        lazy=True
    )

    # Estudiantes tutelados
    estudiantes_tutelados = db.relationship(
        "Estudiante",
        foreign_keys="Estudiante.docente_id",
        back_populates="docente_tutor",
        lazy=True
    )

    # ⭐ Clases que imparte este docente
    clases = db.relationship(
        "Clase",
        foreign_keys="Clase.docente_id",
        back_populates="docente",
        lazy=True
    )

    # Permisos
    permisos = db.relationship(
        "Permiso",
        backref="docente",
        cascade="all, delete-orphan",
        lazy=True
    )

    areas_docente_asignadas = db.relationship(
        "DocenteAreas",
        back_populates="docente",
        cascade="all, delete-orphan"
    )

    # ✅ MÉTODO ACTUALIZADO
    @property
    def nombre_completo(self):
        """Retorna el nombre completo del docente con los 4 campos"""
        partes = [self.nombre, self.segundo_nombre, self.apellido, self.segundo_apellido]
        return " ".join([p for p in partes if p])

    def __repr__(self):
        return f'<Docente {self.nombre_completo}>'