from flask import Blueprint, render_template, redirect, url_for, request, flash, abort, session, jsonify, send_file, current_app
from flask_login import login_required, current_user
from datetime import datetime, timedelta
import os
import re
import json
import uuid
from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename
from sqlalchemy import or_
from sqlalchemy import func
from sqlalchemy.orm import joinedload
from app.models.coordinador import Coordinador
from app.extensions import db
from app.utils.permisos import requiere_permiso, requiere_permiso_o_roles, tiene_permiso
from app.utils.permisos_catalogo import (
    SECRETARIA_CREAR_DOCENTES,
    SECRETARIA_EDITAR_DOCENTES,
    SECRETARIA_ELIMINAR_DOCENTES,
    SECRETARIA_CREAR_COORDINADORES,
    SECRETARIA_EDITAR_COORDINADORES,
    SECRETARIA_ELIMINAR_COORDINADORES,
    SECRETARIA_CREAR_PROFESIONAL_PIAR,
    SECRETARIA_EDITAR_PROFESIONAL_PIAR,
    SECRETARIA_CREAR_PSICOLOGOS,
    SECRETARIA_EDITAR_PSICOLOGOS,
)
from app.models.colegio import Colegio
from app.models.docente import Docente
from app.models.permiso import Permiso
from app.models.sede import Sede
from app.models.estudiante import Estudiante
from app.models.jornada import Jornada
from app.models.usuario import Usuario
from app.models.grupo import Grupo
from app.models.grupo_materia import GrupoMateria
from app.models.materia import Materia
from app.models.clase import Clase, DiaSemana
from app.models.areas_gestion import AreaGestion
from app.models.notification_log import NotificationLog
from app.models.citacion_acudiente import CitacionAcudiente
from app.models.acudiente import Acudiente
from app.models.estudiante_acudiente import EstudianteAcudiente
from app.models.plan_estudios import PlanEstudios
from app.models.plan_estudios_max_horas import PlanEstudiosMaxHoras
from app.models.nivel_materia import NivelMateria
from app.models.jornada_bloque import JornadaBloque
from app.services.colegio_usuarios_service import (
    crear_usuario_operativo,
    editar_usuario_operativo,
    listar_usuarios_operativos,
    ROLES_PERMITIDOS,
)
from app.services.horario_validacion_service import (
    LIMITE_HORAS_DOCENTE_SEMANAL,
    buscar_cruce_docente,
    clase_activa_grupo_celda,
    cargas_docentes_colegio,
    contraste_horario_vs_carga,
    contar_bloques_docente_activos,
    docentes_completos_ids,
    resumen_horas_gm,
    validar_grupo_materia_para_celda,
)
from app.services.horario_auto_service import auto_completar_horarios_grupos, redistribuir_horario_grupo
from app.utils.permisos_catalogo import CATALOGO, catalogo_por_grupo
from app.models.permiso_usuario import PermisoUsuario
from app.models.alerta import Alerta  # ✅ AGREGAR ESTA LÍNEA
from app.models.novedad import Novedad
from app.services.citacion_notifier import enviar_citacion_por_correo
colegio_bp = Blueprint(
    "colegio",
    __name__,
    url_prefix="/dashboard"
)


# ==========================================================
# ESCUDO INSTITUCIONAL (multi-tenant, seguro)
# ==========================================================
ALLOWED_ESCUDO_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_ESCUDO_MIMES = {"image/png", "image/jpeg", "image/webp"}
MAX_ESCUDO_BYTES = 2 * 1024 * 1024  # 2 MB


def _colegio_static_folder() -> str:
    # Usa la carpeta static real de Flask (../static según create_app)
    try:
        folder = current_app.static_folder
        if folder:
            return os.path.abspath(folder)
    except Exception:
        pass
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "static"))


def _escudo_abs_path(escudo_path: str | None) -> str | None:
    if not escudo_path:
        return None
    static_folder = _colegio_static_folder()
    abs_path = os.path.abspath(os.path.join(static_folder, escudo_path))
    # evitar path traversal
    if not abs_path.startswith(static_folder + os.sep):
        return None
    return abs_path


def _escudo_url(colegio) -> str | None:
    path = getattr(colegio, "escudo_path", None)
    if not path:
        return None

    # ✅ Si ya es una URL de Supabase (empieza con http), devolverla tal cual
    if path.startswith("http://") or path.startswith("https://"):
        return path

    # Si es un path local viejo (para no romper lo que ya existía)
    abs_path = _escudo_abs_path(path)
    if not abs_path or not os.path.exists(abs_path):
        return None
    return url_for('static', filename=path)


def _escudo_pdf_src(colegio) -> str | None:
    """Fuente de escudo para PDFs (WeasyPrint): URL https pública o file:// local legacy."""
    path = getattr(colegio, "escudo_path", None)
    if not path:
        return None
    if str(path).startswith(("http://", "https://")):
        return path
    abs_path = _escudo_abs_path(path)
    if abs_path and os.path.exists(abs_path):
        from pathlib import Path
        return Path(abs_path).resolve().as_uri()
    return None


def _eliminar_escudo_archivo(colegio) -> None:
    path = getattr(colegio, "escudo_path", None)
    if not path or str(path).startswith(("http://", "https://")):
        # Para URLs (Supabase Storage) no se borra archivo local aquí.
        return
    abs_path = _escudo_abs_path(path)
    if abs_path and os.path.exists(abs_path):
        try:
            os.remove(abs_path)
        except Exception:
            pass


def _guardar_escudo_archivo(colegio, archivo) -> str:
    import os
    import uuid
    from supabase import create_client, Client
    from flask import current_app

    # Validar extensión
    ext = os.path.splitext(archivo.filename)[1].lower()
    if ext not in ['.png', '.jpg', '.jpeg', '.gif', '.webp']:
        raise ValueError("Formato de imagen no permitido. Usa PNG, JPG, JPEG, GIF o WEBP.")

    # Validar tamaño (2 MB)
    archivo.seek(0, os.SEEK_END)
    size = archivo.tell()
    archivo.seek(0)
    if size > 2 * 1024 * 1024:
        raise ValueError("El escudo supera el tamaño máximo de 2 MB.")

    # Conectar a Supabase
    supabase_url = os.environ.get("SUPABASE_URL")
    supabase_key = os.environ.get("SUPABASE_KEY")
    if not supabase_url or not supabase_key:
        raise Exception("Faltan las credenciales de Supabase en el .env")

    supabase: Client = create_client(supabase_url, supabase_key)

    # Nombre único
    nuevo_nombre = f"escudo_{uuid.uuid4().hex[:10]}{ext}"

    # Leer archivo en memoria y subirlo a Supabase (bucket 'escudos')
    contenido = archivo.read()
    supabase.storage.from_("escudos").upload(
        path=nuevo_nombre,
        file=contenido,
        file_options={"content-type": archivo.mimetype}
    )

    # Obtener URL pública
    url_publica = supabase.storage.from_("escudos").get_public_url(nuevo_nombre)

    # Guardar el nombre en el campo escudo_path (solo el nombre, no la URL completa)
    # Pero como el código usa _escudo_url para armar la URL, guardaremos la URL directamente
    return url_publica


@colegio_bp.app_context_processor
def inject_escudo_colegio():
    # Disponible en templates base/dashboard sin repetir consultas manuales.
    if not getattr(current_user, "is_authenticated", False):
        return {}
    colegio = getattr(current_user, "colegio", None)
    if not colegio and getattr(current_user, "colegio_id", None):
        try:
            colegio = Colegio.query.get(current_user.colegio_id)
        except Exception:
            colegio = None
    return {
        "colegio_actual": colegio,
        "colegio_escudo_url": _escudo_url(colegio) if colegio else None,
    }


@colegio_bp.route('/configuracion/escudo', methods=['GET', 'POST'])
@login_required
def configuracion_escudo():
    if not current_user.es_admin_colegio:
        abort(403)
    colegio = Colegio.query.filter_by(id=current_user.colegio_id).first_or_404()

    if request.method == 'POST':
        accion = (request.form.get('accion') or 'subir').strip().lower()
        try:
            if accion == 'quitar':
                _eliminar_escudo_archivo(colegio)
                colegio.escudo_path = None
                db.session.commit()
                flash('Escudo eliminado correctamente.', 'success')
                return redirect(url_for('colegio.configuracion_escudo'))

            archivo = request.files.get('escudo')
            if not archivo or not archivo.filename:
                flash('Selecciona un archivo de imagen para el escudo.', 'warning')
                return redirect(url_for('colegio.configuracion_escudo'))

            colegio.escudo_path = _guardar_escudo_archivo(colegio, archivo)
            db.session.commit()
            flash('Escudo actualizado correctamente.', 'success')
            return redirect(url_for('colegio.configuracion_escudo'))
        except ValueError as e:
            db.session.rollback()
            flash(str(e), 'danger')
        except Exception as e:
            db.session.rollback()
            flash(f'No se pudo actualizar el escudo: {str(e)}', 'danger')

    return render_template(
        'colegio/configuracion_escudo.html',
        colegio=colegio,
        escudo_url=_escudo_url(colegio),
    )


# ==========================================================
# DASHBOARD PRINCIPAL
# ==========================================================
@colegio_bp.route("/")
@login_required
def dashboard():
    if current_user.is_superadmin:
        return redirect(url_for("admin.dashboard"))

    colegio = Colegio.query.get_or_404(current_user.colegio_id)
    hoy = datetime.utcnow().date()

    total_sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).count()
    total_jornadas = Jornada.query.filter_by(colegio_id=current_user.colegio_id, activo=True).count()
    total_docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).count()
    total_estudiantes = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True).count()
    total_permisos = Permiso.query.filter_by(colegio_id=current_user.colegio_id).count()

    permisos_activos = Permiso.query.filter(
        Permiso.colegio_id == current_user.colegio_id,
        Permiso.fecha_inicio <= hoy,
        Permiso.fecha_fin >= hoy
    ).count()

    permisos_futuros = Permiso.query.filter(
        Permiso.colegio_id == current_user.colegio_id,
        Permiso.fecha_inicio > hoy
    ).count()

    ultimos_permisos = Permiso.query.filter_by(
        colegio_id=current_user.colegio_id
    ).order_by(Permiso.fecha_inicio.desc()).limit(5).all()

    membresias_pendientes = []
    if current_user.colegio_id == 46:
        from app.models.membresia import Membresia
        membresias_pendientes = Membresia.query.join(
            Usuario, Membresia.usuario_id == Usuario.id
        ).filter(
            Usuario.colegio_id == current_user.colegio_id,
            Membresia.estado == 'pendiente'
        ).all()
    return render_template(
        "colegio/dashboard.html",
        colegio=colegio,
        total_sedes=total_sedes,
        total_jornadas=total_jornadas,
        total_docentes=total_docentes,
        total_estudiantes=total_estudiantes,
        total_permisos=total_permisos,
        permisos_activos=permisos_activos,
        permisos_futuros=permisos_futuros,
        ultimos_permisos=ultimos_permisos,
        hoy=hoy
    )


# ==========================================================
# SEDES
# ==========================================================
@colegio_bp.route("/sedes")
@login_required
@requiere_permiso('secretaria.ver_sedes')
def sedes():
    colegio = Colegio.query.get_or_404(current_user.colegio_id)
    sedes = colegio.sedes
    return render_template("colegio/sedes.html", colegio=colegio, sedes=sedes)


@colegio_bp.route("/sedes/nueva", methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.crear_sedes')
def nueva_sede():
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        direccion = request.form.get("direccion", "").strip()
        telefono = request.form.get("telefono", "").strip()
        activo = request.form.get("activo") == "on"

        if not nombre:
            flash("El nombre de la sede es obligatorio", "danger")
            return redirect(url_for("colegio.nueva_sede"))

        existe = Sede.query.filter_by(nombre=nombre, colegio_id=current_user.colegio_id).first()
        if existe:
            flash("Ya existe una sede con ese nombre", "warning")
            return redirect(url_for("colegio.nueva_sede"))

        sede = Sede(
            nombre=nombre,
            direccion=direccion if direccion else None,
            telefono=telefono if telefono else None,
            activo=activo,
            colegio_id=current_user.colegio_id
        )
        db.session.add(sede)
        db.session.commit()
        flash("Sede registrada correctamente", "success")
        return redirect(url_for("colegio.sedes"))

    return render_template("colegio/formulario_sede.html")


@colegio_bp.route("/sedes/<int:sede_id>")
@login_required
def detalle_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    docentes = Docente.query.filter_by(sede_id=sede.id, activo=True).order_by(Docente.nombre).all()
    estudiantes = Estudiante.query.filter_by(sede_id=sede.id, activo=True).all()
    jornadas = Jornada.query.filter_by(sede_id=sede.id, activo=True).all()
    return render_template("colegio/detalle_sede.html", sede=sede, docentes=docentes, estudiantes=estudiantes,
                           jornadas=jornadas)


@colegio_bp.route("/sedes/<int:sede_id>/editar", methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.editar_sedes')
def editar_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    if request.method == "POST":
        sede.nombre = request.form.get("nombre")
        sede.direccion = request.form.get("direccion")
        sede.telefono = request.form.get("telefono")
        sede.activo = request.form.get("activo") == "on"
        db.session.commit()
        flash("Sede actualizada correctamente", "success")
        return redirect(url_for("colegio.detalle_sede", sede_id=sede.id))

    return render_template("colegio/formulario_sede.html", sede=sede)


@colegio_bp.route("/sedes/<int:sede_id>/desactivar", methods=["POST"])
@login_required
@requiere_permiso('secretaria.editar_sedes')
def desactivar_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    sede.activo = False
    db.session.commit()
    flash("Sede desactivada correctamente", "warning")
    return redirect(url_for("colegio.sedes"))


@colegio_bp.route("/sedes/<int:sede_id>/activar", methods=["POST"])
@login_required
@requiere_permiso('secretaria.editar_sedes')
def activar_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    sede.activo = True
    db.session.commit()
    flash("Sede activada correctamente", "success")
    return redirect(url_for("colegio.sedes"))


@colegio_bp.route('/seleccionar-sede/<int:sede_id>')
@login_required
def seleccionar_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first()
    if sede:
        session['sede_actual_id'] = sede_id
        flash(f'Sede seleccionada: {sede.nombre}', 'success')
    else:
        flash('Sede no válida', 'danger')
    return redirect(
        url_for('secretaria.dashboard') if current_user.rol == 'secretaria' else url_for('colegio.dashboard'))


# ==========================================================
# JORNADAS
# ==========================================================
@colegio_bp.route("/sedes/<int:sede_id>/jornadas")
@login_required
@requiere_permiso('secretaria.ver_jornadas')
def jornadas_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    jornadas = sede.jornadas
    return render_template("colegio/jornadas_sede.html", sede=sede, jornadas=jornadas)


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/nueva", methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.crear_jornadas')
def nueva_jornada(sede_id):
    sede = Sede.query.filter_by(
        id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        hora_inicio = request.form.get("hora_inicio")
        hora_fin = request.form.get("hora_fin")
        tolerancia_minutos = request.form.get(
            "tolerancia_minutos",
            type=int,
            default=0
        )

        jornada_existente = Jornada.query.filter(
            Jornada.colegio_id == current_user.colegio_id,
            Jornada.sede_id == sede.id,
            func.lower(Jornada.nombre) == nombre.lower()
        ).first()

        if jornada_existente:
            flash(f'La jornada "{nombre}" ya existe.', "danger")
            return redirect(request.url)

        jornada = Jornada(
            nombre=nombre,
            hora_inicio=hora_inicio,
            hora_fin=hora_fin,
            tolerancia_minutos=tolerancia_minutos,
            sede_id=sede.id,
            colegio_id=current_user.colegio_id,
            activo=True
        )

        db.session.add(jornada)
        db.session.commit()
        flash("Jornada registrada correctamente.", "success")
        return redirect(url_for("colegio.jornadas_sede", sede_id=sede.id))

    return render_template("colegio/formulario_jornada.html", sede=sede)


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/editar", methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.editar_jornadas')
def editar_jornada(sede_id, jornada_id):
    jornada = Jornada.query.filter_by(
        id=jornada_id,
        sede_id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()

    if request.method == "POST":
        jornada.nombre = request.form.get("nombre", "").strip()
        jornada.hora_inicio = request.form.get("hora_inicio")
        jornada.hora_fin = request.form.get("hora_fin")
        jornada.tolerancia_minutos = int(request.form.get("tolerancia_minutos", 0))
        jornada.activo = request.form.get("activo") == "on"

        db.session.commit()
        flash("Jornada actualizada correctamente", "success")
        return redirect(url_for("colegio.jornadas_sede", sede_id=sede.id))

    return render_template("colegio/formulario_jornada.html", sede=sede, jornada=jornada)


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/cambiar-estado", methods=["POST"])
@login_required
@requiere_permiso('secretaria.editar_jornadas')
def cambiar_estado_jornada(sede_id, jornada_id):
    jornada = Jornada.query.filter_by(
        id=jornada_id,
        sede_id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    jornada.activo = not jornada.activo
    db.session.commit()

    estado = "activada" if jornada.activo else "desactivada"
    flash(f"Jornada '{jornada.nombre}' {estado} correctamente", "success" if jornada.activo else "warning")
    return redirect(url_for("colegio.jornadas_sede", sede_id=sede_id))


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos")
@login_required
@requiere_permiso('secretaria.ver_grupos')
def lista_grupos(sede_id, jornada_id):
    sede = Sede.query.filter_by(
        id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    jornada = Jornada.query.filter_by(
        id=jornada_id,
        sede_id=sede.id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    grupos = Grupo.query.filter_by(
        colegio_id=current_user.colegio_id,
        sede_id=sede.id,
        jornada_id=jornada.id,
        activo=True
    ).order_by(
        Grupo.grado,
        Grupo.nombre
    ).all()

    return render_template(
        "colegio/grupos.html",
        sede=sede,
        jornada=jornada,
        grupos=grupos,
    )


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/nuevo", methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.crear_grupos')
def nuevo_grupo(sede_id, jornada_id):
    """
    Crea un nuevo grupo. En GET usa sede_id y jornada_id de la URL como
    valores por defecto. En POST lee sede_id y jornada_id del formulario
    para permitir crear el grupo en cualquier sede/jornada del colegio.
    """
    # ── Cargar todas las sedes del colegio (para el <select>) ─────────
    sedes = Sede.query.filter_by(
        colegio_id=current_user.colegio_id
    ).order_by(Sede.nombre).all()

    # ── NUEVO: Cargar grados estándar + personalizados (Aceleración, etc.) ──
    grados_db = [g[0] for g in db.session.query(PlanEstudios.grado).filter_by(
        colegio_id=current_user.colegio_id, activo=True
    ).distinct().all()]

    grados_base = ['Pre-jardín', 'Jardín', 'Transición', '1°', '2°', '3°', '4°', '5°', '6°', '7°', '8°', '9°', '10°',
                   '11°']
    todos_los_grados = sorted(list(set(grados_base + grados_db)))

    # ── Sede y jornada por defecto (para GET, o para re-render en error) ──
    sede = Sede.query.filter_by(
        id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    jornada = Jornada.query.filter_by(
        id=jornada_id,
        sede_id=sede.id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    if request.method == "POST":
        # ── Leer sede y jornada del formulario (pueden haber cambiado) ──
        sede_id_form = request.form.get("sede_id", type=int) or sede.id
        jornada_id_form = request.form.get("jornada_id", type=int) or jornada.id

        # Validar que la sede y jornada del form pertenezcan al colegio
        sede = Sede.query.filter_by(
            id=sede_id_form,
            colegio_id=current_user.colegio_id
        ).first()
        if not sede:
            flash("La sede seleccionada no es válida.", "danger")
            return redirect(url_for("colegio.lista_grupos",
                                    sede_id=sede_id, jornada_id=jornada_id))

        jornada = Jornada.query.filter_by(
            id=jornada_id_form,
            sede_id=sede.id,
            colegio_id=current_user.colegio_id
        ).first()
        if not jornada:
            flash("La jornada seleccionada no es válida.", "danger")
            return redirect(url_for("colegio.lista_grupos",
                                    sede_id=sede.id, jornada_id=jornada_id))

        # ── Docentes filtrados por la sede seleccionada en el form ──
        docentes = Docente.query.filter_by(
            colegio_id=current_user.colegio_id,
            sede_id=sede.id,
            activo=True
        ).order_by(Docente.nombre).all()

        grado = request.form.get("grado")
        nombre = request.form.get("nombre")
        director_docente_id = request.form.get("director_docente_id") or None
        anio_lectivo = datetime.now().year

        # ── Validar duplicado ─────────────────────────────────────────
        grupo_duplicado = Grupo.query.filter_by(
            colegio_id=current_user.colegio_id,
            sede_id=sede.id,
            jornada_id=jornada.id,
            anio_lectivo=anio_lectivo,
            grado=grado,
            nombre=nombre
        ).first()

        if grupo_duplicado:
            flash(f"El grupo {grado}{nombre} ya existe en esta jornada.", "danger")
            return render_template(
                "colegio/formulario_grupo.html",
                sede=sede, jornada=jornada, sedes=sedes, docentes=docentes,
                grupo=None, grados=todos_los_grados
            )

        # ── Validar que el docente no sea director de otro grupo ─────
        if director_docente_id:
            grupo_existente = Grupo.query.filter(
                Grupo.director_docente_id == director_docente_id,
                Grupo.activo == True,
                Grupo.colegio_id == current_user.colegio_id
            ).first()

            if grupo_existente:
                flash(f"El docente ya dirige el grupo {grupo_existente.grado}{grupo_existente.nombre}", "danger")
                return render_template(
                    "colegio/formulario_grupo.html",
                    sede=sede, jornada=jornada, sedes=sedes, docentes=docentes,
                    grupo=None, grados=todos_los_grados
                )

        # ── Crear el grupo ────────────────────────────────────────────
        grupo = Grupo(
            grado=grado,
            nombre=nombre,
            capacidad_maxima=request.form.get("capacidad_maxima", type=int),
            director_docente_id=director_docente_id,
            anio_lectivo=anio_lectivo,
            colegio_id=current_user.colegio_id,
            sede_id=sede.id,
            jornada_id=jornada.id,
            activo=True
        )

        db.session.add(grupo)
        db.session.commit()
        flash("Grupo creado correctamente", "success")
        return redirect(url_for("colegio.lista_grupos",
                                sede_id=sede.id, jornada_id=jornada.id))

    # ── GET: docentes de la sede por defecto ──────────────────────────
    docentes = Docente.query.filter_by(
        colegio_id=current_user.colegio_id,
        sede_id=sede.id,
        activo=True
    ).order_by(Docente.nombre).all()

    return render_template(
        "colegio/formulario_grupo.html",
        sede=sede, jornada=jornada, sedes=sedes, docentes=docentes,
        grupo=None, grados=todos_los_grados
    )


@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/<int:grupo_id>/editar",
                  methods=["GET", "POST"])
@login_required
@requiere_permiso('secretaria.editar_grupos')
def editar_grupo(sede_id, jornada_id, grupo_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    jornada = Jornada.query.filter_by(id=jornada_id, sede_id=sede.id, colegio_id=current_user.colegio_id).first_or_404()
    grupo = Grupo.query.filter_by(id=grupo_id, jornada_id=jornada.id, colegio_id=current_user.colegio_id).first_or_404()

    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Docente.nombre).all()

    grupos_fusion = Grupo.query.filter(
        Grupo.id != grupo.id,
        Grupo.grado == grupo.grado,
        Grupo.jornada_id == jornada.id,
        Grupo.colegio_id == current_user.colegio_id,
        Grupo.activo == True
    ).order_by(Grupo.nombre).all()

    if request.method == "POST":
        grupo.grado = request.form.get("grado")
        grupo.nombre = request.form.get("nombre")
        grupo.capacidad_maxima = request.form.get("capacidad_maxima", type=int)
        grupo.director_docente_id = request.form.get("director_docente_id") or None
        db.session.commit()
        flash("Grupo actualizado correctamente", "success")
        return redirect(url_for("colegio.lista_grupos", sede_id=sede.id, jornada_id=jornada.id))

    grupos_inactivos = Grupo.query.filter(
        Grupo.grado == grupo.grado,
        Grupo.jornada_id == jornada.id,
        Grupo.colegio_id == current_user.colegio_id,
        Grupo.activo == False
    ).order_by(Grupo.nombre).all()

    return render_template(
        "colegio/formulario_grupo.html",
        grupo=grupo,
        sede=sede,
        jornada=jornada,
        docentes=docentes,
        grupos_fusion=grupos_fusion,
        grupos_inactivos=grupos_inactivos,
    )


@colegio_bp.route('/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/<int:grupo_id>/dividir',
                  methods=['GET', 'POST'])
@login_required
def dividir_grupo(sede_id, jornada_id, grupo_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    jornada = Jornada.query.filter_by(id=jornada_id, sede_id=sede.id, colegio_id=current_user.colegio_id).first_or_404()
    grupo = Grupo.query.filter_by(id=grupo_id, jornada_id=jornada.id, colegio_id=current_user.colegio_id).first_or_404()

    grupos_inactivos = Grupo.query.filter(
        Grupo.grado == grupo.grado,
        Grupo.jornada_id == jornada.id,
        Grupo.colegio_id == current_user.colegio_id,
        Grupo.activo == False
    ).order_by(Grupo.nombre).all()

    grupos_activos = Grupo.query.filter(
        Grupo.grado == grupo.grado,
        Grupo.jornada_id == jornada.id,
        Grupo.colegio_id == current_user.colegio_id,
        Grupo.activo == True
    ).all()

    letras_usadas = {g.nombre.upper() for g in grupos_activos}
    sugerencia = "A"
    for letra in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        if letra not in letras_usadas:
            sugerencia = letra
            break

    if request.method == "POST":
        opcion = request.form.get("opcion")
        grupo_destino = None

        if opcion and opcion.startswith("reactivar_"):
            grupo_destino_id = int(opcion.split("_")[1])
            grupo_destino = Grupo.query.filter_by(id=grupo_destino_id,
                                                  colegio_id=current_user.colegio_id).first_or_404()
            grupo_destino.activo = True

        elif opcion == "nuevo":
            nombre_grupo = (request.form.get("nombre_grupo") or "").strip().upper()
            grupo_destino = Grupo(
                colegio_id=current_user.colegio_id,
                sede_id=sede.id,
                jornada_id=jornada.id,
                grado=grupo.grado,
                nombre=nombre_grupo,
                capacidad_maxima=grupo.capacidad_maxima,
                director_docente_id=None,
                anio_lectivo=grupo.anio_lectivo,
                activo=True
            )
            db.session.add(grupo_destino)
        else:
            flash("Debe seleccionar una opción.", "warning")
            return redirect(request.url)

        db.session.commit()
        return redirect(url_for("colegio.redistribuir_estudiantes", sede_id=sede.id, jornada_id=jornada.id,
                                grupo_origen_id=grupo.id, grupo_destino_id=grupo_destino.id))

    return render_template("colegio/dividir_grupo.html", sede=sede, jornada=jornada, grupo=grupo,
                           grupos_inactivos=grupos_inactivos, sugerencia=sugerencia)


@colegio_bp.route(
    '/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/<int:grupo_origen_id>/redistribuir/<int:grupo_destino_id>')
@login_required
def redistribuir_estudiantes(sede_id, jornada_id, grupo_origen_id, grupo_destino_id):
    grupo_origen = Grupo.query.get_or_404(grupo_origen_id)
    grupo_destino = Grupo.query.get_or_404(grupo_destino_id)

    estudiantes = Estudiante.query.filter_by(grupo_id=grupo_origen.id, activo=True).order_by(Estudiante.apellido,
                                                                                             Estudiante.nombre).all()
    estudiantes_destino = Estudiante.query.filter_by(grupo_id=grupo_destino.id, activo=True).order_by(
        Estudiante.apellido, Estudiante.nombre).all()

    return render_template("colegio/redistribuir_estudiantes.html", grupo_origen=grupo_origen,
                           grupo_destino=grupo_destino, estudiantes=estudiantes,
                           estudiantes_destino=estudiantes_destino)


# ==========================================================
# DOCENTES
# ==========================================================
@colegio_bp.route("/docentes")
@login_required
@requiere_permiso('secretaria.ver_docentes')
def lista_docentes():
    sede_id = request.args.get("sede_id")
    docentes_query = Docente.query.filter_by(colegio_id=current_user.colegio_id)
    if sede_id:
        docentes_query = docentes_query.filter_by(sede_id=sede_id)
    docentes = docentes_query.order_by(Docente.nombre).all()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()

    layout = "secretaria/secretaria_base.html" if current_user.rol == 'secretaria' else "colegio/colegio_base.html"

    return render_template(
        "colegio/docentes.html",
        docentes=docentes,
        sedes=sedes,
        sede_id=sede_id,
        layout=layout
    )


@colegio_bp.route("/docentes/nuevo", methods=["GET", "POST"])
@login_required
@requiere_permiso(SECRETARIA_CREAR_DOCENTES)
def nuevo_docente():
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()

    if request.method == "POST":
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS DE NOMBRE
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            telefono = request.form.get("telefono", "").strip()
            email = request.form.get("email", "").strip()
            direccion = request.form.get("direccion", "").strip()
            password = request.form.get("password", "").strip()
            sede_id = request.form.get("sede_id")

            # Validaciones
            if not nombre:
                flash("El nombre es obligatorio", "danger")
                return redirect(url_for("colegio.nuevo_docente"))
            if not apellido:
                flash("El apellido es obligatorio", "danger")
                return redirect(url_for("colegio.nuevo_docente"))
            if not email:
                flash("El correo electrónico es obligatorio", "danger")
                return redirect(url_for("colegio.nuevo_docente"))
            if not password or len(password) < 6:
                flash("La contraseña debe tener al menos 6 caracteres", "danger")
                return redirect(url_for("colegio.nuevo_docente"))
            if not sede_id:
                flash("Debe seleccionar una sede", "danger")
                return redirect(url_for("colegio.nuevo_docente"))

            if Usuario.query.filter_by(email=email).first():
                flash("El correo electrónico ya está registrado", "danger")
                return redirect(url_for("colegio.nuevo_docente"))

            # ✅ CREACIÓN DE USUARIO CON 4 CAMPOS
            usuario = Usuario(
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                email=email,
                password_hash=generate_password_hash(password),
                rol='docente',
                colegio_id=current_user.colegio_id,
                sede_id=sede_id,
                is_active=True,
                is_approved=True
            )
            db.session.add(usuario)
            db.session.flush()

            # ✅ CREACIÓN DE DOCENTE CON 4 CAMPOS
            docente = Docente(
                usuario_id=usuario.id,
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                documento=documento if documento else None,
                telefono=telefono if telefono else None,
                email=email if email else None,
                direccion=direccion if direccion else None,
                sede_id=sede_id,
                colegio_id=current_user.colegio_id,
                activo=True
            )
            db.session.add(docente)
            db.session.commit()

            flash(f"Docente '{nombre} {apellido}' registrado correctamente", "success")
            return redirect(url_for("colegio.lista_docentes"))

        except Exception as e:
            db.session.rollback()
            print(f"ERROR AL CREAR DOCENTE: {str(e)}")
            flash(f"Error al registrar docente: {str(e)}", "danger")
            return redirect(url_for("colegio.nuevo_docente"))

    return render_template("docentes/formulario.html", docente=None, titulo="Nuevo Docente", sedes=sedes)

@colegio_bp.route("/docentes/editar/<int:id>", methods=["GET", "POST"])
@login_required
@requiere_permiso(SECRETARIA_EDITAR_DOCENTES)
def editar_docente(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()

    if request.method == "POST":
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            telefono = request.form.get("telefono", "").strip()
            email = request.form.get("email", "").strip()
            direccion = request.form.get("direccion", "").strip()
            sede_id = request.form.get("sede_id")
            activo = (request.form.get("activo") == "on")

            if not nombre:
                flash("El nombre es obligatorio", "danger")
                return redirect(url_for("colegio.editar_docente", id=docente.id))
            if not sede_id:
                flash("Debe seleccionar una sede", "danger")
                return redirect(url_for("colegio.editar_docente", id=docente.id))

            if docente.usuario:
                email_existente = Usuario.query.filter(Usuario.email == email, Usuario.id != docente.usuario_id).first()
                if email_existente:
                    flash("El correo electrónico ya está registrado por otro usuario", "danger")
                    return redirect(url_for("colegio.editar_docente", id=docente.id))

                # ✅ ACTUALIZAR USUARIO CON LOS 4 CAMPOS
                docente.usuario.nombre = nombre
                docente.usuario.segundo_nombre = segundo_nombre
                docente.usuario.apellido = apellido
                docente.usuario.segundo_apellido = segundo_apellido
                docente.usuario.email = email
                docente.usuario.sede_id = sede_id

                if documento and documento != docente.documento:
                    docente.usuario.password_hash = generate_password_hash(documento)
            else:
                usuario = Usuario(
                    nombre=nombre,
                    segundo_nombre=segundo_nombre,
                    apellido=apellido,
                    segundo_apellido=segundo_apellido,
                    email=email,
                    password_hash=generate_password_hash("cambiarmepronto123"),
                    rol='docente',
                    colegio_id=current_user.colegio_id,
                    sede_id=sede_id,
                    is_active=activo,
                    is_approved=True
                )
                db.session.add(usuario)
                db.session.flush()
                docente.usuario_id = usuario.id

            # ✅ ACTUALIZAR DOCENTE CON LOS 4 CAMPOS
            docente.nombre = nombre
            docente.segundo_nombre = segundo_nombre
            docente.apellido = apellido if apellido else None
            docente.segundo_apellido = segundo_apellido
            docente.documento = documento if documento else None
            docente.telefono = telefono if telefono else None
            docente.email = email if email else None
            docente.direccion = direccion if direccion else None
            docente.sede_id = sede_id
            docente.activo = activo

            db.session.commit()
            flash("Docente actualizado correctamente", "success")
            return redirect(url_for("colegio.lista_docentes"))

        except Exception as e:
            db.session.rollback()
            flash(f"Error al actualizar docente: {str(e)}", "danger")
            return redirect(url_for("colegio.editar_docente", id=docente.id))

    return render_template("docentes/formulario.html", docente=docente, titulo="Editar Docente", sedes=sedes)

@colegio_bp.route("/docentes/<int:id>/cambiar-estado")
@login_required
@requiere_permiso(SECRETARIA_EDITAR_DOCENTES)
def cambiar_estado_docente(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        docente.activo = not docente.activo
        if docente.usuario:
            docente.usuario.is_active = docente.activo
        db.session.commit()
        estado = "activado" if docente.activo else "desactivado"
        flash(f"Docente {estado} correctamente", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error: {str(e)}", "danger")
    return redirect(url_for("colegio.lista_docentes"))


@colegio_bp.route("/docentes/<int:id>/cambiar-password", methods=["GET", "POST"])
@login_required
@requiere_permiso(SECRETARIA_EDITAR_DOCENTES)
def cambiar_password_docente(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    if request.method == "POST":
        nueva_password = request.form.get("password", "").strip()
        if not nueva_password or len(nueva_password) < 6:
            flash("La contraseña debe tener al menos 6 caracteres", "danger")
            return redirect(url_for("colegio.cambiar_password_docente", id=docente.id))

        try:
            if docente.usuario:
                docente.usuario.password_hash = generate_password_hash(nueva_password)
            else:
                usuario = Usuario(
                    nombre=docente.nombre,
                    email=docente.email,
                    password_hash=generate_password_hash(nueva_password),
                    rol='docente',
                    colegio_id=current_user.colegio_id,
                    sede_id=docente.sede_id,
                    is_active=docente.activo,
                    is_approved=True
                )
                db.session.add(usuario)
                db.session.flush()
                docente.usuario_id = usuario.id
            db.session.commit()
            flash("Contraseña actualizada correctamente", "success")
            return redirect(url_for("colegio.lista_docentes"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error: {str(e)}", "danger")

    return render_template("docentes/cambiar_password.html", docente=docente)


@colegio_bp.route("/docentes/eliminar/<int:id>", methods=["POST"])
@login_required
@requiere_permiso(SECRETARIA_ELIMINAR_DOCENTES)
def eliminar_docente(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    tiene_permisos = Permiso.query.filter_by(docente_id=id).first()

    try:
        if tiene_permisos:
            docente.activo = False
            if docente.usuario:
                docente.usuario.is_active = False
            db.session.commit()
            flash("Docente desactivado (tiene permisos asociados)", "warning")
        else:
            usuario = docente.usuario
            db.session.delete(docente)
            if usuario:
                db.session.delete(usuario)
            db.session.commit()
            flash("Docente eliminado correctamente", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error: {str(e)}", "danger")
    return redirect(url_for("colegio.lista_docentes"))


# ==========================================================
# PERMISOS
# ==========================================================
@colegio_bp.route("/permisos")
@login_required
@requiere_permiso('secretaria.ver_permisos_docentes')
def lista_permisos():
    permisos = Permiso.query.filter_by(colegio_id=current_user.colegio_id).order_by(Permiso.fecha_inicio.desc()).all()
    hoy = datetime.utcnow().date()
    return render_template("colegio/permisos.html", permisos=permisos, hoy=hoy)


@colegio_bp.route("/docentes/<int:docente_id>/permisos")
@login_required
def permisos_docente(docente_id):
    docente = Docente.query.filter_by(id=docente_id, colegio_id=current_user.colegio_id).first_or_404()
    permisos = Permiso.query.filter_by(docente_id=docente_id, colegio_id=current_user.colegio_id).order_by(
        Permiso.fecha_inicio.desc()).all()
    hoy = datetime.utcnow().date()
    return render_template("colegio/permisos_docente.html", docente=docente, permisos=permisos, hoy=hoy)


@colegio_bp.route("/permisos/nuevo", methods=["GET", "POST"])
@login_required
def nuevo_permiso():
    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    if request.method == "POST":
        permiso = Permiso(
            docente_id=request.form.get("docente_id"),
            fecha_inicio=request.form.get("fecha_inicio"),
            fecha_fin=request.form.get("fecha_fin"),
            tipo=request.form.get("tipo"),
            observacion=request.form.get("observacion"),
            colegio_id=current_user.colegio_id
        )
        db.session.add(permiso)
        db.session.commit()
        flash("Permiso registrado correctamente", "success")
        return redirect(url_for("colegio.lista_permisos"))
    return render_template("colegio/formulario_permiso.html", docentes=docentes)


@colegio_bp.route("/permisos/eliminar/<int:id>", methods=["POST"])
@login_required
def eliminar_permiso(id):
    permiso = Permiso.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    db.session.delete(permiso)
    db.session.commit()
    flash("Permiso eliminado correctamente", "success")
    return redirect(url_for("colegio.lista_permisos"))


@colegio_bp.route("/permisos/autorizar/<int:id>", methods=["POST"])
@login_required
def autorizar_permiso(id):
    permiso = Permiso.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    permiso.estado = 'autorizado'
    db.session.commit()
    flash("Permiso autorizado correctamente", "success")
    return redirect(url_for('colegio.lista_permisos'))


@colegio_bp.route("/permisos/rechazar/<int:id>", methods=["POST"])
@login_required
def rechazar_permiso(id):
    permiso = Permiso.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    permiso.estado = 'rechazado'
    db.session.commit()
    flash("Permiso rechazado", "warning")
    return redirect(url_for('colegio.lista_permisos'))


# ==========================================================
# COORDINADORES
# ==========================================================
@colegio_bp.route('/coordinadores')
@login_required
@requiere_permiso('secretaria.ver_coordinadores')
def lista_coordinadores():
    sede_id = request.args.get('sede_id', type=int)
    consulta = Coordinador.query.filter_by(colegio_id=current_user.colegio_id)
    if sede_id:
        consulta = consulta.filter_by(sede_id=sede_id)
    coordinadores = consulta.all()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id).all()
    return render_template('coordinador/coordinadores.html', coordinadores=coordinadores, sedes=sedes,
                           sede_actual_id=sede_id)


@colegio_bp.route("/nuevo-coordinador", methods=["GET", "POST"])
@login_required
@requiere_permiso(SECRETARIA_CREAR_COORDINADORES)
def nuevo_coordinador():
    if request.method == "POST":
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            telefono = request.form.get("telefono", "").strip()
            direccion = request.form.get("direccion", "").strip()
            sede_id = request.form.get("sede_id")

            if not nombre or not apellido or not documento or not email or not sede_id:
                flash("Complete todos los campos obligatorios correctamente", "danger")
                return redirect(url_for("colegio.nuevo_coordinador"))

            password_hash = generate_password_hash(documento)

            if Usuario.query.filter_by(email=email).first():
                flash("El correo electrónico ya está registrado.", "warning")
                return redirect(url_for("colegio.nuevo_coordinador"))

            # ✅ CREAR USUARIO CON 4 CAMPOS SEPARADOS (NO CONCATENADOS)
            nuevo_usuario = Usuario(
                email=email,
                password_hash=password_hash,
                rol="coordinador",
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                colegio_id=current_user.colegio_id
            )
            db.session.add(nuevo_usuario)
            db.session.flush()

            nuevo_coord = Coordinador(
                usuario_id=nuevo_usuario.id,
                colegio_id=current_user.colegio_id,
                sede_id=int(sede_id),
                cargo="Coordinador Académico",
                documento=documento,
                telefono=telefono if telefono else None,
                direccion=direccion if direccion else None
            )
            db.session.add(nuevo_coord)
            db.session.commit()

            flash(f"✅ Coordinador '{nombre} {apellido}' creado exitosamente.", "success")
            return redirect(url_for("colegio.lista_coordinadores"))

        except Exception as e:
            db.session.rollback()
            flash(f"Error al crear coordinador: {str(e)}", "danger")

    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id).all()
    return render_template("coordinador/formulario_coordinador.html", sedes=sedes)


@colegio_bp.route('/coordinadores/<int:coordinador_id>/editar', methods=['GET', 'POST'])
@login_required
@requiere_permiso(SECRETARIA_EDITAR_COORDINADORES)
def editar_coordinador(coordinador_id):
    coordinador = Coordinador.query.filter_by(id=coordinador_id, colegio_id=current_user.colegio_id).first_or_404()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id).all()

    if request.method == 'POST':
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS
            nombre = request.form.get('nombre', '').strip()
            segundo_nombre = request.form.get('segundo_nombre', '').strip() or None
            apellido = request.form.get('apellido', '').strip()
            segundo_apellido = request.form.get('segundo_apellido', '').strip() or None

            documento = request.form.get('documento', '').strip()
            telefono = request.form.get('telefono', '').strip()
            email = request.form.get('email', '').strip().lower()
            sede_id = request.form.get('sede_id')

            if not nombre or not apellido or not email or not sede_id:
                flash("Campos obligatorios faltantes", "danger")
                return redirect(url_for('colegio.editar_coordinador', coordinador_id=coordinador.id))

            email_existente = Usuario.query.filter(Usuario.email == email, Usuario.id != coordinador.usuario_id).first()
            if email_existente:
                flash('El correo electrónico ya está registrado por otro usuario', 'danger')
                return redirect(url_for('colegio.editar_coordinador', coordinador_id=coordinador.id))

            # ✅ ACTUALIZAR USUARIO CON 4 CAMPOS
            coordinador.usuario.nombre = nombre
            coordinador.usuario.segundo_nombre = segundo_nombre
            coordinador.usuario.apellido = apellido
            coordinador.usuario.segundo_apellido = segundo_apellido
            coordinador.usuario.email = email

            coordinador.documento = documento
            coordinador.telefono = telefono
            coordinador.sede_id = int(sede_id) if sede_id else None

            db.session.commit()
            flash('✅ Coordinador actualizado correctamente', 'success')
            return redirect(url_for('colegio.lista_coordinadores'))

        except Exception as e:
            db.session.rollback()
            flash(f'Error al actualizar: {str(e)}', 'danger')
            return redirect(url_for('colegio.editar_coordinador', coordinador_id=coordinador.id))

    return render_template('coordinador/editar_coordinador.html', coordinador=coordinador, sedes=sedes)

@colegio_bp.route('/coordinadores/<int:coordinador_id>/cambiar-estado')
@login_required
@requiere_permiso(SECRETARIA_EDITAR_COORDINADORES)
def cambiar_estado_coordinador(coordinador_id):
    coordinador = Coordinador.query.filter_by(id=coordinador_id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        usuario = coordinador.usuario
        usuario.is_active = not usuario.is_active
        db.session.commit()
        estado = "activado" if usuario.is_active else "desactivado"
        flash(f'Coordinador {estado} correctamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
    return redirect(url_for('colegio.lista_coordinadores'))


@colegio_bp.route('/coordinadores/<int:coordinador_id>/cambiar-password', methods=['GET', 'POST'])
@login_required
@requiere_permiso(SECRETARIA_EDITAR_COORDINADORES)
def cambiar_password_coordinador(coordinador_id):
    coordinador = Coordinador.query.filter_by(id=coordinador_id, colegio_id=current_user.colegio_id).first_or_404()
    if request.method == 'POST':
        nueva_password = request.form.get('password', '').strip()
        if not nueva_password or len(nueva_password) < 6:
            flash('La contraseña debe tener al menos 6 caracteres', 'danger')
            return redirect(url_for('colegio.cambiar_password_coordinador', coordinador_id=coordinador.id))
        try:
            coordinador.usuario.password_hash = generate_password_hash(nueva_password)
            db.session.commit()
            flash('Contraseña actualizada correctamente', 'success')
            return redirect(url_for('colegio.lista_coordinadores'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')
    return render_template('coordinador/cambiar_password.html', coordinador=coordinador)


@colegio_bp.route('/coordinadores/<int:coordinador_id>/eliminar')
@login_required
@requiere_permiso(SECRETARIA_ELIMINAR_COORDINADORES)
def eliminar_coordinador(coordinador_id):
    coordinador = Coordinador.query.filter_by(id=coordinador_id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        usuario = coordinador.usuario
        db.session.delete(coordinador)
        if usuario:
            db.session.delete(usuario)
        db.session.commit()
        flash('Coordinador eliminado correctamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al eliminar coordinador: {str(e)}', 'danger')
    return redirect(url_for('colegio.lista_coordinadores'))


# ==========================================================
# CONFIGURACIÓN DISCIPLINARIA Y ESCALAMIENTO
# ==========================================================
@colegio_bp.route('/configuracion/disciplina')
@login_required
def configuracion_disciplina():
    if not current_user.es_admin_colegio:
        abort(403)
    from app.models.configuracion_disciplinaria import ConfiguracionDisciplinaria
    config = ConfiguracionDisciplinaria.query.filter_by(colegio_id=current_user.colegio_id).first()
    if not config:
        config = ConfiguracionDisciplinaria(
            dias_prescripcion=30,
            max_tipo1=3,
            max_tipo2=3,
            colegio_id=current_user.colegio_id
        )
        db.session.add(config)
        db.session.commit()
    return render_template('colegio/configuracion_disciplina.html', config=config)


@colegio_bp.route('/configuracion/disciplina/guardar', methods=['POST'])
@login_required
def guardar_configuracion_disciplina():
    if not current_user.es_admin_colegio:
        abort(403)
    from app.models.configuracion_disciplinaria import ConfiguracionDisciplinaria
    config = ConfiguracionDisciplinaria.query.filter_by(colegio_id=current_user.colegio_id).first()
    if not config:
        flash('No se encontró la configuración disciplinaria del colegio.', 'warning')
        return redirect(url_for('colegio.configuracion_disciplina'))
    try:
        config.dias_prescripcion = request.form.get('dias_prescripcion', type=int)
        config.max_tipo1 = request.form.get('max_tipo1', type=int)
        config.max_tipo2 = request.form.get('max_tipo2', type=int)
        config.citar_conversion_tipo1_tipo2 = bool(request.form.get('citar_conversion_tipo1_tipo2'))
        config.citar_tipo2 = bool(request.form.get('citar_tipo2'))
        config.citar_tipo3 = bool(request.form.get('citar_tipo3'))
        config.max_llegadas_tarde = request.form.get('max_llegadas_tarde', type=int) or 3
        # Columna real en BD es integer: guardar 1/0 (no boolean).
        config.citar_llegada_tarde_umbral = 1 if request.form.get('citar_llegada_tarde_umbral') else 0
        config.citar_cada_llegada_tarde = bool(request.form.get('citar_cada_llegada_tarde'))
        db.session.commit()
        flash('Configuración guardada correctamente', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error al guardar la configuración disciplinaria: {str(e)}', 'danger')
    return redirect(url_for('colegio.configuracion_disciplina'))


@colegio_bp.route('/configuracion/escalamiento')
@login_required
def configuracion_escalamiento():
    if not current_user.es_admin_colegio:
        abort(403)
    from app.models.configuracion_escalamiento import ConfiguracionEscalamiento
    configuraciones = ConfiguracionEscalamiento.query.filter_by(colegio_id=current_user.colegio_id).all()
    return render_template('colegio/configuracion_escalamiento.html', configuraciones=configuraciones)


@colegio_bp.route('/configuracion/escalamiento/guardar', methods=['POST'])
@login_required
def guardar_configuracion_escalamiento():
    if not current_user.es_admin_colegio:
        abort(403)
    from app.models.configuracion_escalamiento import ConfiguracionEscalamiento
    config = ConfiguracionEscalamiento.query.filter_by(
        colegio_id=current_user.colegio_id,
        tipo_origen=request.form.get('tipo_origen')
    ).order_by(ConfiguracionEscalamiento.id.desc()).first()
    if config:
        config.cantidad = request.form.get('cantidad', type=int)
        config.tipo_destino = request.form.get('tipo_destino')
        config.generar_citacion = bool(request.form.get('generar_citacion'))
    else:
        config = ConfiguracionEscalamiento(tipo_origen=request.form.get('tipo_origen'),
                                           cantidad=request.form.get('cantidad', type=int),
                                           tipo_destino=request.form.get('tipo_destino'),
                                           generar_citacion=bool(request.form.get('generar_citacion')),
                                           colegio_id=current_user.colegio_id)
        db.session.add(config)
    db.session.commit()
    flash('Configuración de escalamiento guardada correctamente', 'success')
    return redirect(url_for('colegio.configuracion_escalamiento'))


# ==========================================================
# ESTUDIANTES Y ACUDIENTES
# ==========================================================
@colegio_bp.route("/estudiantes")
@login_required
@requiere_permiso('secretaria.ver_estudiantes')
def lista_estudiantes():
    return redirect(url_for('estudiante.listar'))


@colegio_bp.route("/acudientes")
@login_required
@requiere_permiso_o_roles('secretaria.ver_acudientes', ('coordinador',))
def lista_acudientes():
    from app.models.acudiente import Acudiente
    acudientes = Acudiente.query.filter_by(colegio_id=current_user.colegio_id).order_by(Acudiente.nombre).all()

    layout = "secretaria/secretaria_base.html" if current_user.rol == 'secretaria' else "colegio/colegio_base.html"

    return render_template(
        "acudientes/acudientes.html",
        acudientes=acudientes,
        layout=layout
    )


@colegio_bp.route("/acudientes/nuevo", methods=["GET", "POST"])
@login_required
@requiere_permiso_o_roles('secretaria.crear_acudientes', ('coordinador',))
def nuevo_acudiente():
    from app.models.acudiente import Acudiente

    if request.method == "POST":
        try:
            # ✅ CAPTURA SEGURA DE LOS 4 CAMPOS
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            telefono = request.form.get("telefono", "").strip()
            direccion = request.form.get("direccion", "").strip()
            parentesco = request.form.get("parentesco", "").strip()
            password = request.form.get("password", "").strip()

            # Validaciones básicas
            if not nombre or not apellido or not email or not password:
                flash("Nombre, Apellido, Email y Contraseña son obligatorios", "danger")
                return redirect(url_for("colegio.nuevo_acudiente"))

            if len(password) < 6:
                flash("La contraseña debe tener al menos 6 caracteres", "danger")
                return redirect(url_for("colegio.nuevo_acudiente"))

            if Usuario.query.filter_by(email=email).first():
                flash("El correo electrónico ya está registrado", "danger")
                return redirect(url_for("colegio.nuevo_acudiente"))

            # ✅ CREAR USUARIO CON LOS 4 CAMPOS
            usuario = Usuario(
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                email=email,
                password_hash=generate_password_hash(password),
                rol='acudiente',
                colegio_id=current_user.colegio_id,
                is_active=True,
                is_approved=True
            )
            db.session.add(usuario)
            db.session.flush()

            # ✅ CREAR ACUDIENTE CON LOS 4 CAMPOS
            acudiente = Acudiente(
                usuario_id=usuario.id,
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                documento=documento,
                email=email,
                telefono=telefono,
                direccion=direccion,
                parentesco=parentesco,
                colegio_id=current_user.colegio_id
            )
            db.session.add(acudiente)
            db.session.commit()

            flash(f"✅ Acudiente '{nombre} {apellido}' registrado correctamente", "success")
            return redirect(url_for("colegio.lista_acudientes"))

        except Exception as e:
            db.session.rollback()
            print(f"❌ ERROR AL REGISTRAR ACUDIENTE: {str(e)}")
            flash(f"Error al registrar acudiente: {str(e)}", "danger")
            return redirect(url_for("colegio.nuevo_acudiente"))

    return render_template(
        "acudientes/formulario_acudiente.html",
        acudiente=None,
        titulo="Nuevo Acudiente"
    )


@colegio_bp.route("/acudientes/editar/<int:id>", methods=["GET", "POST"])
@login_required
@requiere_permiso_o_roles('secretaria.editar_acudientes', ('coordinador',))
def editar_acudiente(id):
    from app.models.acudiente import Acudiente

    acudiente = Acudiente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()

    if request.method == "POST":
        try:
            # ✅ CAPTURA SEGURA DE LOS 4 CAMPOS
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            telefono = request.form.get("telefono", "").strip()
            direccion = request.form.get("direccion", "").strip()
            parentesco = request.form.get("parentesco", "").strip()

            # Validaciones básicas
            if not nombre or not apellido or not email:
                flash("Nombre, Apellido y Email son obligatorios", "danger")
                return redirect(url_for("colegio.editar_acudiente", id=id))

            # Verificar duplicados excluyendo al actual
            if Usuario.query.filter(Usuario.email == email, Usuario.id != acudiente.usuario_id).first():
                flash("El correo electrónico ya está registrado por otro usuario", "danger")
                return redirect(url_for("colegio.editar_acudiente", id=id))

            # ✅ ACTUALIZAR MODELO ACUDIENTE
            acudiente.nombre = nombre
            acudiente.segundo_nombre = segundo_nombre
            acudiente.apellido = apellido
            acudiente.segundo_apellido = segundo_apellido
            acudiente.documento = documento
            acudiente.email = email
            acudiente.telefono = telefono
            acudiente.direccion = direccion
            acudiente.parentesco = parentesco

            # ✅ SINCRONIZAR CON USUARIO ASOCIADO
            if acudiente.usuario:
                u = acudiente.usuario
                u.nombre = nombre
                u.segundo_nombre = segundo_nombre
                u.apellido = apellido
                u.segundo_apellido = segundo_apellido
                u.email = email

            db.session.commit()

            flash(f"✅ Acudiente '{nombre} {apellido}' actualizado correctamente", "success")
            return redirect(url_for("colegio.lista_acudientes"))

        except Exception as e:
            db.session.rollback()
            print(f"❌ ERROR AL EDITAR ACUDIENTE: {str(e)}")
            flash(f"Error al actualizar acudiente: {str(e)}", "danger")
            return redirect(url_for("colegio.editar_acudiente", id=id))

    return render_template(
        "acudientes/formulario_acudiente.html",
        acudiente=acudiente,
        titulo="Editar Acudiente"
    )



@colegio_bp.route("/acudientes/<int:id>/eliminar", methods=["POST"])
@login_required
@requiere_permiso_o_roles('secretaria.eliminar_acudientes', ('coordinador',))
def eliminar_acudiente(id):
    from app.models.acudiente import Acudiente
    acudiente = Acudiente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        usuario = acudiente.usuario
        db.session.delete(acudiente)
        if usuario:
            db.session.delete(usuario)
        db.session.commit()
        flash("Acudiente eliminado correctamente", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error: {str(e)}", "danger")
    return redirect(url_for("colegio.lista_acudientes"))


# ==========================================================
# MÓDULOS EN CONSTRUCCIÓN
# ==========================================================
@colegio_bp.route("/observador")
@login_required
def observador():
    flash("El módulo del Observador del Alumno está en construcción.", "info")
    return redirect(
        url_for('secretaria.dashboard') if current_user.rol == 'secretaria' else url_for('colegio.dashboard'))


def _resolver_acudiente_citacion(citacion):
    acudiente = getattr(citacion, 'acudiente', None)
    if acudiente:
        return acudiente
    est = getattr(citacion, 'estudiante', None)
    if not est:
        return None
    if est.acudiente_principal:
        return est.acudiente_principal
    rel = EstudianteAcudiente.query.filter_by(estudiante_id=est.id).order_by(EstudianteAcudiente.id.asc()).first()
    if rel:
        return Acudiente.query.get(rel.acudiente_id)
    return None


def _nombre_acudiente(acudiente):
    if not acudiente:
        return ""
    nombre = getattr(acudiente, "nombre_completo", None)
    if nombre:
        return nombre
    partes = [getattr(acudiente, "nombre", ""), getattr(acudiente, "apellido", "")]
    return " ".join([p for p in partes if p]).strip()


def _grado_estudiante(estudiante):
    if not estudiante:
        return "Sin Grado"
    grupo_obj = getattr(estudiante, 'grupo_rel', None)
    if not grupo_obj and getattr(estudiante, 'grupo_id', None):
        grupo_obj = Grupo.query.get(estudiante.grupo_id)
    if grupo_obj:
        partes = [getattr(grupo_obj, 'grado', None), getattr(grupo_obj, 'nombre', None)]
        return " ".join([p for p in partes if p]).strip() or "Sin Grado"
    return getattr(estudiante, 'grado', None) or "Sin Grado"


def _descripcion_citacion_default(citacion):
    base = "Se requiere en la institución para atender situación de orden disciplinario presentado por su acudido."
    novedad = getattr(citacion, 'novedad', None)
    if not novedad:
        return base
    tipo = novedad.tipo_novedad.value if getattr(novedad, 'tipo_novedad', None) else ''
    gravedad = novedad.gravedad.value if getattr(novedad, 'gravedad', None) else ''
    fecha = novedad.fecha.strftime('%d/%m/%Y') if getattr(novedad, 'fecha', None) else ''
    soporte = "Soporte: "
    partes = [p for p in [tipo, f"({gravedad})" if gravedad else '', f"del {fecha}" if fecha else ''] if p]
    soporte += " ".join(partes) if partes else f"Novedad #{novedad.id}"
    informe = (novedad.informe or '').strip().replace('\r', '')
    if informe:
        # extraer situación breve si viene en formato del observador
        marker = "SITUACIÓN:"
        lower = informe.lower()
        idx = lower.find(marker.lower())
        if idx != -1:
            resto = informe[idx + len(marker):].strip()
            for corte in ["VERSIÓN DEL ESTUDIANTE:", "VERSION DEL ESTUDIANTE:", "ACCIONES PEDAGÓGICAS:", "ACCIONES:"]:
                cidx = resto.lower().find(corte.lower())
                if cidx != -1:
                    resto = resto[:cidx]
            informe = resto.strip()
        informe = " ".join(informe.split())
        if len(informe) > 280:
            informe = informe[:277].rstrip() + "..."
        soporte += f". Situación: {informe}"
    return base + "\n\n" + soporte



def _parsear_informe_novedad(informe_texto: str) -> dict:
    import unicodedata
    texto_orig = unicodedata.normalize('NFC', (informe_texto or '').replace('\r\n', '\n').replace('\r', '\n'))
    texto_lower = texto_orig.lower()
    def buscar(marcador, cortes):
        i = texto_lower.find(marcador.lower())
        if i == -1:
            return ""
        start = i + len(marcador)
        endp = len(texto_orig)
        for c in cortes:
            j = texto_lower.find(c.lower(), i + 1)
            if j != -1 and j < endp:
                endp = j
        return re.sub(r'\n\s*\n', '\n', texto_orig[start:endp]).strip()
    cortes = ["CEL:", "ARTÍCULO MANUAL:", "SITUACIÓN:", "VERSIÓN DEL ESTUDIANTE:", "VERSION DEL ESTUDIANTE:", "DESCARGO:", "ACCIONES PEDAGÓGICAS:", "ACCIONES:"]
    cel = buscar("CEL:", cortes)
    articulo = buscar("ARTÍCULO MANUAL:", cortes)
    situacion = buscar("SITUACIÓN:", cortes)
    version = buscar("VERSIÓN DEL ESTUDIANTE:", cortes) or buscar("VERSION DEL ESTUDIANTE:", cortes) or buscar("DESCARGO:", cortes)
    acciones = buscar("ACCIONES PEDAGÓGICAS:", cortes) or buscar("ACCIONES:", cortes)
    if not any([cel, articulo, situacion, version, acciones]) and texto_orig.strip():
        situacion = texto_orig.strip()
    return {"cel": cel, "articulo": articulo, "situacion": situacion, "version_estudiante": version, "acciones": acciones}


def _reconstruir_informe_novedad(*, cel: str, articulo: str, situacion: str, version_estudiante: str, acciones: str) -> str:
    return (
        f"CEL: {cel}\n"
        f"ARTÍCULO MANUAL: {articulo}\n\n"
        f"SITUACIÓN:\n{situacion}\n\n"
        f"VERSIÓN DEL ESTUDIANTE:\n{version_estudiante}\n\n"
        f"ACCIONES PEDAGÓGICAS:\n{acciones}"
    ).strip()


def _puede_gestionar_novedad(usuario, novedad) -> bool:
    # Regla estricta: SOLO el autor de la observación puede editar/anular.
    # Ningún otro rol/usuario (incluido coordinador/admin/superadmin/otro docente) puede gestionarla.
    if not usuario or not novedad or not novedad.estudiante:
        return False
    if novedad.estudiante.colegio_id != getattr(usuario, 'colegio_id', None):
        return False
    return novedad.registrada_por == getattr(usuario, 'id', None)


def _usuario_nombre(usuario) -> str:
    if not usuario:
        return 'Sistema'
    return getattr(usuario, 'nombre_completo', None) or getattr(usuario, 'nombre', None) or getattr(usuario, 'email', 'Usuario')

def _parse_citacion_form_payload(citacion):
    raw = (citacion.observaciones or "").strip() if citacion else ""
    if not raw.startswith("FORMATO_CITACION_JSON:"):
        return None
    try:
        return json.loads(raw.split(":", 1)[1])
    except Exception:
        return None


def _guardar_citacion_form_payload(citacion, payload):
    citacion.observaciones = "FORMATO_CITACION_JSON:" + json.dumps(payload, ensure_ascii=False)


def _dia_semana_es(dt):
    dias = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
    if not dt:
        return ''
    try:
        return dias[dt.weekday()]
    except Exception:
        return ''


def _limpiar_texto_firma(valor, max_len=120):
    texto = (valor or '').replace('\r', ' ').replace('\n', ' ').strip()
    texto = ' '.join(texto.split())
    if not texto:
        return ''
    # Evitar guardar placeholders/genéricos como valor real
    genericos = {
        'nombre de quien cita',
        'nombre quien cita',
        'firma del acudiente',
        'firma del estudiante',
        'firma de quien cita',
        'firma de quien cita / rectoría-coordinación',
        'firma de quien cita / rectoria-coordinacion',
        'rectoría-coordinación',
        'rectoria-coordinacion',
    }
    if texto.strip().lower() in genericos:
        return ''
    return texto[:max_len]


def _nombre_usuario_persona(usuario):
    # Nombre limpio de persona (sin usar email/sistema como firma).
    if not usuario:
        return ''
    partes = [
        getattr(usuario, 'nombre', None),
        getattr(usuario, 'segundo_nombre', None),
        getattr(usuario, 'apellido', None),
        getattr(usuario, 'segundo_apellido', None),
    ]
    nombre = ' '.join([str(p).strip() for p in partes if p and str(p).strip()]).strip()
    if not nombre:
        # fallback conservador: nombre_completo solo si parece nombre real
        nombre = str(getattr(usuario, 'nombre_completo', '') or '').strip()
    nombre = _limpiar_texto_firma(nombre, max_len=120)
    if not nombre or nombre.lower() in {'sistema', 'usuario'}:
        return ''
    # Evitar emails como "firma"
    if '@' in nombre:
        return ''
    return nombre


def _nombre_quien_cita(citacion):
    # 1) Usuario que registró la citación
    nombre = _nombre_usuario_persona(getattr(citacion, 'registrado_por_usuario', None))
    if nombre:
        return nombre

    # 2) Fallback: usuario que registró la novedad origen
    novedad = getattr(citacion, 'novedad', None)
    usuario_nov = getattr(novedad, 'usuario_registro', None) if novedad else None
    nombre = _nombre_usuario_persona(usuario_nov)
    if nombre:
        return nombre

    # 3) Último fallback: buscar usuario por registrado_por (si relación no vino cargada)
    try:
        reg_id = getattr(citacion, 'registrado_por', None)
        if reg_id:
            usuario = Usuario.query.get(reg_id)
            nombre = _nombre_usuario_persona(usuario)
            if nombre:
                return nombre
    except Exception:
        pass

    # No inventar; dejar vacío para firma manual.
    return ''


def _parse_fecha_date_raw(value):
    # Parse fecha (YYYY-MM-DD / DD/MM/YYYY) o datetime-local para compatibilidad.
    raw = (value or '').strip()
    if not raw:
        return None
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d', '%d/%m/%Y %H:%M', '%d/%m/%Y'):
        try:
            return datetime.strptime(raw, fmt)
        except Exception:
            continue
    return None


def _extraer_campos_formato_citacion(form):
    codigo = (form.get('codigo') or 'GC-PC-F02').strip()
    fecha_emision_raw = (form.get('fecha_emision') or '').strip()
    fecha_cita_raw = (form.get('fecha_cita') or '').strip()
    dia_citacion_fecha_raw = (form.get('dia_citacion_fecha') or '').strip()
    dia_citacion = (form.get('dia_citacion') or '').strip()
    estudiante_nombre = _limpiar_texto_firma(form.get('estudiante_nombre'), max_len=180)
    grado_nombre = _limpiar_texto_firma(form.get('grado_nombre'), max_len=80)
    acudiente_nombre = _limpiar_texto_firma(form.get('acudiente_nombre'), max_len=180)
    descripcion = (form.get('descripcion') or '').strip()
    quien_cita_nombre = _limpiar_texto_firma(form.get('quien_cita_nombre'), max_len=120)

    fecha_emision = fecha_emision_raw
    try:
        if fecha_emision_raw:
            fecha_emision = datetime.strptime(fecha_emision_raw, '%Y-%m-%d').strftime('%d/%m/%Y')
    except Exception:
        pass
    fecha_cita = fecha_cita_raw
    fecha_cita_dt = None
    try:
        if fecha_cita_raw:
            fecha_cita_dt = datetime.strptime(fecha_cita_raw, '%Y-%m-%dT%H:%M')
            fecha_cita = fecha_cita_dt.strftime('%d/%m/%Y %H:%M')
    except Exception:
        pass

    # Día de citación: prioridad al selector de calendario (type=date)
    dia_citacion_dt = _parse_fecha_date_raw(dia_citacion_fecha_raw)
    if dia_citacion_dt:
        dia_citacion = _dia_semana_es(dia_citacion_dt)
        if not dia_citacion_fecha_raw or len(dia_citacion_fecha_raw) != 10:
            dia_citacion_fecha_raw = dia_citacion_dt.strftime('%Y-%m-%d')
    else:
        # compatibilidad con valor anterior (texto "Lunes" etc.)
        if not dia_citacion_fecha_raw and fecha_cita_dt:
            dia_citacion_fecha_raw = fecha_cita_dt.strftime('%Y-%m-%d')
            dia_citacion_dt = fecha_cita_dt
        if not dia_citacion and fecha_cita_dt:
            dia_citacion = _dia_semana_es(fecha_cita_dt)

    return {
        "codigo": codigo,
        "fecha_emision_raw": fecha_emision_raw,
        "fecha_emision": fecha_emision,
        "fecha_cita_raw": fecha_cita_raw,
        "fecha_cita": fecha_cita,
        "fecha_cita_dt": fecha_cita_dt,
        "dia_citacion_fecha_raw": dia_citacion_fecha_raw,
        "dia_citacion": dia_citacion,
        "dia_citacion_dt": dia_citacion_dt,
        "estudiante_nombre": estudiante_nombre,
        "grado_nombre": grado_nombre,
        "acudiente_nombre": acudiente_nombre,
        "descripcion": descripcion,
        "quien_cita_nombre": quien_cita_nombre,
    }


def _docente_relacionado_con_estudiante(docente, estudiante) -> bool:
    """Vínculo real docente-estudiante: asignación activa en grupo_materias para el grupo del estudiante,
    o director de grupo (si aplica)."""
    if not docente or not estudiante:
        return False
    grupo_id = getattr(estudiante, 'grupo_id', None)
    if grupo_id:
        gm = GrupoMateria.query.filter_by(
            docente_id=docente.id,
            grupo_id=grupo_id,
            activo=True
        ).first()
        if gm:
            return True
        # fallback: relación por grupo aunque esté inactiva (histórico de asignación real)
        gm_any = GrupoMateria.query.filter_by(
            docente_id=docente.id,
            grupo_id=grupo_id
        ).first()
        if gm_any:
            return True
    # director de grupo
    try:
        from app.models.grupo import Grupo
        if grupo_id:
            g = Grupo.query.get(grupo_id)
            if g and getattr(g, 'director_docente_id', None) == docente.id:
                return True
    except Exception:
        pass
    return False


def _docente_puede_ver_citacion(docente, citacion, estudiante) -> bool:
    """GET formato: docente mismo colegio y con vínculo real al estudiante/citación.
    Vínculo real: autor citación/novedad, o asignación docente-grupo (grupo_materias) sobre el grupo del estudiante,
    o docente activo del mismo colegio (relación institucional en el módulo de observador del colegio).
    """
    if not citacion or not estudiante:
        return False
    if estudiante.colegio_id != getattr(current_user, 'colegio_id', None):
        return False
    es_autor = (citacion.registrado_por == current_user.id)
    es_autor_novedad = bool(getattr(citacion, 'novedad', None) and citacion.novedad.registrada_por == current_user.id)
    if es_autor or es_autor_novedad:
        return True
    if not docente:
        return False
    if estudiante.colegio_id != docente.colegio_id:
        return False
    # Vínculo real por asignación/grupo
    if _docente_relacionado_con_estudiante(docente, estudiante):
        return True
    # Docente del mismo colegio (acceso de lectura institucional; edición/despacho se bloquea aparte)
    if docente.colegio_id == estudiante.colegio_id:
        return True
    return False


def _docente_puede_gestionar_citacion(docente, citacion, estudiante) -> bool:
    # Solo el docente autor/generador (citación o novedad origen) puede editar/despachar.
    # Docentes relacionados solo pueden ver.
    if not citacion or not estudiante:
        return False
    if estudiante.colegio_id != getattr(current_user, 'colegio_id', None):
        return False
    es_autor = (citacion.registrado_por == current_user.id)
    es_autor_novedad = bool(getattr(citacion, 'novedad', None) and citacion.novedad.registrada_por == current_user.id)
    return bool(es_autor or es_autor_novedad)


def _contexto_formato_citacion(citacion, layout, pdf_endpoint, volver_url, modo_docente=False, enviar_impresion_endpoint=None, despachar_endpoint=None, solo_lectura=False):
    estudiante = citacion.estudiante
    acudiente = _resolver_acudiente_citacion(citacion)
    payload = _parse_citacion_form_payload(citacion) or {}

    fecha_emision_default = payload.get('fecha_emision_raw') or (citacion.fecha_creacion.date() if citacion.fecha_creacion else datetime.utcnow().date()).strftime('%Y-%m-%d')
    fecha_cita_dt = citacion.fecha_citacion or datetime.utcnow()
    fecha_cita_default = payload.get('fecha_cita_raw') or fecha_cita_dt.strftime('%Y-%m-%dT%H:%M')

    dia_citacion_fecha_default = (payload.get('dia_citacion_fecha_raw') or '').strip()
    dia_citacion_dt = _parse_fecha_date_raw(dia_citacion_fecha_default)
    if not dia_citacion_dt:
        # compatibilidad: usar fecha de cita
        base_dt = None
        try:
            base_dt = datetime.strptime(fecha_cita_default, '%Y-%m-%dT%H:%M') if fecha_cita_default else None
        except Exception:
            base_dt = citacion.fecha_citacion or fecha_cita_dt
        if base_dt:
            dia_citacion_fecha_default = base_dt.strftime('%Y-%m-%dT%H:%M')
            dia_citacion_dt = base_dt
    else:
        # normalizar al formato datetime-local cuando venga con hora
        try:
            dia_citacion_fecha_default = dia_citacion_dt.strftime('%Y-%m-%dT%H:%M')
        except Exception:
            pass

    dia_citacion_texto_default = (payload.get('dia_citacion') or '').strip() or _dia_semana_es(dia_citacion_dt or citacion.fecha_citacion or fecha_cita_dt)
    acudiente_nombre_default = _limpiar_texto_firma(payload.get('acudiente_nombre')) or _limpiar_texto_firma(_nombre_acudiente(acudiente))
    estudiante_nombre_default = _limpiar_texto_firma(payload.get('estudiante_nombre')) or _limpiar_texto_firma(
        f"{estudiante.apellido}, {estudiante.nombre} {getattr(estudiante,'segundo_nombre','') or ''}".strip() if estudiante else ""
    )
    # No arrastrar texto residual viejo en firmas: solo nombre limpio o autor de la citación.
    quien_cita_default = _limpiar_texto_firma(payload.get('quien_cita_nombre')) or _nombre_quien_cita(citacion)

    return {
        "citacion": citacion,
        "colegio": estudiante.colegio if estudiante else None,
        "layout": layout,
        "pdf_endpoint": pdf_endpoint,
        "volver_url": volver_url,
        "codigo_default": payload.get('codigo') or "GC-PC-F02",
        "fecha_emision_default": fecha_emision_default,
        "fecha_cita_default": fecha_cita_default,
        "dia_citacion_default": dia_citacion_texto_default,
        "dia_citacion_fecha_default": dia_citacion_fecha_default,
        "dia_citacion_texto_default": dia_citacion_texto_default,
        "estudiante_nombre": estudiante_nombre_default,
        "grado_nombre": payload.get('grado_nombre') or _grado_estudiante(estudiante),
        "acudiente_nombre": acudiente_nombre_default,
        "descripcion_default": payload.get('descripcion') or _descripcion_citacion_default(citacion),
        "quien_cita_nombre_default": quien_cita_default,
        "firma_acudiente_nombre": acudiente_nombre_default,
        "firma_estudiante_nombre": estudiante_nombre_default,
        "firma_quien_cita_nombre": quien_cita_default,
        "modo_docente": modo_docente,
        "enviar_impresion_endpoint": enviar_impresion_endpoint,
        "despachar_endpoint": despachar_endpoint,
        "solo_lectura": solo_lectura,
    }


@colegio_bp.route("/citaciones")
@login_required
def citaciones():
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador', 'secretaria']:
        abort(403)
    consulta = CitacionAcudiente.query.options(
        joinedload(CitacionAcudiente.estudiante).joinedload(Estudiante.grupo_rel),
        joinedload(CitacionAcudiente.acudiente)
    ).join(Estudiante, CitacionAcudiente.estudiante_id == Estudiante.id).filter(
        Estudiante.colegio_id == current_user.colegio_id
    )
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador':
        consulta = consulta.filter(Estudiante.sede_id == sede_id)
    citaciones = consulta.order_by(CitacionAcudiente.fecha_creacion.desc().nullslast(), CitacionAcudiente.id.desc()).all()

    agrupadas = {}
    for c in citaciones:
        est = c.estudiante
        est_id = est.id if est else f"sin-{c.id}"
        if est_id not in agrupadas:
            grupo_obj = getattr(est, 'grupo_rel', None) if est else None
            grado = f"{grupo_obj.grado}{grupo_obj.nombre}" if grupo_obj else (getattr(est, 'grado', None) or 'Sin grado')
            sede_nombre = est.sede.nombre if est and getattr(est, 'sede', None) else ''
            agrupadas[est_id] = {
                'estudiante': est,
                'grado': grado,
                'sede': sede_nombre,
                'citaciones': [],
                'pendientes': 0,
            }
        agrupadas[est_id]['citaciones'].append(c)
        if (c.estado or 'PENDIENTE').upper() == 'PENDIENTE':
            agrupadas[est_id]['pendientes'] += 1

    lista_agrupada = list(agrupadas.values())
    if current_user.rol == 'coordinador':
        layout = "coordinador/coordinador_base.html"
    elif current_user.rol == 'secretaria':
        layout = "secretaria/secretaria_base.html"
    else:
        layout = "colegio/colegio_base.html"
    return render_template(
        "citaciones/lista_citaciones.html",
        citaciones_agrupadas=lista_agrupada,
        total_citaciones=len(citaciones),
        layout=layout
    )


@colegio_bp.route("/citaciones/<int:citacion_id>/formato")
@login_required
def formato_citacion(citacion_id):
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador', 'secretaria', 'docente']:
        abort(403)
    citacion = CitacionAcudiente.query.get_or_404(citacion_id)
    estudiante = citacion.estudiante
    if not estudiante or estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and estudiante.sede_id != sede_id:
        abort(403)

    # Docente: puede VER si es del mismo colegio y está relacionado con el estudiante
    # (autor de citación/novedad o docente del grupo activo del estudiante). Solo autor puede editar/despachar.
    if current_user.rol == 'docente':
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
        if not docente or not _docente_puede_ver_citacion(docente, citacion, estudiante):
            abort(403)
        puede_gestionar = _docente_puede_gestionar_citacion(docente, citacion, estudiante)
        layout = "docentes/docente_base.html"
        volver_url = url_for('docente.citaciones')
        ctx = _contexto_formato_citacion(
            citacion,
            layout,
            'colegio.citacion_pdf',
            volver_url,
            modo_docente=True,
            enviar_impresion_endpoint='colegio.enviar_citacion_impresion' if puede_gestionar else None,
            despachar_endpoint='colegio.enviar_citacion_impresion' if puede_gestionar else None,
            solo_lectura=not puede_gestionar,
        )
        ctx['docente'] = docente
        ctx['puede_gestionar_citacion'] = puede_gestionar
        return render_template("citaciones/formato_citacion.html", **ctx)

    if current_user.rol == 'coordinador':
        layout = "coordinador/coordinador_base.html"
        volver_url = url_for('colegio.citaciones')
    elif current_user.rol == 'secretaria':
        layout = "secretaria/secretaria_base.html"
        volver_url = url_for('colegio.citaciones')
    else:
        layout = "colegio/colegio_base.html"
        volver_url = url_for('colegio.citaciones')
    ctx = _contexto_formato_citacion(
        citacion,
        layout,
        'colegio.citacion_pdf',
        volver_url,
        modo_docente=False,
        enviar_impresion_endpoint='colegio.enviar_citacion_impresion',
        despachar_endpoint='colegio.enviar_citacion_impresion',
    )
    return render_template("citaciones/formato_citacion.html", **ctx)


def _crear_alerta_impresion_citacion(citacion, estudiante):
    existente = Alerta.query.filter(
        Alerta.estudiante_id == estudiante.id,
        Alerta.tipo == 'IMPRESION_CITACION',
        Alerta.atendida == False,
        Alerta.descripcion.ilike(f"%ID_CITACION:{citacion.id}%")
    ).first()
    if existente:
        return existente, False

    descripcion_alerta = (
        f"ID_CITACION:{citacion.id} | "
        f"Imprimir citación de: {estudiante.apellido}, {estudiante.nombre} | "
        f"Fecha cita: {citacion.fecha_citacion.strftime('%d/%m/%Y %H:%M') if citacion.fecha_citacion else 'Sin fecha'} | "
        f"Origen: {citacion.tipo_origen or 'MANUAL'}"
    )
    alerta = Alerta(
        estudiante_id=estudiante.id,
        tipo="IMPRESION_CITACION",
        descripcion=descripcion_alerta,
        activa=True,
        atendida=False
    )
    db.session.add(alerta)
    return alerta, True


def _aplicar_payload_citacion_desde_form(citacion, form):
    campos = _extraer_campos_formato_citacion(form)
    if campos.get("fecha_cita_dt"):
        citacion.fecha_citacion = campos["fecha_cita_dt"]
    # Guardar siempre payload editable (incluye día y firma de quien cita) sin cambiar esquema.
    _guardar_citacion_form_payload(citacion, {
        "codigo": campos["codigo"],
        "fecha_emision_raw": campos["fecha_emision_raw"],
        "fecha_cita_raw": campos["fecha_cita_raw"],
        "dia_citacion_fecha_raw": campos.get("dia_citacion_fecha_raw", ""),
        "dia_citacion": campos.get("dia_citacion", ""),
        "estudiante_nombre": campos["estudiante_nombre"],
        "grado_nombre": campos["grado_nombre"],
        "acudiente_nombre": campos["acudiente_nombre"],
        "descripcion": campos["descripcion"],
        "quien_cita_nombre": campos.get("quien_cita_nombre", ""),
    })
    return campos


@colegio_bp.route("/citaciones/<int:citacion_id>/enviar-impresion", methods=["POST"])
@login_required
def enviar_citacion_impresion(citacion_id):
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador', 'secretaria', 'docente']:
        abort(403)
    citacion = CitacionAcudiente.query.get_or_404(citacion_id)
    estudiante = citacion.estudiante
    if not estudiante or estudiante.colegio_id != current_user.colegio_id:
        abort(403)

    sede_id = session.get('sede_actual_id')
    if current_user.rol == 'coordinador' and sede_id and estudiante.sede_id != sede_id:
        abort(403)
    if current_user.rol == 'docente':
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
        # Solo el docente autor/generador puede guardar/despachar/enviar correo.
        if not _docente_puede_gestionar_citacion(docente, citacion, estudiante):
            abort(403)

    campos = _aplicar_payload_citacion_desde_form(citacion, request.form)

    # Evitar redespacho conflictivo de impresión
    _, creada = _crear_alerta_impresion_citacion(citacion, estudiante)

    # Marcar como despachada/revisada (sin notificar prematuramente antes de esta acción)
    estado_prev = (citacion.estado or '').upper()
    if not citacion.fecha_notificacion:
        citacion.fecha_notificacion = None  # mantiene trazabilidad real de notificación
    if estado_prev in ('BORRADOR', 'PENDIENTE', '', 'PENDIENTE_ENVIO'):
        citacion.estado = 'DESPACHADA'

    db.session.commit()  # commit despacho/edición/alerta antes de intentar correo

    # Envío de correo al acudiente (no rompe el despacho si falla/no hay correo)
    acudiente = _resolver_acudiente_citacion(citacion)
    payload = _parse_citacion_form_payload(citacion) or {}
    # asegurar campos legibles
    if not payload.get('fecha_cita'):
        payload['fecha_cita'] = campos.get('fecha_cita') or (citacion.fecha_citacion.strftime('%d/%m/%Y %H:%M') if citacion.fecha_citacion else '')
    if not payload.get('fecha_emision'):
        payload['fecha_emision'] = campos.get('fecha_emision')
    if not payload.get('dia_citacion'):
        payload['dia_citacion'] = campos.get('dia_citacion') or _dia_semana_es(citacion.fecha_citacion)
    # Limpiar placeholder/texto residual y resolver nombre real de quien cita
    payload['quien_cita_nombre'] = _limpiar_texto_firma(payload.get('quien_cita_nombre'), max_len=120) or _limpiar_texto_firma(campos.get('quien_cita_nombre'), max_len=120) or _nombre_quien_cita(citacion)
    payload['acudiente_nombre'] = _limpiar_texto_firma(payload.get('acudiente_nombre'), max_len=180) or _limpiar_texto_firma(campos.get('acudiente_nombre'), max_len=180)
    payload['estudiante_nombre'] = _limpiar_texto_firma(payload.get('estudiante_nombre'), max_len=180) or _limpiar_texto_firma(campos.get('estudiante_nombre'), max_len=180)
    resultado_correo = None
    try:
        resultado_correo = enviar_citacion_por_correo(
            citacion=citacion,
            colegio=estudiante.colegio,
            estudiante=estudiante,
            acudiente=acudiente,
            payload=payload,
        )
        # actualizar estado según resultado (send_notification ya registró NotificationLog)
        if resultado_correo.get('success'):
            citacion.estado = 'NOTIFICADA'
            citacion.fecha_notificacion = datetime.utcnow()
            db.session.commit()
        elif resultado_correo.get('skipped'):
            # sin correo: mantener DESPACHADA (no entra al worker)
            db.session.commit()
        else:
            # fallo de envío: dejar DESPACHADA para no reintento automático ciego por worker
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        resultado_correo = {'success': False, 'error': str(e)}

    if creada:
        flash("✅ Citación guardada y enviada a impresión.", "success")
    else:
        flash("✅ Citación guardada. Ya existía una solicitud de impresión pendiente.", "info")

    if resultado_correo:
        if resultado_correo.get('success'):
            flash(f"📧 Correo enviado al acudiente ({resultado_correo.get('email')}).", "success")
        elif resultado_correo.get('skipped') or resultado_correo.get('dev_mode'):
            msg = resultado_correo.get('error') or 'sin correo/configuración de envío'
            flash(f"⚠️ Citación despachada. No se envió email: {msg}.", "warning")
        else:
            flash(f"⚠️ Citación despachada, pero falló el envío de correo: {resultado_correo.get('error','error desconocido')}", "warning")

    if current_user.rol == 'docente':
        return redirect(url_for('docente.citaciones'))
    return redirect(url_for('colegio.citaciones'))


@colegio_bp.route("/citaciones/<int:citacion_id>/pdf", methods=["GET", "POST"])
@login_required
def citacion_pdf(citacion_id):
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador', 'secretaria', 'docente']:
        abort(403)
    citacion = CitacionAcudiente.query.get_or_404(citacion_id)
    estudiante = citacion.estudiante
    if not estudiante or estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and estudiante.sede_id != sede_id:
        abort(403)
    if current_user.rol == 'docente':
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
        # Docente relacionado puede ver/abrir PDF solo si pertenece al mismo colegio y tiene relación.
        if not (_docente_puede_gestionar_citacion(docente, citacion, estudiante) or _docente_puede_ver_citacion(docente, citacion, estudiante) or (docente and estudiante.colegio_id == current_user.colegio_id)):
            abort(403)

    payload = _parse_citacion_form_payload(citacion) or {}
    if request.method == "POST":
        campos = _extraer_campos_formato_citacion(request.form)
        codigo = campos["codigo"]
        fecha_emision = campos["fecha_emision"]
        fecha_cita = campos["fecha_cita"]
        dia_citacion_dt = campos.get('dia_citacion_dt') or campos.get('fecha_cita_dt') or citacion.fecha_citacion
        dia_citacion = campos.get("dia_citacion") or _dia_semana_es(dia_citacion_dt)
        estudiante_nombre = campos["estudiante_nombre"]
        grado_nombre = campos["grado_nombre"]
        acudiente_nombre = campos["acudiente_nombre"]
        descripcion = campos["descripcion"]
        quien_cita_nombre = campos.get("quien_cita_nombre") or _nombre_quien_cita(citacion)
    else:
        codigo = payload.get('codigo') or 'GC-PC-F02'
        fecha_emision = payload.get('fecha_emision_raw') or (citacion.fecha_creacion.date().strftime('%Y-%m-%d') if citacion.fecha_creacion else '')
        try:
            if fecha_emision and len(fecha_emision) == 10:
                fecha_emision = datetime.strptime(fecha_emision, '%Y-%m-%d').strftime('%d/%m/%Y')
        except Exception:
            pass
        fecha_cita_raw = payload.get('fecha_cita_raw') or (citacion.fecha_citacion.strftime('%Y-%m-%dT%H:%M') if citacion.fecha_citacion else '')
        fecha_cita = fecha_cita_raw
        fecha_cita_dt = None
        try:
            if fecha_cita_raw and 'T' in fecha_cita_raw:
                fecha_cita_dt = datetime.strptime(fecha_cita_raw, '%Y-%m-%dT%H:%M')
                fecha_cita = fecha_cita_dt.strftime('%d/%m/%Y %H:%M')
        except Exception:
            pass
        dia_citacion_dt = _parse_fecha_date_raw(payload.get('dia_citacion_fecha_raw')) or fecha_cita_dt or citacion.fecha_citacion
        dia_citacion = payload.get('dia_citacion') or _dia_semana_es(dia_citacion_dt)
        estudiante_nombre = _limpiar_texto_firma(payload.get('estudiante_nombre'), max_len=180) or (f"{estudiante.apellido}, {estudiante.nombre} {getattr(estudiante,'segundo_nombre','') or ''}".strip() if estudiante else "")
        grado_nombre = _limpiar_texto_firma(payload.get('grado_nombre'), max_len=80) or _grado_estudiante(estudiante)
        acudiente_nombre = _limpiar_texto_firma(payload.get('acudiente_nombre'), max_len=180) or _nombre_acudiente(_resolver_acudiente_citacion(citacion))
        descripcion = payload.get('descripcion') or _descripcion_citacion_default(citacion)
        quien_cita_nombre = _limpiar_texto_firma(payload.get('quien_cita_nombre'), max_len=120) or _nombre_quien_cita(citacion)

    colegio = estudiante.colegio
    escudo_pdf_src = _escudo_pdf_src(colegio)

    dia_citacion_fecha = ''
    try:
        if dia_citacion_dt:
            # Mostrar hora cuando existe (campo datetime-local); si es solo fecha, se verá 00:00 solo si venía así.
            if dia_citacion_dt.hour == 0 and dia_citacion_dt.minute == 0 and not (campos.get('dia_citacion_fecha_raw') if request.method == 'POST' else payload.get('dia_citacion_fecha_raw')):
                dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y')
            else:
                # si el valor guardado era solo fecha (YYYY-MM-DD), no inventar hora
                raw_dia = (campos.get('dia_citacion_fecha_raw') if request.method == 'POST' else payload.get('dia_citacion_fecha_raw')) or ''
                if len(raw_dia) == 10:
                    dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y')
                else:
                    dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y %H:%M')
    except Exception:
        dia_citacion_fecha = ''

    html_content = render_template(
        "pdf/citacion_pdf.html",
        colegio=colegio,
        codigo=codigo,
        fecha_emision=fecha_emision,
        fecha_cita=fecha_cita,
        dia_citacion=dia_citacion,
        dia_citacion_fecha=dia_citacion_fecha,
        estudiante_nombre=estudiante_nombre,
        grado_nombre=grado_nombre,
        acudiente_nombre=acudiente_nombre,
        descripcion=descripcion,
        firma_acudiente_nombre=_limpiar_texto_firma(acudiente_nombre, max_len=180),
        firma_estudiante_nombre=_limpiar_texto_firma(estudiante_nombre, max_len=180),
        firma_quien_cita_nombre=_limpiar_texto_firma(quien_cita_nombre, max_len=120),
        escudo_pdf_src=escudo_pdf_src,
    )
    pdf = HTML(string=html_content, base_url=request.url_root).write_pdf()
    response = make_response(pdf)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'inline; filename=citacion_{citacion.id}.pdf'
    return response


@colegio_bp.route("/convivencia", methods=["GET", "POST"])
@login_required
def convivencia():
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador']:
        abort(403)

    es_coordinador = current_user.rol == 'coordinador'
    sede_id = session.get('sede_actual_id') if es_coordinador else None

    if request.method == "POST":
        if not es_coordinador:
            abort(403)
        try:
            from app.models.novedad import TipoGravedad, TipoNovedad
            estudiante_id = request.form.get("estudiante_id", type=int)
            tipo_novedad_str = request.form.get("tipo_novedad")
            gravedad_str = request.form.get("gravedad")
            articulo_manual = request.form.get("articulo_manual", "").strip()
            cel = request.form.get("cel", "").strip()
            informe = request.form.get("informe", "").strip()
            version_estudiante = request.form.get("version_estudiante", "").strip()
            acciones = request.form.get("acciones_pedagogicas", "").strip()
            fecha_form = request.form.get("fecha_observacion")
            fecha_obj = datetime.strptime(fecha_form, '%Y-%m-%d').date() if fecha_form else datetime.now().date()

            if not estudiante_id or not tipo_novedad_str or not gravedad_str or not informe:
                flash("Faltan campos obligatorios.", "danger")
                return redirect(url_for("colegio.convivencia"))

            filtros_estudiante = {
                "id": estudiante_id,
                "colegio_id": current_user.colegio_id,
                "activo": True,
            }
            if sede_id:
                filtros_estudiante["sede_id"] = sede_id
            estudiante_ref = Estudiante.query.filter_by(**filtros_estudiante).first_or_404()

            informe_completo = f"CEL: {cel}\nARTÍCULO MANUAL: {articulo_manual}\n\nSITUACIÓN:\n{informe}\n\nVERSIÓN DEL ESTUDIANTE:\n{version_estudiante}\n\nACCIONES PEDAGÓGICAS:\n{acciones}"

            # Guardia anti doble-clic/POST duplicado: misma novedad ya registrada por el mismo usuario.
            duplicada = Novedad.query.filter_by(
                estudiante_id=estudiante_ref.id,
                tipo_novedad=TipoNovedad[tipo_novedad_str],
                gravedad=TipoGravedad[gravedad_str],
                informe=informe_completo,
                fecha=fecha_obj,
                registrada_por=current_user.id,
            ).order_by(Novedad.id.desc()).first()
            if duplicada:
                cit_existente = CitacionAcudiente.query.filter_by(novedad_id=duplicada.id).order_by(CitacionAcudiente.id.desc()).first()
                if cit_existente:
                    flash("⚠️ Esta observación ya fue registrada. Se abrió la citación existente para revisión.", "warning")
                    return redirect(url_for("colegio.formato_citacion", citacion_id=cit_existente.id))
                flash("⚠️ Esta observación ya fue registrada (posible doble clic). No se duplicó.", "warning")
                return redirect(url_for("colegio.convivencia"))

            nueva_novedad = Novedad(
                estudiante_id=estudiante_ref.id,
                tipo_novedad=TipoNovedad[tipo_novedad_str],
                gravedad=TipoGravedad[gravedad_str],
                informe=informe_completo,
                fecha=fecha_obj,
                registrada_por=current_user.id
            )
            db.session.add(nueva_novedad)
            db.session.flush()

            if gravedad_str == 'TIPO_3':
                alerta_existente = Alerta.query.filter_by(estudiante_id=estudiante_ref.id, activa=True).first()
                if not alerta_existente:
                    db.session.add(Alerta(
                        estudiante_id=estudiante_ref.id,
                        tipo="CONVIVENCIAL",
                        descripcion=f"Alerta generada por falta Tipo 3: {informe[:100]}...",
                        activa=True,
                        atendida=False,
                        atendida_por=current_user.id
                    ))
                else:
                    alerta_existente.atendida_por = current_user.id

            if gravedad_str in ['TIPO_1', 'TIPO_2', 'TIPO_3']:
                descripcion_alerta = (
                    f"ID_NOVEDAD:{nueva_novedad.id} | "
                    f"Imprimir observador de: {estudiante_ref.apellido}, {estudiante_ref.nombre} | "
                    f"Fecha: {fecha_obj.strftime('%d/%m/%Y')} | "
                    f"Gravedad: {gravedad_str}"
                )
                db.session.add(Alerta(
                    estudiante_id=estudiante_ref.id,
                    tipo="IMPRESION_OBSERVADOR",
                    descripcion=descripcion_alerta,
                    activa=True,
                    atendida=False
                ))

            # ✅ Citación automática + alerta al superior inmediato (configurable)
            from app.services.convivencia_service import procesar_convivencia_por_novedad
            resumen_cit = procesar_convivencia_por_novedad(novedad=nueva_novedad, actor=current_user)

            db.session.commit()
            if resumen_cit.get("citacion_ids"):
                citacion_id = resumen_cit["citacion_ids"][0]
                flash("✅ Observación registrada. Se generó una citación: revísala/edítala antes de despachar.", "warning")
                return redirect(url_for("colegio.formato_citacion", citacion_id=citacion_id))
            flash("✅ Observación registrada exitosamente.", "success")
            return redirect(url_for("colegio.convivencia"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error al registrar novedad: {str(e)}", "danger")
            return redirect(url_for("colegio.convivencia"))

    consulta_novedades = Novedad.query.options(
        joinedload(Novedad.estudiante).joinedload(Estudiante.grupo_rel)
    ).join(Estudiante).filter(
        Estudiante.colegio_id == current_user.colegio_id
    )
    if sede_id:
        consulta_novedades = consulta_novedades.filter(Estudiante.sede_id == sede_id)
    novedades_raw = consulta_novedades.order_by(Novedad.fecha.desc(), Novedad.id.desc()).all()

    novedades_agrupadas = {}
    for nov in novedades_raw:
        est_id = nov.estudiante.id
        if est_id not in novedades_agrupadas:
            novedades_agrupadas[est_id] = {
                'estudiante': nov.estudiante,
                'novedades': []
            }
        novedades_agrupadas[est_id]['novedades'].append(nov)

    consulta_alertas = Alerta.query.options(
        joinedload(Alerta.estudiante).joinedload(Estudiante.grupo_rel),
        joinedload(Alerta.usuario_atencion)
    ).join(Estudiante).filter(
        Estudiante.colegio_id == current_user.colegio_id,
        Alerta.activa == True,
        Alerta.tipo != 'IMPRESION_OBSERVADOR'
    )
    if sede_id:
        consulta_alertas = consulta_alertas.filter(Estudiante.sede_id == sede_id)
    alertas_activas = consulta_alertas.order_by(Alerta.fecha_creacion.desc()).all()

    estudiantes_filtro_map = {}
    for item in novedades_agrupadas.values():
        est = item['estudiante']
        grupo = est.grupo_rel
        grupo_id = grupo.id if grupo else None
        grado = f"{grupo.grado}{grupo.nombre}" if grupo else (est.grado or 'Sin grado')
        estudiantes_filtro_map[est.id] = {
            'id': est.id,
            'nombre': f"{est.apellido}, {est.nombre}",
            'grado': grado,
            'grupo_id': grupo_id
        }
    for alerta in alertas_activas:
        est = alerta.estudiante
        if est and est.id not in estudiantes_filtro_map:
            grupo = est.grupo_rel
            grupo_id = grupo.id if grupo else None
            grado = f"{grupo.grado}{grupo.nombre}" if grupo else (est.grado or 'Sin grado')
            estudiantes_filtro_map[est.id] = {
                'id': est.id,
                'nombre': f"{est.apellido}, {est.nombre}",
                'grado': grado,
                'grupo_id': grupo_id
            }
    estudiantes_filtro = sorted(estudiantes_filtro_map.values(), key=lambda x: (x['nombre'] or '').lower())

    grupos_filtro_map = {}
    for e in estudiantes_filtro_map.values():
        key = e['grupo_id'] if e['grupo_id'] is not None else 'sin_grupo'
        if key not in grupos_filtro_map:
            grupos_filtro_map[key] = {
                'id': e['grupo_id'] if e['grupo_id'] is not None else '',
                'nombre': e['grado']
            }
    grupos_filtro = sorted(grupos_filtro_map.values(), key=lambda x: str(x['nombre']).lower())

    # Datos para registro (coordinador) - mismo alcance colegio/sede
    estudiantes_registro = []
    tipos_novedad = []
    tipos_gravedad = []
    if es_coordinador:
        from app.models.novedad import TipoGravedad, TipoNovedad
        consulta_est_reg = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
        if sede_id:
            consulta_est_reg = consulta_est_reg.filter_by(sede_id=sede_id)
        estudiantes_registro = consulta_est_reg.order_by(Estudiante.apellido, Estudiante.nombre).all()
        for e in estudiantes_registro:
            grupo_obj = getattr(e, 'grupo_rel', None)
            if not grupo_obj and getattr(e, 'grupo_id', None):
                grupo_obj = Grupo.query.get(e.grupo_id)
            if grupo_obj:
                e.nombre_grupo_display = f"{grupo_obj.grado}{grupo_obj.nombre}".strip()
            else:
                e.nombre_grupo_display = e.grado or "Sin Grado"
        tipos_novedad = [t.value for t in TipoNovedad]
        tipos_gravedad = [g.value for g in TipoGravedad]

    layout = "coordinador/coordinador_base.html" if es_coordinador else "colegio/colegio_base.html"
    return render_template(
        "colegio/convivencia.html",
        novedades_agrupadas=list(novedades_agrupadas.values()),
        alertas_activas=alertas_activas,
        estudiantes_filtro=estudiantes_filtro,
        grupos_filtro=grupos_filtro,
        total_novedades=len(novedades_raw),
        total_alertas=len(alertas_activas),
        layout=layout,
        puede_registrar_observacion=es_coordinador,
        puede_resolver_alertas=True,
        resolver_endpoint='colegio.resolver_alerta_convivencia',
        pdf_endpoint='docente.observador_pdf',
        registro_endpoint='colegio.convivencia',
        estudiantes_registro=estudiantes_registro,
        tipos_novedad=tipos_novedad,
        tipos_gravedad=tipos_gravedad,
        datetime=datetime,
    )


@colegio_bp.route('/novedades/<int:novedad_id>/editar', methods=['GET', 'POST'])
@login_required
def editar_novedad(novedad_id):
    novedad = Novedad.query.options(joinedload(Novedad.estudiante)).get_or_404(novedad_id)
    if not _puede_gestionar_novedad(current_user, novedad):
        abort(403)
    if getattr(novedad, 'anulada', False):
        flash('Esta observación está anulada y no puede editarse.', 'warning')
        return redirect(request.referrer or url_for('colegio.convivencia'))

    from app.models.novedad import TipoGravedad, TipoNovedad
    from app.services.auditoria_service import registrar_cambios_historial

    rol = current_user.rol
    es_docente = rol == 'docente'
    layout = "docentes/docente_base.html" if es_docente else ("coordinador/coordinador_base.html" if rol == 'coordinador' else "colegio/colegio_base.html")
    volver_url = url_for('docente.observador') if es_docente else url_for('colegio.convivencia')

    # estudiantes disponibles (mismo alcance)
    consulta_est = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    sede_id = session.get('sede_actual_id')
    if rol == 'coordinador' and sede_id:
        consulta_est = consulta_est.filter_by(sede_id=sede_id)
    if es_docente:
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
        if not docente:
            abort(403)
        mis_grupos = [gm.grupo_id for gm in GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).all()]
        consulta_est = consulta_est.filter(Estudiante.grupo_id.in_(mis_grupos)) if mis_grupos else consulta_est.filter(False)
    estudiantes = consulta_est.order_by(Estudiante.apellido, Estudiante.nombre).all()
    for e in estudiantes:
        grupo_obj = getattr(e, 'grupo_rel', None)
        if not grupo_obj and getattr(e, 'grupo_id', None):
            grupo_obj = Grupo.query.get(e.grupo_id)
        e.nombre_grupo_display = f"{grupo_obj.grado}{grupo_obj.nombre}".strip() if grupo_obj else (e.grado or 'Sin Grado')

    campos = _parsear_informe_novedad(novedad.informe or '')

    if request.method == 'POST':
        estudiante_id = request.form.get('estudiante_id', type=int)
        tipo_novedad_str = request.form.get('tipo_novedad')
        gravedad_str = request.form.get('gravedad')
        cel = request.form.get('cel', '').strip()
        articulo = request.form.get('articulo_manual', '').strip()
        situacion = request.form.get('informe', '').strip()
        version_estudiante = request.form.get('version_estudiante', '').strip()
        acciones = request.form.get('acciones_pedagogicas', '').strip()
        fecha_form = request.form.get('fecha_observacion')
        confirmar_critico = request.form.get('confirmar_cambio_critico') == '1'

        if not estudiante_id or not tipo_novedad_str or not gravedad_str or not situacion or not fecha_form:
            flash('Faltan campos obligatorios.', 'danger')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))

        est = Estudiante.query.filter_by(id=estudiante_id, colegio_id=current_user.colegio_id, activo=True).first()
        if not est:
            flash('Estudiante inválido.', 'danger')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))
        if rol == 'coordinador' and sede_id and est.sede_id != sede_id:
            abort(403)
        if es_docente:
            ids = {e.id for e in estudiantes}
            if est.id not in ids:
                abort(403)

        try:
            fecha_obj = datetime.strptime(fecha_form, '%Y-%m-%d').date()
        except Exception:
            flash('Fecha inválida.', 'danger')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))

        # Resolver enums aceptando name o value (el form usa name; ser tolerante)
        tipo_enum = None
        for t in TipoNovedad:
            if tipo_novedad_str in (t.name, t.value):
                tipo_enum = t
                break
        gravedad_enum = None
        for g in TipoGravedad:
            if gravedad_str in (g.name, g.value):
                gravedad_enum = g
                break
        if not tipo_enum or not gravedad_enum:
            flash('Tipo o gravedad inválidos.', 'danger')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))

        cambios_criticos = []
        if estudiante_id != novedad.estudiante_id:
            cambios_criticos.append('estudiante')
        if (novedad.tipo_novedad.value if novedad.tipo_novedad else None) != tipo_enum.value:
            cambios_criticos.append('tipo')
        if (novedad.gravedad.value if novedad.gravedad else None) != gravedad_enum.value:
            cambios_criticos.append('gravedad')
        if (novedad.fecha.strftime('%Y-%m-%d') if novedad.fecha else None) != fecha_form:
            cambios_criticos.append('fecha')
        if cambios_criticos and not confirmar_critico:
            flash('Confirmación requerida: marcaste cambios críticos (gravedad/tipo/fecha/estudiante).', 'warning')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))

        nuevo_informe = _reconstruir_informe_novedad(cel=cel, articulo=articulo, situacion=situacion, version_estudiante=version_estudiante, acciones=acciones)
        cambios = []
        def add(campo, antes, despues):
            if (antes or '') != (despues or ''):
                cambios.append({'campo': campo, 'antes': antes, 'despues': despues})
        add('estudiante_id', str(novedad.estudiante_id), str(estudiante_id))
        add('fecha', novedad.fecha.strftime('%Y-%m-%d') if novedad.fecha else '', fecha_form)
        add('tipo_novedad', novedad.tipo_novedad.value if novedad.tipo_novedad else '', tipo_enum.value)
        add('gravedad', novedad.gravedad.value if novedad.gravedad else '', gravedad_enum.value)
        add('informe', novedad.informe or '', nuevo_informe)

        if not cambios:
            flash('No se detectaron cambios.', 'info')
            return redirect(volver_url)

        try:
            novedad.estudiante_id = estudiante_id
            novedad.fecha = fecha_obj
            novedad.tipo_novedad = tipo_enum
            novedad.gravedad = gravedad_enum
            novedad.informe = nuevo_informe
            novedad.editada_en = datetime.utcnow()
            novedad.editada_por = current_user.id

            registrar_cambios_historial(
                tabla_origen='novedades',
                registro_id=novedad.id,
                usuario_id=current_user.id,
                estudiante_id=novedad.estudiante_id,
                accion='UPDATE',
                cambios=cambios,
            )
            db.session.commit()
            flash('✅ Observación actualizada. Se registró trazabilidad del cambio.', 'success')
            return redirect(volver_url)
        except Exception as e:
            db.session.rollback()
            import traceback
            traceback.print_exc()
            flash(f'Error al guardar la edición de la observación: {str(e)}', 'danger')
            return redirect(url_for('colegio.editar_novedad', novedad_id=novedad.id))

    return render_template(
        'observador/editar_novedad.html',
        layout=layout,
        volver_url=volver_url,
        novedad=novedad,
        campos=campos,
        estudiantes=estudiantes,
        tipos_novedad=[t.value for t in TipoNovedad],
        tipos_gravedad=[g.value for g in TipoGravedad],
    )


@colegio_bp.route('/novedades/<int:novedad_id>/anular', methods=['POST'])
@login_required
def anular_novedad(novedad_id):
    novedad = Novedad.query.options(joinedload(Novedad.estudiante)).get_or_404(novedad_id)
    if novedad.registrada_por != current_user.id or not novedad.estudiante or novedad.estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    if getattr(novedad, 'anulada', False):
        flash('La observación ya estaba anulada.', 'info')
        return redirect(request.referrer or (url_for('docente.observador') if current_user.rol == 'docente' else url_for('colegio.convivencia')))

    motivo = (request.form.get('motivo_anulacion') or '').strip()
    if len(motivo) < 5:
        flash('Debes indicar un motivo de anulación (mínimo 5 caracteres).', 'warning')
        return redirect(request.referrer or url_for('colegio.convivencia'))

    from app.services.auditoria_service import registrar_cambios_historial

    novedad.anulada = True
    novedad.anulada_en = datetime.utcnow()
    novedad.anulada_por = current_user.id
    novedad.motivo_anulacion = motivo

    # Constancia en alertas ligadas (sin borrarlas)
    alertas = Alerta.query.filter_by(novedad_id=novedad.id).all()
    marca = datetime.now().strftime('%d/%m/%Y %H:%M')
    usuario_nombre = _usuario_nombre(current_user)
    for alerta in alertas:
        nota = f"[ANULACIÓN NOVEDAD #{novedad.id} {marca} - {usuario_nombre}]: {motivo}"
        alerta.descripcion = ((alerta.descripcion or '') + "\n\n" + nota).strip()
        if alerta.tipo == 'IMPRESION_OBSERVADOR' and not alerta.atendida:
            alerta.atendida = True
            alerta.activa = False
            alerta.fecha_atencion = datetime.now()
            alerta.atendida_por = current_user.id

    registrar_cambios_historial(
        tabla_origen='novedades',
        registro_id=novedad.id,
        usuario_id=current_user.id,
        estudiante_id=novedad.estudiante_id,
        accion='ANULAR',
        cambios=[{'campo': 'anulada', 'antes': 'False', 'despues': 'True'}, {'campo': 'motivo_anulacion', 'antes': '', 'despues': motivo}],
    )
    db.session.commit()
    flash('✅ Observación anulada (sin borrado físico). Se registró trazabilidad.', 'success')
    return redirect(request.referrer or (url_for('docente.observador') if current_user.rol == 'docente' else url_for('colegio.convivencia')))


@colegio_bp.route("/convivencia/alerta/<int:alerta_id>/resolver", methods=["POST"])
@login_required
def resolver_alerta_convivencia(alerta_id):
    if current_user.rol not in ['admin_colegio', 'superadmin', 'coordinador']:
        abort(403)

    alerta = Alerta.query.get_or_404(alerta_id)
    if not alerta.estudiante or alerta.estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and alerta.estudiante.sede_id != sede_id:
        abort(403)

    constancia = request.form.get('constancia', '').strip()
    if not constancia:
        flash("Debes registrar la constancia de lo realizado.", "warning")
        return redirect(url_for('colegio.convivencia'))

    try:
        descripcion_original = alerta.descripcion or ''
        marca = datetime.now().strftime('%d/%m/%Y %H:%M')
        usuario_nombre = getattr(current_user, 'nombre_completo', None) or getattr(current_user, 'nombre', '') or current_user.email
        bloque = f"[RESOLUCIÓN {marca} - {usuario_nombre}]: {constancia}"
        alerta.descripcion = f"{descripcion_original}\n\n{bloque}" if descripcion_original else bloque

        estaba_atendida = bool(alerta.atendida)
        alerta.atendida = True
        alerta.activa = True
        alerta.atendida_por = current_user.id
        alerta.fecha_atencion = datetime.now()
        db.session.commit()
        if estaba_atendida:
            flash("✅ Constancia registrada.", "success")
        else:
            flash("✅ Alerta atendida y constancia registrada.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error al resolver la alerta: {str(e)}", "danger")

    return redirect(url_for('colegio.convivencia'))


@colegio_bp.route("/seguimiento")
@login_required
def seguimiento():
    flash("El módulo de Seguimiento Académico está en construcción.", "info")
    return redirect(
        url_for('secretaria.dashboard') if current_user.rol == 'secretaria' else url_for('colegio.dashboard'))


@colegio_bp.route("/piar")
@login_required
def piar():
    return redirect(url_for('piar.lista'))


# ==========================================================
# ÁREAS DE GESTIÓN
# ==========================================================
@colegio_bp.route("/areas")
@login_required
def lista_areas():
    areas = AreaGestion.query.filter_by(colegio_id=current_user.colegio_id).order_by(AreaGestion.nombre).all()
    return render_template("colegio/areas.html", areas=areas)


@colegio_bp.route("/areas/nueva", methods=["GET", "POST"])
@login_required
def nueva_area():
    if not current_user.es_admin_colegio:
        abort(403)
    if request.method == "POST":
        try:
            nombre = request.form.get("nombre", "").strip()
            porcentaje = request.form.get("porcentaje", type=float)
            if not nombre or porcentaje is None or porcentaje <= 0 or porcentaje > 100:
                flash("Datos inválidos", "danger")
                return redirect(url_for("colegio.nueva_area"))

            if AreaGestion.query.filter_by(nombre=nombre, colegio_id=current_user.colegio_id).first():
                flash("Ya existe un área con ese nombre", "warning")
                return redirect(url_for("colegio.nueva_area"))

            area = AreaGestion(nombre=nombre, porcentaje=porcentaje, colegio_id=current_user.colegio_id, activo=True)
            db.session.add(area)
            db.session.commit()
            flash(f"Área '{nombre}' registrada correctamente", "success")
            return redirect(url_for("colegio.lista_areas"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error: {str(e)}", "danger")
            return redirect(url_for("colegio.nueva_area"))
    return render_template("colegio/formulario_area.html", area=None)


@colegio_bp.route("/areas/<int:area_id>/editar", methods=["GET", "POST"])
@login_required
def editar_area(area_id):
    if not current_user.es_admin_colegio:
        abort(403)
    area = AreaGestion.query.filter_by(id=area_id, colegio_id=current_user.colegio_id).first_or_404()
    if request.method == "POST":
        try:
            nombre = request.form.get("nombre", "").strip()
            porcentaje = request.form.get("porcentaje", type=float)
            if not nombre or porcentaje is None or porcentaje <= 0 or porcentaje > 100:
                flash("Datos inválidos", "danger")
                return redirect(url_for("colegio.editar_area", area_id=area.id))

            if AreaGestion.query.filter(AreaGestion.nombre == nombre, AreaGestion.colegio_id == current_user.colegio_id,
                                        AreaGestion.id != area.id).first():
                flash("Ya existe otra área con ese nombre", "warning")
                return redirect(url_for("colegio.editar_area", area_id=area.id))

            area.nombre = nombre
            area.porcentaje = porcentaje
            db.session.commit()
            flash("Área actualizada correctamente", "success")
            return redirect(url_for("colegio.lista_areas"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error: {str(e)}", "danger")
            return redirect(url_for("colegio.editar_area", area_id=area.id))
    return render_template("colegio/formulario_area.html", area=area)


@colegio_bp.route("/areas/<int:area_id>/cambiar-estado", methods=["POST"])
@login_required
def cambiar_estado_area(area_id):
    if not current_user.es_admin_colegio:
        abort(403)
    area = AreaGestion.query.filter_by(id=area_id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        area.activo = not area.activo
        db.session.commit()
        estado = "activada" if area.activo else "desactivada"
        flash(f"Área '{area.nombre}' {estado} correctamente", "success" if area.activo else "warning")
    except Exception as e:
        db.session.rollback()
        flash(f"Error: {str(e)}", "danger")
    return redirect(url_for("colegio.lista_areas"))


# ==========================================================
# GRUPOS: FUSIÓN, MATERIAS Y HORARIO
# ==========================================================
@colegio_bp.route("/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/<int:grupo_id>/fusionar",
                  methods=["GET", "POST"])
@login_required
def fusionar_grupo(sede_id, jornada_id, grupo_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first_or_404()
    jornada = Jornada.query.filter_by(id=jornada_id, sede_id=sede.id, colegio_id=current_user.colegio_id).first_or_404()
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id, activo=True).first_or_404()

    grupos_destino = Grupo.query.filter(
        Grupo.id != grupo.id, Grupo.grado == grupo.grado, Grupo.jornada_id == jornada.id,
        Grupo.activo == True, Grupo.colegio_id == current_user.colegio_id
    ).order_by(Grupo.nombre).all()

    if request.method == "POST":
        grupo_destino_id = request.form.get("grupo_destino_id", type=int)
        grupo_destino = Grupo.query.filter_by(id=grupo_destino_id, colegio_id=current_user.colegio_id,
                                              activo=True).first()
        if not grupo_destino:
            flash("Debe seleccionar un grupo destino.", "danger")
            return redirect(request.url)

        for estudiante in grupo.estudiantes:
            estudiante.grupo_id = grupo_destino.id
        grupo.activo = False
        db.session.commit()
        flash(f"Grupo {grupo.grado}{grupo.nombre} fusionado con {grupo_destino.grado}{grupo_destino.nombre}", "success")
        return redirect(url_for("colegio.lista_grupos", sede_id=sede.id, jornada_id=jornada.id))

    return render_template("colegio/fusionar_grupo.html", sede=sede, jornada=jornada, grupo=grupo,
                           grupos_destino=grupos_destino)


@colegio_bp.route('/grupos/<int:grupo_id>/materias', methods=['GET', 'POST'])
@login_required
def asignar_materias_grupo(grupo_id):
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id).first_or_404()
    todas_las_materias = Materia.query.all()
    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Docente.nombre).all()
    materias_asignadas = GrupoMateria.query.filter_by(grupo_id=grupo.id, activo=True).all()
    asignaciones_actuales = {gm.materia_id: gm.docente_id for gm in materias_asignadas}

    if request.method == 'POST':
        try:
            GrupoMateria.query.filter_by(grupo_id=grupo.id).update({'activo': False})
            for materia in todas_las_materias:
                activar = request.form.get(f'activar_{materia.id}')
                docente_id = request.form.get(f'materia_{materia.id}')
                horas = request.form.get(f'horas_{materia.id}', 2, type=int)
                if activar and docente_id:
                    existente = GrupoMateria.query.filter_by(grupo_id=grupo.id, materia_id=materia.id).first()
                    if existente:
                        existente.activo = True
                        existente.docente_id = int(docente_id)
                        existente.horas_semanales = horas
                    else:
                        db.session.add(
                            GrupoMateria(grupo_id=grupo.id, materia_id=materia.id, docente_id=int(docente_id),
                                         horas_semanales=horas, activo=True))
            db.session.commit()
            flash(f'Materias del grupo {grupo.grado}{grupo.nombre} actualizadas', 'success')
            return redirect(url_for('colegio.asignar_materias_grupo', grupo_id=grupo.id))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')

    return render_template('colegio/asignar_materias.html', grupo=grupo, materias=todas_las_materias, docentes=docentes,
                           asignaciones_actuales=asignaciones_actuales)


@colegio_bp.route('/sedes/<int:sede_id>/jornadas/<int:jornada_id>/grupos/<int:grupo_id>/eliminar', methods=['POST'])
@login_required
@requiere_permiso('secretaria.eliminar_grupos')
def eliminar_grupo(sede_id, jornada_id, grupo_id):
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id).first_or_404()
    try:
        if grupo.estudiantes and len(grupo.estudiantes) > 0:
            grupo.activo = False
            db.session.commit()
            flash(f'Grupo {grupo.grado}{grupo.nombre} desactivado (tiene estudiantes)', 'warning')
        else:
            db.session.delete(grupo)
            db.session.commit()
            flash(f'Grupo {grupo.grado}{grupo.nombre} eliminado', 'success')
        return redirect(url_for('colegio.lista_grupos', sede_id=sede_id, jornada_id=jornada_id))
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
        return redirect(url_for('colegio.lista_grupos', sede_id=sede_id, jornada_id=jornada_id))


@colegio_bp.route('/grupos/<int:grupo_id>/horario', methods=['GET', 'POST'])
@login_required
def horario_grupo(grupo_id):
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id).first_or_404()
    jornada = grupo.jornada

    bloques_clase = JornadaBloque.query.filter_by(jornada_id=jornada.id, tipo='clase', activo=True).order_by(
        JornadaBloque.orden, JornadaBloque.hora_inicio).all()
    bloques_hora = [{'inicio': b.hora_inicio.strftime('%H:%M'), 'fin': b.hora_fin.strftime('%H:%M'), 'nombre': b.nombre}
                    for b in bloques_clase]

    if not bloques_hora and jornada and jornada.hora_inicio and jornada.hora_fin:
        hora_actual = datetime.combine(datetime.today(), jornada.hora_inicio)
        hora_final = datetime.combine(datetime.today(), jornada.hora_fin)
        while hora_actual < hora_final:
            bloques_hora.append(
                {'inicio': hora_actual.strftime('%H:%M'), 'fin': (hora_actual + timedelta(hours=1)).strftime('%H:%M'),
                 'nombre': f"Clase {len(bloques_hora) + 1}"})
            hora_actual += timedelta(hours=1)

    if not bloques_hora:
        bloques_hora = [{'inicio': f"{h:02d}:00", 'fin': f"{h + 1:02d}:00", 'nombre': f"Clase {i + 1}"} for i, h in
                        enumerate(range(7, 18))]
        flash("⚠️ Jornada sin bloques. Usando horarios por defecto.", 'warning')

    grupo_materias = GrupoMateria.query.filter_by(grupo_id=grupo.id, activo=True).all()
    clases_existentes = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == current_user.colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo.id
    ).all()

    horarios_dict = {}
    celdas_duplicadas = 0
    for clase in clases_existentes:
        clave = f"{clase.dia.value}_{clase.hora_inicio.strftime('%H:%M')}"
        existente = horarios_dict.get(clave)
        if existente:
            celdas_duplicadas += 1
        if not existente or clase.id > existente.id:
            horarios_dict[clave] = clase
    if celdas_duplicadas:
        flash(f"⚠️ Se detectaron {celdas_duplicadas} clases duplicadas activas en la misma celda del grupo. Se muestra la más reciente; se recomienda revisión.", 'warning')

    dias = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes']

    if request.method == 'POST':
        datos_formulario = []
        celdas_vacias = []
        for dia in dias:
            for bloque in bloques_hora:
                hora = bloque['inicio']
                clave = f"{dia.lower()}_{hora}"
                grupo_materia_id = request.form.get(clave)
                hora_inicio_time = datetime.strptime(hora, '%H:%M').time()
                dia_enum = DiaSemana(dia.lower())
                clase_previa = clase_activa_grupo_celda(grupo.id, dia_enum, hora_inicio_time, colegio_id=current_user.colegio_id)

                if grupo_materia_id and grupo_materia_id != '':
                    gm = GrupoMateria.query.get(int(grupo_materia_id))
                    gm_valida, gm_error = validar_grupo_materia_para_celda(gm, grupo.id)
                    if not gm_valida:
                        flash(f"⚠️ {gm_error} ({dia.capitalize()} {hora}).", 'danger')
                        return redirect(url_for('colegio.horario_grupo', grupo_id=grupo.id))

                    datos_formulario.append({
                        'dia': dia.lower(),
                        'hora': hora,
                        'hora_inicio_time': hora_inicio_time,
                        'hora_fin': bloque['fin'],
                        'gm': gm,
                        'clase_previa': clase_previa
                    })
                elif clase_previa:
                    celdas_vacias.append({
                        'dia': dia.lower(),
                        'hora': hora,
                        'clase_previa': clase_previa
                    })

        # Validación 22h por docente con delta efectivo del guardado actual (sin doble conteo de celda propia).
        carga_docentes = {}
        for item in datos_formulario:
            gm = item['gm']
            docente = gm.docente
            clase_previa = item['clase_previa']
            if docente.id not in carga_docentes:
                carga_docentes[docente.id] = {
                    'docente': docente,
                    'horas': contar_bloques_docente_activos(docente.id, colegio_id=current_user.colegio_id)
                }

            cuenta_previa = bool(clase_previa and clase_previa.docente_id == docente.id)
            if not cuenta_previa:
                carga_docentes[docente.id]['horas'] += 1

            if carga_docentes[docente.id]['horas'] > LIMITE_HORAS_DOCENTE_SEMANAL:
                flash(f"⚠️ El docente '{docente.nombre}' excede {LIMITE_HORAS_DOCENTE_SEMANAL}h semanales. No se guardó nada.", 'danger')
                return redirect(url_for('colegio.horario_grupo', grupo_id=grupo.id))

        # Validación de cruces externos por docente usando identidad canónica de celda propia.
        for item in datos_formulario:
            gm = item['gm']
            docente = gm.docente
            dia_actual = item['dia']
            hora_actual = item['hora']
            hora_inicio_time = item['hora_inicio_time']
            clase_previa = item['clase_previa']

            cruce = buscar_cruce_docente(
                colegio_id=current_user.colegio_id,
                docente_id=docente.id,
                dia=dia_actual,
                hora_inicio=hora_inicio_time,
                grupo_id_actual=grupo.id,
                excluir_clase_id=clase_previa.id if clase_previa else None,
                hora_fin=datetime.strptime(item['hora_fin'], '%H:%M').time(),
            )

            if cruce:
                g_cruce = cruce.grupo_materia.grupo if cruce.grupo_materia and cruce.grupo_materia.grupo else None
                donde = f"{g_cruce.grado}{g_cruce.nombre}" if g_cruce else "otro grupo"
                flash(
                    f"❌ Cruce bloqueado: el docente '{docente.nombre}' ya tiene horario ocupado en {donde} ({dia_actual} {hora_actual}). No se guardó nada.",
                    'danger')
                return redirect(url_for('colegio.horario_grupo', grupo_id=grupo.id))

        try:
            for item in celdas_vacias:
                clase_previa = item['clase_previa']
                clase_previa.activo = False

            for item in datos_formulario:
                gm = item['gm']
                dia_actual = item['dia']
                hora_inicio_time = item['hora_inicio_time']
                clase = item['clase_previa']

                if clase:
                    clase.grupo_materia_id = gm.id
                    clase.docente_id = gm.docente_id
                    clase.hora_fin = datetime.strptime(item['hora_fin'], '%H:%M').time()
                    clase.activo = True
                else:
                    db.session.add(Clase(
                        colegio_id=current_user.colegio_id,
                        grupo_materia_id=gm.id,
                        docente_id=gm.docente_id,
                        dia=DiaSemana(dia_actual),
                        hora_inicio=hora_inicio_time,
                        hora_fin=datetime.strptime(item['hora_fin'], '%H:%M').time(),
                        activo=True
                    ))

            db.session.commit()
            flash('Horario actualizado exitosamente.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar: {str(e)}', 'danger')

        return redirect(url_for('colegio.horario_grupo', grupo_id=grupo.id))

    clases_ocupadas = db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
        Clase.colegio_id == current_user.colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id != grupo.id
    ).all()

    docentes_ocupados_global = {}
    for c in clases_ocupadas:
        clave_ocupada = f"{c.dia.value}_{c.hora_inicio.strftime('%H:%M')}"
        if clave_ocupada not in docentes_ocupados_global:
            docentes_ocupados_global[clave_ocupada] = []
        if c.grupo_materia.docente_id not in docentes_ocupados_global[clave_ocupada]:
            docentes_ocupados_global[clave_ocupada].append(c.grupo_materia.docente_id)

    contraste = contraste_horario_vs_carga(grupo, current_user.colegio_id)

    return render_template('colegio/horario_grupo.html',
                           grupo=grupo,
                           grupo_materias=grupo_materias,
                           docentes_ocupados_global=docentes_ocupados_global,
                           horarios_dict=horarios_dict,
                           dias=dias,
                           bloques_hora=bloques_hora,
                           contraste=contraste,
                           cargas_docentes=contraste.get('cargas_docentes', {}),
                           limite_horas_docente=LIMITE_HORAS_DOCENTE_SEMANAL)


@colegio_bp.route('/jornadas/<int:jornada_id>/configurar-bloques', methods=['GET', 'POST'])
@login_required
def configurar_bloques_jornada(jornada_id):
    jornada = Jornada.query.filter_by(id=jornada_id, colegio_id=current_user.colegio_id).first_or_404()
    if request.method == 'POST':
        try:
            JornadaBloque.query.filter_by(jornada_id=jornada.id).delete()
            horas_inicio = request.form.getlist('hora_inicio[]')
            horas_fin = request.form.getlist('hora_fin[]')
            tipos = request.form.getlist('tipo[]')
            nombres = request.form.getlist('nombre[]')
            for i in range(len(horas_inicio)):
                if horas_inicio[i] and horas_fin[i]:
                    db.session.add(JornadaBloque(jornada_id=jornada.id,
                                                 hora_inicio=datetime.strptime(horas_inicio[i], '%H:%M').time(),
                                                 hora_fin=datetime.strptime(horas_fin[i], '%H:%M').time(),
                                                 tipo=tipos[i] if i < len(tipos) else 'clase',
                                                 nombre=nombres[i] if i < len(nombres) else f"Bloque {i + 1}",
                                                 orden=i + 1, activo=True))
            db.session.commit()
            flash('Bloques configurados', 'success')
            return redirect(url_for('colegio.configurar_bloques_jornada', jornada_id=jornada.id))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')

    bloques = JornadaBloque.query.filter_by(jornada_id=jornada.id, activo=True).order_by(JornadaBloque.orden).all()

    return render_template('colegio/configurar_bloques.html', jornada=jornada, bloques=bloques)


def _grado_key(valor):
    """Normaliza grados para comparaciones (11°, 11º, 11 -> misma clave)."""
    return str(valor or '').replace('°', '').replace('º', '').strip().lower()


# ==========================================================
# PLAN DE ESTUDIOS Y MATERIAS
# ==========================================================
def _cargar_max_horas_plan(colegio_id):
    """Retorna {grado_key: max_horas_int|None} para el colegio."""
    filas = PlanEstudiosMaxHoras.query.filter_by(colegio_id=colegio_id).all()
    return {(_grado_key(f.grado_key) or f.grado_key): f.max_horas for f in filas}


def _guardar_max_horas_plan_desde_form(colegio_id, form, skip_keys=None):
    """Upsert/limpia max_horas por grado desde campos max_horas__<grado_key>.
    No hace commit; respeta la transacción del caller.
    """
    skip = {_grado_key(k) for k in (skip_keys or set()) if _grado_key(k)}
    existentes = {(_grado_key(f.grado_key) or f.grado_key): f
                  for f in PlanEstudiosMaxHoras.query.filter_by(colegio_id=colegio_id).all()}
    vistos = set()
    for key, raw in form.items():
        if not key.startswith('max_horas__'):
            continue
        gk = _grado_key(key[len('max_horas__'):])
        if not gk or gk in vistos or gk in skip:
            continue
        vistos.add(gk)
        raw = (raw or '').strip()
        valor = None
        if raw != '':
            try:
                valor = int(raw)
            except (TypeError, ValueError):
                valor = None
            if valor is not None and valor < 0:
                valor = None
        actual = existentes.get(gk)
        if valor is None:
            if actual is not None:
                db.session.delete(actual)
            continue
        if actual is None:
            db.session.add(PlanEstudiosMaxHoras(colegio_id=colegio_id, grado_key=gk, max_horas=valor))
        else:
            actual.max_horas = valor
            if not actual.grado_key:
                actual.grado_key = gk


@colegio_bp.route('/plan-estudios', methods=['GET', 'POST'])
@login_required
def plan_estudios():
    # --- CONFIGURACIÓN BÁSICA ---
    grados_estandar = ['Pre-jardín', 'Jardín', 'Transición', '1°', '2°', '3°', '4°', '5°',
                       '6°', '7°', '8°', '9°', '10°', '11°']
    grados_estandar_keys = {_grado_key(g) for g in grados_estandar}

    palabras_especiales = ['aceleración', 'brújula', 'refuerzo', 'integración', 'especial']

    # 1. Obtener grados personalizados activos
    grados_personalizados_raw = db.session.query(PlanEstudios.grado).filter(
        PlanEstudios.colegio_id == current_user.colegio_id,
        PlanEstudios.activo == True
    ).distinct().order_by(PlanEstudios.grado).all()

    grados_personalizados = []
    vistos = set()
    for (gval,) in grados_personalizados_raw:
        gk = _grado_key(gval)
        if gk in grados_estandar_keys or gk in vistos:
            continue
        vistos.add(gk)
        grados_personalizados.append(gval)

    # Clasificar grados personalizados
    grados_programas_especiales = [g for g in grados_personalizados if any(p in str(g).lower() for p in palabras_especiales)]
    grados_otras_modalidades = [g for g in grados_personalizados if g not in grados_programas_especiales]

    # 2. Obtener Plan Actual (Horas asignadas)
    plan_actual = PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    plan_dict = {(_grado_key(p.grado), p.materia_id): p.horas_semanales for p in plan_actual}

    # Materias por grado (plan con horas > 0, por clave normalizada)
    materias_ids_por_grado = {}
    for p in plan_actual:
        if int(p.horas_semanales or 0) <= 0:
            continue
        gk = _grado_key(p.grado)
        materias_ids_por_grado.setdefault(gk, set()).add(p.materia_id)

    todas_materias = Materia.query.order_by(Materia.nombre).all()
    materias_by_id = {m.id: m for m in todas_materias}

    # 3. Fallback: Asignar materias configuradas a grados vacíos (Ej: Aceleración I sin horas)
    def get_materias_config(nivel_nombre):
        ids = [x[0] for x in
               db.session.query(NivelMateria.materia_id).filter_by(nivel_educativo=nivel_nombre, activo=True).all()]
        return Materia.query.filter(Materia.id.in_(ids)).order_by(Materia.nombre).all() if ids else []

    materias_pe = get_materias_config('Programas Especiales')
    materias_mod = get_materias_config('Modalidades')

    def materias_para_grado(grado_label, fallback):
        gk = _grado_key(grado_label)
        ids = list(materias_ids_por_grado.get(gk, set()))
        if ids:
            return Materia.query.filter(Materia.id.in_(ids)).order_by(Materia.nombre).all()
        return fallback if fallback else todas_materias

    # --- LÓGICA POST (Guardar/Agregar/Eliminar) ---
    if request.method == 'POST':
        nuevo_grado = request.form.get('nuevo_grado', '').strip()
        if nuevo_grado:
            nuevo_key = _grado_key(nuevo_grado)
            existente = next((p for p in PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id).all()
                              if _grado_key(p.grado) == nuevo_key), None)
            if not existente:
                primera_materia = Materia.query.first()
                if primera_materia:
                    db.session.add(PlanEstudios(colegio_id=current_user.colegio_id, grado=nuevo_grado,
                                                materia_id=primera_materia.id, horas_semanales=0, activo=True))
                    _guardar_max_horas_plan_desde_form(current_user.colegio_id, request.form)
                    db.session.commit()
                    flash(f'Grado "{nuevo_grado}" agregado.', 'success')
                else:
                    flash('Cree al menos una materia primero.', 'danger')
            else:
                flash(f'El grado "{nuevo_grado}" ya existe.', 'warning')
            return redirect(url_for('colegio.plan_estudios'))

        eliminar_grado = request.form.get('eliminar_grado', '').strip()
        if eliminar_grado and _grado_key(eliminar_grado) not in grados_estandar_keys:
            planes_grado = [p for p in PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id).all()
                            if _grado_key(p.grado) == _grado_key(eliminar_grado)]
            for p in planes_grado:
                db.session.delete(p)
            max_row = next((f for f in PlanEstudiosMaxHoras.query.filter_by(colegio_id=current_user.colegio_id).all()
                            if _grado_key(f.grado_key) == _grado_key(eliminar_grado)), None)
            if max_row:
                db.session.delete(max_row)
            _guardar_max_horas_plan_desde_form(current_user.colegio_id, request.form, skip_keys={eliminar_grado})
            db.session.commit()
            flash(f'Grado "{eliminar_grado}" eliminado.', 'success')
            return redirect(url_for('colegio.plan_estudios'))

        try:
            g_form = request.form.getlist('grado[]')
            m_form = request.form.getlist('materia_id[]')
            h_form = request.form.getlist('horas[]')
            planes_colegio = PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id).all()

            for i in range(len(g_form)):
                g = g_form[i]
                mid_raw = m_form[i] if i < len(m_form) else ''
                try:
                    mid = int(mid_raw)
                except (TypeError, ValueError):
                    continue
                h = int(h_form[i]) if i < len(h_form) and str(h_form[i]).strip() != '' else 0
                gk = _grado_key(g)
                plan = next((p for p in planes_colegio if _grado_key(p.grado) == gk and p.materia_id == mid), None)

                if h > 0:
                    if plan:
                        plan.horas_semanales = h
                        plan.activo = True
                        if not plan.grado:
                            plan.grado = g
                    else:
                        plan = PlanEstudios(colegio_id=current_user.colegio_id, grado=g, materia_id=mid,
                                            horas_semanales=h, activo=True)
                        db.session.add(plan)
                        planes_colegio.append(plan)
                else:
                    if plan:
                        db.session.delete(plan)
                        planes_colegio.remove(plan)

            _guardar_max_horas_plan_desde_form(current_user.colegio_id, request.form)
            db.session.commit()
            flash('Plan de estudios actualizado.', 'success')
            return redirect(url_for('colegio.plan_estudios'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error: {str(e)}', 'danger')

    # --- PREPARAR DATOS PARA TEMPLATE ---
    def get_std_materias(nivel):
        ids = [x[0] for x in
               db.session.query(NivelMateria.materia_id).filter_by(nivel_educativo=nivel, activo=True).all()]
        mats = Materia.query.filter(Materia.id.in_(ids)).order_by(Materia.nombre).all() if ids else todas_materias
        return mats

    materias_preescolar = get_std_materias('Preescolar')
    materias_primaria = get_std_materias('Primaria')
    materias_bachillerato = get_std_materias('Bachillerato')
    materias_media = get_std_materias('Media')

    materias_por_nivel = {}
    # PE: misma lista de columnas para header y filas (evita desalineación TOTAL)
    pe_ids = {m.id for m in materias_pe}
    for g in grados_programas_especiales:
        gk = _grado_key(g)
        pe_ids.update(materias_ids_por_grado.get(gk, set()))
    materias_pe_header = Materia.query.filter(Materia.id.in_(list(pe_ids))).order_by(Materia.nombre).all() if pe_ids else (materias_pe if materias_pe else todas_materias)
    for g in grados_programas_especiales:
        materias_por_nivel[g] = materias_pe_header
    for g in grados_otras_modalidades:
        materias_por_nivel[g] = materias_para_grado(g, materias_mod)

    def total_visible(grado_label, materias_lista):
        gk = _grado_key(grado_label)
        return sum(int(plan_dict.get((gk, m.id), 0) or 0) for m in materias_lista)

    plan_totales = {}
    for g in ['Pre-jardín', 'Jardín', 'Transición']:
        plan_totales[_grado_key(g)] = total_visible(g, materias_preescolar)
    for g in ['1°', '2°', '3°', '4°', '5°']:
        plan_totales[_grado_key(g)] = total_visible(g, materias_primaria)
    for g in ['6°', '7°', '8°', '9°']:
        plan_totales[_grado_key(g)] = total_visible(g, materias_bachillerato)
    for g in ['10°', '11°']:
        plan_totales[_grado_key(g)] = total_visible(g, materias_media)
    for g in grados_programas_especiales:
        plan_totales[_grado_key(g)] = total_visible(g, materias_pe_header)
    for g in grados_otras_modalidades:
        plan_totales[_grado_key(g)] = total_visible(g, materias_por_nivel.get(g, materias_mod))

    contexto = dict(
        materias=todas_materias,
        materias_por_nivel=materias_por_nivel,
        grados_estandar=grados_estandar,
        grados_programas_especiales=grados_programas_especiales,
        grados_otras_modalidades=grados_otras_modalidades,
        plan_dict=plan_dict,
        plan_totales=plan_totales,
        grado_key=_grado_key,
        materias_preescolar=materias_preescolar,
        materias_primaria=materias_primaria,
        materias_bachillerato=materias_bachillerato,
        materias_media=materias_media,
        materias_programas_especiales=materias_pe_header,
        materias_modalidades=materias_mod,
        max_horas_dict=_cargar_max_horas_plan(current_user.colegio_id),
    )

    if current_user.rol == 'coordinador':
        contexto['layout'] = "coordinador/coordinador_base.html"

    return render_template('colegio/plan_estudios.html', **contexto)

@colegio_bp.route('/materias')
@login_required
@requiere_permiso('secretaria.ver_materias')
def lista_materias():
    return render_template('colegio/materias.html', materias=Materia.query.order_by(Materia.nombre).all())


@colegio_bp.route('/materias/nueva', methods=['GET', 'POST'])
@login_required
def nueva_materia():
    if request.method == 'POST':
        nombre = request.form.get('nombre', '').strip()
        if not nombre:
            flash('Nombre obligatorio', 'danger')
            return redirect(url_for('colegio.nueva_materia'))
        if Materia.query.filter_by(nombre=nombre).first():
            flash('Materia ya existe', 'warning')
            return redirect(url_for('colegio.nueva_materia'))
        db.session.add(Materia(nombre=nombre))
        db.session.commit()
        flash(f'Materia "{nombre}" creada', 'success')
        return redirect(url_for('colegio.lista_materias'))
    return render_template('colegio/formulario_materia.html', materia=None)


@colegio_bp.route('/materias/<int:id>/editar', methods=['GET', 'POST'])
@login_required
def editar_materia(id):
    materia = Materia.query.get_or_404(id)
    if request.method == 'POST':
        nuevo_nombre = request.form.get('nombre', '').strip()
        if not nuevo_nombre:
            flash('Nombre obligatorio', 'danger')
            return redirect(url_for('colegio.editar_materia', id=id))
        if Materia.query.filter(Materia.nombre == nuevo_nombre, Materia.id != id).first():
            flash('Nombre ya existe', 'warning')
            return redirect(url_for('colegio.editar_materia', id=id))
        materia.nombre = nuevo_nombre
        db.session.commit()
        flash(f'Materia "{nuevo_nombre}" actualizada', 'success')
        return redirect(url_for('colegio.lista_materias'))
    return render_template('colegio/formulario_materia.html', materia=materia)


@colegio_bp.route('/materias/<int:id>/eliminar', methods=['POST'])
@login_required
def eliminar_materia(id):
    materia = Materia.query.get_or_404(id)
    if PlanEstudios.query.filter_by(materia_id=id).first() or GrupoMateria.query.filter_by(materia_id=id).first():
        flash('No se puede eliminar: está en uso', 'danger')
        return redirect(url_for('colegio.lista_materias'))
    nombre = materia.nombre
    db.session.delete(materia)
    db.session.commit()
    flash(f'Materia "{nombre}" eliminada', 'success')
    return redirect(url_for('colegio.lista_materias'))



@colegio_bp.route('/configurar-materias-por-nivel', methods=['GET', 'POST'])
@login_required
def configurar_materias_nivel():
    if request.method == 'POST':
        try:
            nivel = request.form.get('nivel')
            campo_materias = f'materia_ids_{nivel.lower().replace(" ", "_").replace("é", "e").replace("í", "i")}'
            materia_ids = request.form.getlist(campo_materias)

            # Eliminar asignaciones anteriores de este nivel
            NivelMateria.query.filter_by(nivel_educativo=nivel).delete()

            # Crear nuevas asignaciones
            for idx, mid in enumerate(materia_ids):
                if mid:
                    db.session.add(NivelMateria(
                        nivel_educativo=nivel,
                        materia_id=int(mid),
                        orden=idx,
                        activo=True
                    ))

            # 🆕 CORRECCIÓN CRÍTICA: Si es "Programas Especiales", sincronizar con plan_estudios
            if nivel == 'Programas Especiales':
                # Obtener todos los grados personalizados que sean programas especiales
                palabras_especiales = ['aceleración', 'brújula', 'refuerzo', 'integración', 'especial']
                grados_existentes = db.session.query(PlanEstudios.grado).filter(
                    PlanEstudios.colegio_id == current_user.colegio_id,
                    ~PlanEstudios.grado.in_(
                        ['Pre-jardín', 'Jardín', 'Transición', '1°', '2°', '3°', '4°', '5°', '6°', '7°', '8°', '9°',
                         '10°', '11°'])
                ).distinct().all()

                grados_especiales = [g[0] for g in grados_existentes
                                     if any(p in g[0].lower() for p in palabras_especiales)]

                # Para cada grado especial, asegurar que tenga registros en plan_estudios
                for grado_nombre in grados_especiales:
                    for mid in materia_ids:
                        if mid:
                            existe = PlanEstudios.query.filter_by(
                                colegio_id=current_user.colegio_id,
                                grado=grado_nombre,
                                materia_id=int(mid)
                            ).first()

                            if not existe:
                                db.session.add(PlanEstudios(
                                    colegio_id=current_user.colegio_id,
                                    grado=grado_nombre,
                                    materia_id=int(mid),
                                    horas_semanales=0,
                                    activo=True
                                ))

            db.session.commit()
            flash(f'Materias del nivel "{nivel}" actualizadas correctamente.', 'success')
            return redirect(url_for('colegio.configurar_materias_nivel'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar: {str(e)}', 'danger')

    niveles = ['Preescolar', 'Primaria', 'Bachillerato', 'Media', 'Modalidades', 'Programas Especiales']
    todas_materias = Materia.query.order_by(Materia.nombre).all()
    materias_por_nivel = {}

    for nivel in niveles:
        nm_list = NivelMateria.query.filter_by(nivel_educativo=nivel, activo=True).order_by(NivelMateria.orden).all()
        materias_por_nivel[nivel] = [nm.materia for nm in nm_list]

    return render_template('colegio/configurar_materias_nivel.html',
                           niveles=niveles,
                           todas_materias=todas_materias,
                           materias_por_nivel=materias_por_nivel)


# ==========================================================
# GESTIÓN DE CARGA ACADÉMICA (REFACTORIZADO Y DEFINITIVO)
# ==========================================================


def _detectar_nivel_carga(grado_raw):
    grado_limpio = _grado_key(grado_raw)
    if any(kw in grado_limpio for kw in ['aceleración', 'aceleracion', 'brújula', 'brujula', 'refuerzo', 'integración', 'integracion', 'especial']):
        return 'PROGRAMAS ESPECIALES'
    if any(kw in grado_limpio for kw in ['jardín', 'jardin', 'transición', 'transicion', 'preescolar', 'kinder', 'párvulo', 'parvulo', 'pre-jardin', 'prejardin']):
        return 'PREESCOLAR'
    match = re.match(r'^(\d+)', grado_limpio)
    if not match:
        return 'OTRAS MODALIDADES'
    numero = int(match.group(1))
    if 1 <= numero <= 5:
        return 'PRIMARIA'
    elif 6 <= numero <= 9:
        return 'BACHILLERATO'
    elif 10 <= numero <= 11:
        return 'MEDIA ACADÉMICA'
    return 'OTRAS MODALIDADES'
def _cargar_datos_carga_academica(sede_id=None, jornada_id=None, grado_url=None):
    """
    Función auxiliar centralizada para cargar TODOS los datos necesarios
    para la vista de carga académica. Se usa tanto en GET como en POST exitoso.
    """
    from app.models.grupo_materia import GrupoMateria
    from app.models.plan_estudios import PlanEstudios
    import re

    colegio_id = current_user.colegio_id

    grado_url_key = _grado_key(grado_url)

    # 1. Obtener grupos con filtros
    grupos_query = Grupo.query.filter_by(colegio_id=colegio_id, activo=True)
    if sede_id:
        grupos_query = grupos_query.filter_by(sede_id=sede_id)
    if jornada_id:
        grupos_query = grupos_query.filter_by(jornada_id=jornada_id)

    grupos = grupos_query.order_by(Grupo.grado, Grupo.nombre).all()
    if grado_url_key:
        grupos = [g for g in grupos if _grado_key(g.grado) == grado_url_key]

    # 2. Detectar nivel automáticamente basado en el NÚMERO del grado o palabras clave
    detectar_nivel = _detectar_nivel_carga

    # 3. Agrupar grupos por nivel detectado
    grupos_por_nivel = {}
    for g in grupos:
        nivel = detectar_nivel(g.grado)
        if nivel not in grupos_por_nivel:
            grupos_por_nivel[nivel] = []
        grupos_por_nivel[nivel].append(g)

    # 4. Para cada nivel, obtener sus materias y horas del plan
    datos_por_nivel = {}
    horas_plan_dict = {}
    plan_items_colegio = PlanEstudios.query.filter_by(colegio_id=colegio_id, activo=True).all()

    for nivel, grupos_nivel in grupos_por_nivel.items():
        todos_materia_ids = set()
        for g in grupos_nivel:
            gk = _grado_key(g.grado)
            ids = [p.materia_id for p in plan_items_colegio
                   if _grado_key(p.grado) == gk and int(p.horas_semanales or 0) > 0]
            todos_materia_ids.update(ids)

        materias_nivel = Materia.query.filter(Materia.id.in_(list(todos_materia_ids))).order_by(
            Materia.nombre).all() if todos_materia_ids else []

        for g in grupos_nivel:
            gk = _grado_key(g.grado)
            for p in plan_items_colegio:
                if _grado_key(p.grado) == gk and int(p.horas_semanales or 0) > 0:
                    horas_plan_dict[(g.grado, p.materia_id)] = int(p.horas_semanales)

        datos_por_nivel[nivel] = {'grupos': grupos_nivel, 'materias': materias_nivel}

    # 5. Datos complementarios
    docentes = Docente.query.filter_by(colegio_id=colegio_id, activo=True).order_by(Docente.nombre).all()
    cargas_docentes = cargas_docentes_colegio(colegio_id)

    grupo_ids = [g.id for g in grupos]
    asignaciones = GrupoMateria.query.filter(
        GrupoMateria.grupo_id.in_(grupo_ids),
        GrupoMateria.activo == True
    ).all() if grupo_ids else []

    asignaciones_dict = {(a.grupo_id, a.materia_id): a.docente_id for a in asignaciones}

    sedes = Sede.query.filter_by(colegio_id=colegio_id, activo=True).order_by(Sede.nombre).all()
    jornadas = Jornada.query.filter_by(colegio_id=colegio_id, activo=True).order_by(Jornada.nombre).all()
    # grados_unicos se basa en todos los grupos activos del colegio para no perder opciones al filtrar
    todos_grupos_colegio = Grupo.query.filter_by(colegio_id=colegio_id, activo=True).all()
    grados_unicos = sorted(list(set([g.grado for g in todos_grupos_colegio])))
    grupo_nivel_map = {g.id: detectar_nivel(g.grado) for g in grupos}

    return {
        'datos_por_nivel': datos_por_nivel,
        'docentes': docentes,
        'asignaciones_dict': asignaciones_dict,
        'sedes': sedes,
        'jornadas': jornadas,
        'grados_unicos': grados_unicos,
        'horas_plan_dict': horas_plan_dict,
        'grado_key': _grado_key,
        'grupos_filtrados_count': len(grupos),
        'grupo_nivel_map': grupo_nivel_map,
        'cargas_docentes': cargas_docentes,
        'limite_horas_docente': LIMITE_HORAS_DOCENTE_SEMANAL,
    }


@colegio_bp.route('/carga-academica')
@login_required
def gestion_carga_academica():
    """Vista GET: muestra la tabla de carga académica"""
    sede_id = request.args.get('sede_id', type=int)
    jornada_id = request.args.get('jornada_id', type=int)
    grado_url = request.args.get('grado', '').strip()

    data = _cargar_datos_carga_academica(sede_id, jornada_id, grado_url)

    return render_template(
        'colegio/carga_academica.html',
        current_sede_id=sede_id,
        current_jornada_id=jornada_id,
        current_grado=grado_url,
        auto_completar_horario=False,
        resumen_auto_horario=[],
        **data
    )


def _guardar_y_autocompletar_carga(grupos, form, auto_completar=True):
    """Guarda carga para grupos dados y ejecuta auto-completado post-commit.

    Retorna (ok, cambios, resumen_auto, total_creadas_auto, error_msg).
    No hace rollback de carga por fallo de auto-completado.
    """
    todas_las_materias = Materia.query.all()
    nuevas_asignaciones = {}

    for grupo in grupos:
        for materia in todas_las_materias:
            doc_id = form.get(f'docente_{grupo.id}_{materia.id}', type=int)
            horas = form.get(f'horas_{grupo.id}_{materia.id}', 0, type=int)
            if doc_id and horas > 0:
                nuevas_asignaciones[(grupo.id, materia.id)] = {
                    'docente_id': doc_id, 'horas': horas,
                    'grupo': grupo, 'materia': materia
                }

    plan_items_colegio = PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    plan_por_grado = {}
    for p in plan_items_colegio:
        gk = _grado_key(p.grado)
        plan_por_grado.setdefault(gk, []).append(p)

    horas_por_grupo = {}
    for (g_id, _m_id), data in nuevas_asignaciones.items():
        horas_por_grupo[g_id] = horas_por_grupo.get(g_id, 0) + int(data['horas'])

    errores_grupo = []
    for grupo in grupos:
        h_asignadas = horas_por_grupo.get(grupo.id, 0)
        gk = _grado_key(grupo.grado)
        plan_items = plan_por_grado.get(gk, [])
        h_plan = sum(int(p.horas_semanales or 0) for p in plan_items)
        if h_asignadas > h_plan:
            sede_nombre = grupo.sede.nombre if getattr(grupo, 'sede', None) else 'Sin sede'
            jornada_nombre = grupo.jornada.nombre if getattr(grupo, 'jornada', None) else 'Sin jornada'
            errores_grupo.append(
                f"Grupo {grupo.grado}{grupo.nombre} ({sede_nombre} / {jornada_nombre}, ID {grupo.id}): Plan={h_plan}h, Asignadas={h_asignadas}h"
            )
    if errores_grupo:
        return False, 0, [], 0, "⚠️ Error: Horas exceden el Plan de Estudios por grupo. Detalles: " + "; ".join(errores_grupo)

    horas_por_docente = {}
    for (_g_id, _m_id), data in nuevas_asignaciones.items():
        horas_por_docente[data['docente_id']] = horas_por_docente.get(data['docente_id'], 0) + int(data['horas'])
    docentes_excedidos = []
    for doc_id, total_h in horas_por_docente.items():
        if total_h > 22:
            doc = Docente.query.get(doc_id)
            docentes_excedidos.append(
                f"{doc.nombre if doc else 'Desconocido'}: {total_h}h (excede por {total_h - 22}h)")
    if docentes_excedidos:
        return False, 0, [], 0, f"⚠️ Error: Docentes exceden 22h semanales. Detalles: {'; '.join(docentes_excedidos)}"

    cambios = 0
    grupos_afectados_ids = set()
    for grupo in grupos:
        gk = _grado_key(grupo.grado)
        ids_validos = set(p.materia_id for p in plan_por_grado.get(gk, []) if int(p.horas_semanales or 0) > 0)
        for materia in todas_las_materias:
            if materia.id not in ids_validos:
                continue
            doc_id = form.get(f'docente_{grupo.id}_{materia.id}', type=int)
            horas = form.get(f'horas_{grupo.id}_{materia.id}', 0, type=int)
            asignacion = GrupoMateria.query.filter_by(grupo_id=grupo.id, materia_id=materia.id, activo=True).first()
            if doc_id and horas > 0:
                if asignacion:
                    if asignacion.docente_id != doc_id or asignacion.horas_semanales != horas:
                        asignacion.docente_id = doc_id
                        asignacion.horas_semanales = horas
                        cambios += 1
                        grupos_afectados_ids.add(grupo.id)
                else:
                    db.session.add(GrupoMateria(
                        grupo_id=grupo.id, materia_id=materia.id,
                        docente_id=doc_id, horas_semanales=horas, activo=True
                    ))
                    cambios += 1
                    grupos_afectados_ids.add(grupo.id)
            elif asignacion:
                asignacion.activo = False
                cambios += 1
                grupos_afectados_ids.add(grupo.id)

    db.session.commit()

    resumen_auto = []
    total_creadas_auto = 0
    if auto_completar:
        # Siempre intentar completar faltantes en los grupos del alcance guardado.
        grupos_para_auto = [g.id for g in grupos]
        try:
            resultados_auto = auto_completar_horarios_grupos(grupos_para_auto, current_user.colegio_id, modo='completar')
            for r in resultados_auto:
                resumen_auto.append(r.to_dict())
                total_creadas_auto += int(r.creadas or 0)
        except Exception as e_auto:
            db.session.rollback()
            return True, cambios, [], 0, f"⚠️ Carga guardada, pero el auto-completado de horario falló: {str(e_auto)}"

    return True, cambios, resumen_auto, total_creadas_auto, None


@colegio_bp.route('/carga-academica/celda', methods=['POST'])
@login_required
def guardar_celda_carga_academica():
    """Autosave de una celda de carga académica y auto-completado del grupo."""
    grupo_id = request.form.get('grupo_id', type=int)
    materia_id = request.form.get('materia_id', type=int)
    docente_id = request.form.get('docente_id', type=int)
    horas = request.form.get('horas', 0, type=int)

    if not grupo_id or not materia_id:
        return jsonify({'ok': False, 'error': 'grupo_id y materia_id son requeridos.'}), 400

    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id, activo=True).first()
    if not grupo:
        return jsonify({'ok': False, 'error': 'Grupo no encontrado o inactivo.'}), 404

    plan_items = PlanEstudios.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    gk = _grado_key(grupo.grado)
    ids_validos = set(p.materia_id for p in plan_items if _grado_key(p.grado) == gk and int(p.horas_semanales or 0) > 0)
    if materia_id not in ids_validos:
        return jsonify({'ok': False, 'error': 'La materia no pertenece al plan activo del grado.'}), 400

    try:
        asignacion = GrupoMateria.query.filter_by(grupo_id=grupo.id, materia_id=materia_id, activo=True).first()
        cambio = False
        if docente_id and horas > 0:
            if asignacion:
                if asignacion.docente_id != docente_id or asignacion.horas_semanales != horas:
                    asignacion.docente_id = docente_id
                    asignacion.horas_semanales = horas
                    cambio = True
            else:
                db.session.add(GrupoMateria(grupo_id=grupo.id, materia_id=materia_id, docente_id=docente_id, horas_semanales=horas, activo=True))
                cambio = True
        elif asignacion:
            asignacion.activo = False
            cambio = True

        db.session.flush()
        gms_activas = GrupoMateria.query.filter_by(grupo_id=grupo.id, activo=True).all()
        total_horas = sum(int(gm.horas_semanales or 0) for gm in gms_activas)
        h_plan = sum(int(p.horas_semanales or 0) for p in plan_items if _grado_key(p.grado) == gk)
        if total_horas > h_plan:
            db.session.rollback()
            return jsonify({'ok': False, 'error': f'Horas del grupo exceden el plan ({total_horas}h > {h_plan}h).'}), 400

        if docente_id and horas > 0:
            total_doc = db.session.query(func.coalesce(func.sum(GrupoMateria.horas_semanales), 0)).filter(
                GrupoMateria.docente_id == docente_id,
                GrupoMateria.activo == True
            ).join(Grupo, GrupoMateria.grupo_id == Grupo.id).filter(Grupo.colegio_id == current_user.colegio_id).scalar() or 0
            if int(total_doc) > 22:
                db.session.rollback()
                doc = Docente.query.get(docente_id)
                return jsonify({'ok': False, 'error': f"El docente {doc.nombre if doc else docente_id} excede 22h ({int(total_doc)}h)."}), 400

        db.session.commit()

        contraste = contraste_horario_vs_carga(grupo, current_user.colegio_id)
        resumen = {
            'grupo_id': grupo.id,
            'grupo_nombre': f"{grupo.grado}{grupo.nombre}",
            'nivel': _detectar_nivel_carga(grupo.grado),
            'creadas': 0,
            'conflictos': [],
            'advertencias': [],
            'meta': {
                'horas_faltantes': contraste.get('horas_faltantes', []),
                'docentes_pendientes': contraste.get('docentes_pendientes', []),
                'faltantes_total': contraste.get('faltantes_total', 0),
                'excesos_total': contraste.get('excesos_total', 0),
                'clases_desfasadas': contraste.get('clases_desfasadas', 0),
                'clases_huerfanas': contraste.get('clases_desfasadas', 0),
                'horas_exceso': contraste.get('horas_exceso', []),
            }
        }
        return jsonify({'ok': True, 'cambio': cambio, 'resumen': resumen})
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500


@colegio_bp.route('/carga-academica/redistribuir/<int:grupo_id>', methods=['POST'])
@login_required
def redistribuir_carga_horario(grupo_id):
    """Acción directa inline: libera huerfanas inactivas y reintenta auto-completar."""
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id, activo=True).first()
    if not grupo:
        return jsonify({'ok': False, 'error': 'Grupo no encontrado o inactivo.'}), 404
    try:
        resultado = redistribuir_horario_grupo(grupo.id, current_user.colegio_id)
        return jsonify(resultado)
    except Exception as e:
        db.session.rollback()
        return jsonify({'ok': False, 'error': str(e)}), 500


@colegio_bp.route('/carga-academica/guardar', methods=['POST'])
@login_required
def guardar_carga_academica():
    """Guarda asignaciones y auto-completa horarios faltantes (post-commit, no destructivo)."""
    sede_id = request.form.get('sede_id', type=int)
    jornada_id = request.form.get('jornada_id', type=int)
    grado_url = request.form.get('grado', '').strip()
    filtros_redirect = {
        'sede_id': sede_id if sede_id else None,
        'jornada_id': jornada_id if jornada_id else None,
        'grado': grado_url if grado_url else None,
    }
    try:
        grupos_query = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
        if sede_id:
            grupos_query = grupos_query.filter_by(sede_id=sede_id)
        if jornada_id:
            grupos_query = grupos_query.filter_by(jornada_id=jornada_id)
        grupos = grupos_query.order_by(Grupo.grado, Grupo.nombre).all()
        grado_url_key = _grado_key(grado_url)
        if grado_url_key:
            grupos = [g for g in grupos if _grado_key(g.grado) == grado_url_key]

        ok, cambios, resumen_auto, total_creadas_auto, error_msg = _guardar_y_autocompletar_carga(
            grupos, request.form, auto_completar=False
        )
        if not ok:
            flash(error_msg, 'danger')
            return redirect(url_for('colegio.gestion_carga_academica', **filtros_redirect))
        if error_msg:
            flash(error_msg, 'warning')

        resumen_visible = []
        grupos_con_pendientes = 0
        for g in grupos:
            contraste = contraste_horario_vs_carga(g, current_user.colegio_id)
            meta = {
                'horas_faltantes': contraste.get('horas_faltantes', []),
                'docentes_pendientes': contraste.get('docentes_pendientes', []),
                'faltantes_total': contraste.get('faltantes_total', 0),
                'excesos_total': contraste.get('excesos_total', 0),
                'clases_desfasadas': contraste.get('clases_desfasadas', 0),
                'clases_huerfanas': contraste.get('clases_desfasadas', 0),
                'horas_exceso': contraste.get('horas_exceso', []),
            }
            if meta['faltantes_total'] or meta['excesos_total'] or meta['clases_desfasadas']:
                grupos_con_pendientes += 1
                resumen_visible.append({
                    'grupo_id': g.id,
                    'grupo_nombre': f"{g.grado}{g.nombre}",
                    'nivel': _detectar_nivel_carga(g.grado),
                    'creadas': 0,
                    'advertencias': [],
                    'conflictos': [],
                    'asignaciones': [],
                    'meta': meta,
                })

        if grupos_con_pendientes:
            flash(f'✅ Carga guardada: {cambios} cambio(s). {grupos_con_pendientes} grupo(s) con diferencias frente al horario. Revisa el resumen.', 'warning')
        else:
            flash(f'✅ Carga guardada: {cambios} cambio(s). Horario alineado con la asignación académica.', 'success')

        data = _cargar_datos_carga_academica(sede_id, jornada_id, grado_url)
        return render_template(
            'colegio/carga_academica.html',
            current_sede_id=sede_id,
            current_jornada_id=jornada_id,
            current_grado=grado_url,
            auto_completar_horario=True,
            resumen_auto_horario=resumen_visible,
            **data
        )

    except Exception as e:
        db.session.rollback()
        flash(f' Error al guardar: {str(e)}', 'danger')
        return redirect(url_for('colegio.gestion_carga_academica', **filtros_redirect))


# ==========================================================
# CONFIGURACIÓN DE PERIODOS ACADÉMICOS (ESTRUCTURA INSTITUCIONAL)
# Permite al Rector definir cuántos periodos tiene el colegio
# ==========================================================

@colegio_bp.route("/configurar-periodos", methods=["GET", "POST"])
@login_required
def configurar_periodos():
    """Vista CRUD para gestionar la estructura de periodos del colegio."""
    if not current_user.es_admin_colegio:
        abort(403)

    from app.models.periodo_academico import PeriodoAcademico

    # GET: Listar periodos existentes
    periodos = PeriodoAcademico.query.filter_by(
        colegio_id=current_user.colegio_id
    ).order_by(PeriodoAcademico.anio.desc(), PeriodoAcademico.orden).all()

    # POST: Crear nuevo periodo
    if request.method == "POST":
        nombre = request.form.get('nombre', '').strip()
        anio = request.form.get('anio', type=int)
        fecha_inicio = request.form.get('fecha_inicio')
        fecha_fin = request.form.get('fecha_fin')
        orden = request.form.get('orden', type=int)

        if all([nombre, anio, fecha_inicio, fecha_fin, orden]):
            # Validar que no exista otro periodo con mismo nombre/año/orden
            existe = PeriodoAcademico.query.filter_by(
                colegio_id=current_user.colegio_id,
                anio=anio,
                orden=orden
            ).first()

            if existe:
                flash(f"Ya existe un periodo #{orden} para el año {anio}", "danger")
            else:
                nuevo = PeriodoAcademico(
                    colegio_id=current_user.colegio_id,
                    nombre=nombre, anio=anio, orden=orden,
                    fecha_inicio=fecha_inicio, fecha_fin=fecha_fin,
                    activo=True
                )
                db.session.add(nuevo)
                db.session.commit()
                flash(f"Periodo '{nombre}' configurado exitosamente", "success")
        else:
            flash("Complete todos los campos obligatorios", "danger")

        return redirect(url_for('colegio.configurar_periodos'))

    return render_template("colegio/configurar_periodos.html", periodos=periodos)


@colegio_bp.route("/eliminar-periodo/<int:id>", methods=["POST"])
@login_required
def eliminar_periodo(id):
    """Elimina un periodo solo si no tiene datos asociados."""
    if not current_user.es_admin_colegio:
        abort(403)

    from app.models.periodo_academico import PeriodoAcademico
    from app.models.evaluacion_estudiante import EvaluacionEstudiante

    p = PeriodoAcademico.query.filter_by(
        id=id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    # 🔒 SEGURIDAD: Bloquear eliminación si hay calificaciones
    tiene_notas = EvaluacionEstudiante.query.filter_by(periodo_id=p.id).first()

    if tiene_notas:
        flash("⚠️ No se puede eliminar: existen calificaciones registradas en este periodo.", "danger")
    else:
        db.session.delete(p)
        db.session.commit()
        flash("Periodo eliminado correctamente", "success")

    return redirect(url_for('colegio.configurar_periodos'))


@colegio_bp.route('/editar-periodo/<int:id>', methods=['POST'])
@login_required
def editar_periodo(id):
    """Edita las fechas de un periodo académico."""
    if not current_user.es_admin_colegio:
        abort(403)

    from app.models.periodo_academico import PeriodoAcademico

    p = PeriodoAcademico.query.filter_by(
        id=id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    fecha_inicio_raw = (request.form.get('fecha_inicio') or '').strip()
    fecha_fin_raw = (request.form.get('fecha_fin') or '').strip()

    if not fecha_inicio_raw or not fecha_fin_raw:
        flash("Debe diligenciar fecha de inicio y fecha de fin.", "danger")
        return redirect(url_for('colegio.configurar_periodos'))

    try:
        fecha_inicio = datetime.strptime(fecha_inicio_raw, '%Y-%m-%d').date()
        fecha_fin = datetime.strptime(fecha_fin_raw, '%Y-%m-%d').date()
    except ValueError:
        flash("Formato de fecha inválido. Use AAAA-MM-DD.", "danger")
        return redirect(url_for('colegio.configurar_periodos'))

    if fecha_inicio > fecha_fin:
        flash("La fecha de inicio no puede ser mayor que la fecha de fin.", "danger")
        return redirect(url_for('colegio.configurar_periodos'))

    p.fecha_inicio = fecha_inicio
    p.fecha_fin = fecha_fin
    db.session.commit()
    flash('Fechas del periodo actualizadas correctamente', 'success')
    return redirect(url_for('colegio.configurar_periodos'))


# ==========================================================
# GESTIÓN DE PERIODOS ACADÉMICOS (EXCLUSIVO: HABILITACIÓN DE EDICIÓN)
# El Rector SOLO abre/cierra ventanas de edición. NO crea periodos.
# ==========================================================

@colegio_bp.route("/administrar-periodos")
@login_required
def administrar_periodos():
    """Vista exclusiva del Rector/Admin Colegio para habilitar edición."""
    if not current_user.es_admin_colegio:
        abort(403)

    from app.models.periodo_academico import PeriodoAcademico
    from app.models.configuracion_periodo import ConfiguracionPeriodo

    periodos = PeriodoAcademico.query.filter_by(
        colegio_id=current_user.colegio_id
    ).order_by(PeriodoAcademico.anio.desc(), PeriodoAcademico.orden).all()

    # Sincronizar configuraciones (crear si no existen)
    configs = {}
    for p in periodos:
        config = ConfiguracionPeriodo.query.filter_by(periodo_id=p.id).first()
        if not config:
            config = ConfiguracionPeriodo(
                colegio_id=current_user.colegio_id,
                periodo_id=p.id,
                estado='CERRADO',
                permite_editar_competencias=False,
                permite_editar_notas=False
            )
            db.session.add(config)
        configs[p.id] = config
    db.session.commit()

    return render_template("colegio/administrar_periodos.html", periodos=periodos, configs=configs)


@colegio_bp.route("/api/periodo/toggle-edicion", methods=["POST"])
@login_required
def toggle_edicion_periodo():
    """Endpoint AJAX para habilitar/deshabilitar edición en un periodo."""
    if not current_user.es_admin_colegio:
        return jsonify({"error": "No autorizado"}), 403

    from app.models.configuracion_periodo import ConfiguracionPeriodo
    from datetime import datetime

    data = request.get_json()
    config = ConfiguracionPeriodo.query.filter_by(
        periodo_id=data['periodo_id'],
        colegio_id=current_user.colegio_id
    ).first_or_404()

    try:
        if data['tipo'] == 'competencias':
            config.permite_editar_competencias = data['activo']
            config.estado = 'ABIERTO' if data['activo'] else 'CERRADO'
            if data['activo']:
                config.fecha_apertura = datetime.now()
        elif data['tipo'] == 'notas':
            config.permite_editar_notas = data['activo']

        db.session.commit()
        return jsonify({"success": True})
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


# ════════════════════════════════════════════════════════════════
# API: DOCENTES POR SEDE (para fetch dinámico en formularios)
# ════════════════════════════════════════════════════════════════

@colegio_bp.route('/api/sedes/<int:sede_id>/docentes', methods=['GET'])
@login_required
def api_docentes_por_sede(sede_id):
    """
    Endpoint AJAX para obtener docentes activos de una sede específica.
    Retorna JSON compatible con el fetch del frontend.
    """
    # Validación de seguridad: verificar que la sede pertenezca al colegio del usuario
    sede = Sede.query.filter_by(
        id=sede_id,
        colegio_id=current_user.colegio_id
    ).first_or_404()

    # Consulta optimizada: solo docentes activos de esa sede
    docentes = Docente.query.filter_by(
        sede_id=sede_id,
        colegio_id=current_user.colegio_id,
        activo=True
    ).order_by(Docente.nombre).all()

    # Serialización limpia para JSON
    data = [
        {'id': d.id, 'nombre': f"{d.nombre or ''} {(d.apellido or '')}".strip()}
        for d in docentes
    ]

    return jsonify(data)


# ════════════════════════════════════════════════════════════════
# USUARIOS OPERATIVOS: SECRETARIAS Y PORTEROS
# ════════════════════════════════════════════════════════════════

@colegio_bp.route("/usuarios-operativos")
@login_required
def lista_usuarios_operativos_ruta():
    # El admin siempre pasa. La secretaria necesita al menos un permiso de "ver".
    if not current_user.es_admin_colegio:
        permisos_ver = [
            "secretaria.ver_porteros",
            "secretaria.ver_profesional_piar",
            "secretaria.ver_psicologos",
        ]
        if not any(tiene_permiso(current_user, p) for p in permisos_ver):
            abort(403)

    rol_filtro = request.args.get("rol")
    if rol_filtro not in ROLES_PERMITIDOS:
        rol_filtro = None

    usuarios = listar_usuarios_operativos(
        colegio_id=current_user.colegio_id,
        rol=rol_filtro,
    )

    total_secretarias = Usuario.query.filter_by(
        colegio_id=current_user.colegio_id,
        rol="secretaria",
        is_active=True,
    ).count()

    total_porteros = Usuario.query.filter_by(
        colegio_id=current_user.colegio_id,
        rol="portero",
        is_active=True,
    ).count()

    total_profesional_piar = Usuario.query.filter_by(
        colegio_id=current_user.colegio_id,
        rol="profesional_piar",
        is_active=True,
    ).count()

    total_psicologos = Usuario.query.filter_by(
        colegio_id=current_user.colegio_id,
        rol="psicologo",
        is_active=True,
    ).count()

    return render_template(
        "colegio/usuarios_operativos.html",
        usuarios=usuarios,
        rol_filtro=rol_filtro,
        total_secretarias=total_secretarias,
        total_porteros=total_porteros,
        total_profesional_piar=total_profesional_piar,
        total_psicologos=total_psicologos,
        limite_sin_costo=3,
    )


@colegio_bp.route("/usuarios-operativos/nuevo", methods=["GET", "POST"])
@login_required
def nuevo_usuario_operativo_ruta():
    rol = request.args.get("rol", "secretaria")
    roles_validos = ["secretaria", "portero", "profesional_piar", "psicologo"]

    if rol not in roles_validos:
        flash("Rol no válido", "danger")
        return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

    # 1. Cargar Sedes y definir Títulos
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    titulos = {
        "secretaria": "Nueva Secretaria",
        "portero": "Nuevo Portero",
        "profesional_piar": "Nuevo Profesional PIAR",
        "psicologo": "Nuevo Psicólogo"
    }

    # 2. Calcular Totales (para que las tarjetas del HTML no den error)
    total_secretarias = Usuario.query.filter_by(colegio_id=current_user.colegio_id, rol="secretaria", is_active=True).count()
    total_porteros = Usuario.query.filter_by(colegio_id=current_user.colegio_id, rol="portero", is_active=True).count()
    total_profesional_piar = Usuario.query.filter_by(colegio_id=current_user.colegio_id, rol="profesional_piar", is_active=True).count()
    total_psicologos = Usuario.query.filter_by(colegio_id=current_user.colegio_id, rol="psicologo", is_active=True).count()

    if request.method == "POST":
        try:
            # Captura segura de los 4 campos
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            telefono = request.form.get("telefono", "").strip()
            sede_id = request.form.get("sede_id", "").strip()
            password = request.form.get("password", "").strip()

            # Validación estricta
            if not all([nombre, apellido, documento, email, sede_id, password]):
                flash("Todos los campos obligatorios deben estar completos.", "danger")
                return render_template("colegio/formulario_usuario_operativo.html",
                                       layout="colegio/colegio_base.html", usuario=None, titulo=titulos[rol],
                                       rol_default=rol, sedes=sedes, edit_mode=False,
                                       total_secretarias=total_secretarias, total_porteros=total_porteros,
                                       total_profesional_piar=total_profesional_piar, total_psicologos=total_psicologos,
                                       limite_sin_costo=3)

            # Verificar duplicados
            existente = Usuario.query.filter((Usuario.email == email) | (Usuario.documento == documento)).first()
            if existente:
                flash("El correo electrónico o el documento ya están registrados.", "danger")
                return redirect(url_for("colegio.nuevo_usuario_operativo_ruta", rol=rol))

            # Crear usuario
            nuevo_usuario = Usuario(
                nombre=nombre,
                segundo_nombre=segundo_nombre,
                apellido=apellido,
                segundo_apellido=segundo_apellido,
                documento=documento,
                email=email,
                telefono=telefono,
                password_hash=generate_password_hash(password),
                rol=rol,
                sede_id=int(sede_id),
                colegio_id=current_user.colegio_id,
                is_active=True,
                is_approved=True
            )

            db.session.add(nuevo_usuario)
            db.session.commit()

            flash(f"✅ {titulos[rol]} registrado exitosamente", "success")
            return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

        except Exception as e:
            db.session.rollback()
            print(f"ERROR AL CREAR USUARIO OPERATIVO: {str(e)}")
            flash(f"Error técnico al registrar: {str(e)}", "danger")

    # 3. Return final (cuando entras por primera vez o hay un error)
    return render_template("colegio/formulario_usuario_operativo.html",
                           layout="colegio/colegio_base.html", usuario=None, titulo=titulos[rol],
                           rol_default=rol, sedes=sedes, edit_mode=False,
                           total_secretarias=total_secretarias, total_porteros=total_porteros,
                           total_profesional_piar=total_profesional_piar, total_psicologos=total_psicologos,
                           limite_sin_costo=3)






@colegio_bp.route("/dashboard/usuarios-operativos/<int:usuario_id>/editar", methods=["GET", "POST"])
@login_required
def editar_usuario_operativo_ruta(usuario_id):
    usuario = Usuario.query.filter_by(id=usuario_id, colegio_id=current_user.colegio_id).first_or_404()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()

    # Determinar título según rol actual
    titulos = {
        "secretaria": "Editar Secretaria", "portero": "Editar Portero",
        "profesional_piar": "Editar Profesional PIAR", "psicologo": "Editar Psicólogo"
    }
    titulo = titulos.get(usuario.rol, "Editar Usuario Operativo")

    if request.method == "POST":
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS + DOCUMENTO Y TELEFONO
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            telefono = request.form.get("telefono", "").strip()
            sede_id = request.form.get("sede_id")
            is_active = request.form.get("activo") == "on"

            # Lógica para cambio de contraseña
            cambiar_password = request.form.get("cambiar_password") == "on"
            nuevo_documento = request.form.get("nuevo_documento", "").strip()

            # Validaciones básicas
            if not nombre or not apellido or not email or not sede_id:
                flash("Nombre, Apellido, Email y Sede son obligatorios", "danger")
                return render_template("colegio/formulario_usuario_operativo.html",
                                       layout="colegio/colegio_base.html", usuario=usuario, titulo=titulo,
                                       rol_default=usuario.rol, sedes=sedes, edit_mode=True)

            # Verificar duplicados de email (excluyendo al usuario actual)
            if Usuario.query.filter(Usuario.email == email, Usuario.id != usuario.id).first():
                flash("El correo electrónico ya está registrado por otro usuario", "danger")
                return redirect(url_for("colegio.editar_usuario_operativo_ruta", usuario_id=usuario.id))

            # ✅ ACTUALIZACIÓN EXPLÍCITA DE TODOS LOS CAMPOS EN EL MODELO USUARIO
            usuario.nombre = nombre
            usuario.segundo_nombre = segundo_nombre
            usuario.apellido = apellido
            usuario.segundo_apellido = segundo_apellido
            usuario.documento = documento if documento else None
            usuario.email = email
            usuario.telefono = telefono if telefono else None
            usuario.sede_id = int(sede_id) if sede_id else None
            usuario.is_active = is_active

            # Manejo de cambio de contraseña/documento
            if cambiar_password and nuevo_documento:
                # Verificar que el nuevo documento no exista en otro usuario
                if Usuario.query.filter(Usuario.documento == nuevo_documento, Usuario.id != usuario.id).first():
                    flash("El nuevo documento ya está registrado", "danger")
                    return redirect(url_for("colegio.editar_usuario_operativo_ruta", usuario_id=usuario.id))

                usuario.documento = nuevo_documento
                usuario.password_hash = generate_password_hash(nuevo_documento)
                flash("✅ Contraseña reseteada con el nuevo documento", "info")

            db.session.commit()
            flash(f"✅ {titulo.split()[1]} actualizado correctamente", "success")  # Extrae el rol del título
            return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

        except Exception as e:
            db.session.rollback()
            print(f"ERROR AL EDITAR USUARIO OPERATIVO: {str(e)}")
            import traceback;
            traceback.print_exc()
            flash(f"Error técnico al actualizar: {str(e)}", "danger")

    return render_template("colegio/formulario_usuario_operativo.html",
                           layout="colegio/colegio_base.html", usuario=usuario, titulo=titulo,
                           rol_default=usuario.rol, sedes=sedes, edit_mode=True)

@colegio_bp.route("/usuarios-operativos/<int:usuario_id>/eliminar", methods=["POST"])
@login_required
def eliminar_usuario_operativo_ruta(usuario_id):
    if not current_user.es_admin_colegio:
        abort(403)

    usuario = Usuario.query.filter_by(
        id=usuario_id,
        colegio_id=current_user.colegio_id,
    ).first_or_404()

    if usuario.rol not in ROLES_PERMITIDOS:
        flash("Este usuario no es un usuario operativo", "danger")
        return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

    if usuario.id == current_user.id:
        flash("No puedes eliminar tu propio usuario", "danger")
        return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

    try:
        PermisoUsuario.query.filter_by(usuario_id=usuario.id).delete(
            synchronize_session=False
        )
        db.session.delete(usuario)
        db.session.commit()
        flash("Usuario operativo eliminado correctamente", "success")
    except Exception:
        db.session.rollback()
        flash("No se pudo eliminar el usuario operativo", "danger")

    return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))





# ════════════════════════════════════════════════════════════════
# PERMISOS FINOS DE USUARIO (solo admin del colegio)
# ════════════════════════════════════════════════════════════════

@colegio_bp.route("/usuarios-operativos/<int:usuario_id>/permisos", methods=["GET", "POST"])
@login_required
def editar_permisos_usuario_ruta(usuario_id):
    """Ver y editar los permisos finos de un usuario operativo.
    Solo el admin del colegio puede acceder.
    """
    if not current_user.es_admin_colegio:
        abort(403)

    usuario = Usuario.query.filter_by(
        id=usuario_id,
        colegio_id=current_user.colegio_id,
    ).first_or_404()

    if usuario.rol not in ("secretaria", "psicologo", "profesional_piar"):
        flash("Este rol no tiene permisos configurables.", "warning")
        return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))

    if request.method == "POST":
        for clave in CATALOGO.keys():
            valor = request.form.get(clave) == "on"

            permiso = PermisoUsuario.query.filter_by(
                usuario_id=usuario.id,
                clave=clave
            ).first()

            if permiso:
                permiso.valor = valor
            else:
                nuevo_permiso = PermisoUsuario(
                    usuario_id=usuario.id,
                    clave=clave,
                    valor=valor,
                    creado_por=current_user.id
                )
                db.session.add(nuevo_permiso)

        try:
            db.session.commit()
            flash("✅ Permisos actualizados correctamente.", "success")
        except Exception as e:
            db.session.rollback()
            flash(f"Error al guardar los permisos: {str(e)}", "danger")

        return redirect(url_for("colegio.editar_permisos_usuario_ruta", usuario_id=usuario.id))

    # LÓGICA PARA MOSTRAR LA PÁGINA (GET)
    permisos_actuales = {p.clave: p.valor for p in PermisoUsuario.query.filter_by(usuario_id=usuario.id).all()}

    return render_template(
        "colegio/formulario_permisos_usuario.html",
        usuario=usuario,
        permisos_actuales=permisos_actuales,
        catalogo_por_grupo=catalogo_por_grupo()
    )


from weasyprint import HTML
from flask import make_response


@colegio_bp.route("/permiso/ver-planilla/<int:id>")
@login_required
def ver_planilla_admin(id):
    # Buscamos el permiso
    permiso = Permiso.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    docente = permiso.docente

    # Renderizamos la misma plantilla que usa el docente (para verla en pantalla)
    return render_template("docentes/planilla_permiso_pdf.html", permiso=permiso, docente=docente)


@colegio_bp.route("/permiso/imprimir-pdf/<int:id>")
@login_required
def imprimir_permiso_admin(id):
    # Buscamos el permiso
    permiso = Permiso.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    docente = permiso.docente
    colegio = Colegio.query.get(current_user.colegio_id)

    # ✅ EXTRAER DATOS DEL SOLICITANTE (DOCENTE QUE PIDIÓ EL PERMISO)
    sol_nombre = getattr(docente, 'nombre', '') or ''
    sol_seg_nom = getattr(docente, 'segundo_nombre', '') or ''
    sol_apellido = getattr(docente, 'apellido', '') or ''
    sol_seg_ape = getattr(docente, 'segundo_apellido', '') or ''
    sol_doc = getattr(docente, 'documento', '') or 'N/A'

    # ✅ FIRMAS (Seguras contra None)
    firma_sol = f"{sol_nombre} {sol_seg_nom} {sol_apellido} {sol_seg_ape}".strip()
    firma_rect = f"{getattr(current_user, 'nombre', '') or ''} {getattr(current_user, 'apellido', '') or ''}".strip() or 'Rector(a)'

    # ✅ FECHA ACTUAL PARA EL PIE DE PÁGINA
    from datetime import datetime as dt
    now = dt.now()

    escudo_pdf_src = _escudo_pdf_src(colegio)

    # Renderizamos la plantilla con TODAS las variables que necesita
    html_content = render_template(
        "docentes/planilla_permiso_pdf.html",
        permiso=permiso,
        docente=docente,
        colegio=colegio,
        escudo_pdf_src=escudo_pdf_src,
        sol_nombre=sol_nombre,
        sol_seg_nom=sol_seg_nom,
        sol_apellido=sol_apellido,
        sol_seg_ape=sol_seg_ape,
        sol_doc=sol_doc,
        firma_sol=firma_sol,
        firma_rect=firma_rect,
        now=now
    )

    pdf = HTML(string=html_content, base_url=request.url_root).write_pdf()

    response = make_response(pdf)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'inline; filename=permiso_{id}.pdf'
    return response




@colegio_bp.route('/configuracion-recuperacion', methods=['GET', 'POST'])
@login_required
def configuracion_recuperacion():
    """Configuración de recuperación por colegio (Multi-tenant)"""
    if current_user.rol not in ['admin_colegio', 'superadmin']:
        abort(403)

    colegio = Colegio.query.get_or_404(current_user.colegio_id)

    if request.method == 'POST':
        try:
            activa = request.form.get('activa_recuperacion') == 'on'
            nota_minima = float(request.form.get('nota_minima_recuperacion', 3.0))

            colegio.activa_recuperacion = activa
            colegio.nota_minima_recuperacion = nota_minima
            db.session.commit()

            # ✅ Refrescamos el objeto para que la vista lea el nuevo valor
            db.session.refresh(colegio)

            flash('Configuración de recuperación actualizada correctamente.', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error al guardar la configuración: {str(e)}', 'danger')

        return redirect(url_for('colegio.configuracion_recuperacion'))

    return render_template('colegio/configuracion_recuperacion.html', colegio=colegio)


@colegio_bp.route("/dashboard/usuarios-operativos/<int:usuario_id>/cambiar-estado", methods=["POST"])
@login_required
def cambiar_estado_usuario_operativo(usuario_id):
    """Activa o desactiva un usuario operativo"""
    usuario = Usuario.query.filter_by(id=usuario_id, colegio_id=current_user.colegio_id).first_or_404()
    usuario.is_active = not usuario.is_active
    db.session.commit()

    estado_texto = "activado" if usuario.is_active else "desactivado"
    flash(f"Usuario {estado_texto} correctamente", "success")
    return redirect(url_for("colegio.lista_usuarios_operativos_ruta"))


# ==========================================================
# ALERTAS DE IMPRESIÓN PARA SECRETARÍA (VERSIÓN FINAL CORREGIDA)
# ==========================================================

def _enriquecer_alerta_impresion(alerta):
    import re
    desc = alerta.descripcion or ''
    match_nov = re.search(r'ID_NOVEDAD:(\d+)', desc)
    match_cit = re.search(r'ID_CITACION:(\d+)', desc)
    alerta.novedad_id_extraido = int(match_nov.group(1)) if match_nov else None
    alerta.citacion_id_extraido = int(match_cit.group(1)) if match_cit else getattr(alerta, 'citacion_id', None)

    if alerta.tipo == 'IMPRESION_CITACION':
        alerta.tipo_label = 'Citación'
        alerta.icono = 'bi-envelope-paper'
        alerta.pdf_url = url_for('colegio.citacion_pdf', citacion_id=alerta.citacion_id_extraido) if alerta.citacion_id_extraido else None
    else:
        alerta.tipo_label = 'Observador'
        alerta.icono = 'bi-file-earmark-text'
        alerta.pdf_url = url_for('docente.observador_pdf', estudiante_id=alerta.estudiante_id, novedad_id=alerta.novedad_id_extraido)
    return alerta


@colegio_bp.route("/alertas-impresion")
@login_required
def alertas_impresion():
    """Panel para secretaría/coordinador/admin: observadores y citaciones pendientes de imprimir"""
    if current_user.rol not in ['secretaria', 'coordinador', 'admin_colegio']:
        abort(403)

    consulta = Alerta.query.join(Estudiante, Alerta.estudiante_id == Estudiante.id).filter(
        Estudiante.colegio_id == current_user.colegio_id,
        Alerta.tipo.in_(['IMPRESION_OBSERVADOR', 'IMPRESION_CITACION']),
        Alerta.atendida == False
    )
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador':
        consulta = consulta.filter(Estudiante.sede_id == sede_id)
    alertas_pendientes = consulta.order_by(Alerta.fecha_creacion.desc()).all()

    for alerta in alertas_pendientes:
        _enriquecer_alerta_impresion(alerta)

    if current_user.rol == 'coordinador':
        layout = "coordinador/coordinador_base.html"
    elif current_user.rol == 'secretaria':
        layout = "secretaria/secretaria_base.html"
    else:
        layout = "colegio/colegio_base.html"

    return render_template(
        "colegio/alertas_impresion.html",
        alertas=alertas_pendientes,
        layout=layout
    )


@colegio_bp.route("/alerta/marcar-atendida/<int:alerta_id>", methods=["POST"])
@login_required
def marcar_alerta_atendida(alerta_id):
    """Marca una alerta como atendida (impresa)"""
    if current_user.rol not in ['secretaria', 'coordinador', 'admin_colegio']:
        abort(403)

    alerta = Alerta.query.get_or_404(alerta_id)
    if alerta.estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and alerta.estudiante.sede_id != sede_id:
        abort(403)

    alerta.atendida = True
    alerta.fecha_atencion = datetime.now()
    alerta.atendida_por = current_user.id
    db.session.commit()

    flash("✅ Alerta marcada como impresa.", "success")
    return redirect(url_for('colegio.alertas_impresion'))


@colegio_bp.route("/marcar-e-imprimir/<int:alerta_id>", methods=["POST"])
@login_required
def marcar_e_imprimir(alerta_id):
    """Marca la alerta como atendida y devuelve/abre el PDF correspondiente (observador o citacion)."""
    if current_user.rol not in ['secretaria', 'coordinador', 'admin_colegio']:
        abort(403)

    alerta = Alerta.query.get_or_404(alerta_id)

    if alerta.estudiante.colegio_id != current_user.colegio_id:
        abort(403)
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and alerta.estudiante.sede_id != sede_id:
        abort(403)

    alerta.atendida = True
    alerta.fecha_atencion = datetime.now()
    alerta.atendida_por = current_user.id
    db.session.commit()

    _enriquecer_alerta_impresion(alerta)

    # Peticion AJAX: responder JSON y no redirigir
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({"status": "ok", "message": "Alerta marcada"})

    # Fallback sin JS: redirigir al PDF correspondiente
    if alerta.tipo == 'IMPRESION_CITACION' and alerta.citacion_id_extraido:
        return redirect(url_for('colegio.citacion_pdf', citacion_id=alerta.citacion_id_extraido))
    return redirect(url_for(
        'docente.observador_pdf',
        estudiante_id=alerta.estudiante_id,
        novedad_id=alerta.novedad_id_extraido
    ))


@colegio_bp.route("/observador/imprimir-pdf/<int:estudiante_id>")
@login_required
def imprimir_observador_secretaria(estudiante_id):
    """Permite a la secretaria imprimir el observador oficial sin ser docente"""
    if current_user.rol not in ['secretaria', 'coordinador', 'admin_colegio']:
        abort(403)

    import re

    estudiante = Estudiante.query.filter_by(
        id=estudiante_id, colegio_id=current_user.colegio_id
    ).first_or_404()
    sede_id = session.get('sede_actual_id')
    if sede_id and current_user.rol == 'coordinador' and estudiante.sede_id != sede_id:
        abort(403)

    # 1. Intentar obtener el ID de la novedad desde la URL
    novedad_id = request.args.get('novedad_id', type=int)

    # 2. Si no viene, parsearlo desde la alerta de impresión del estudiante
    if not novedad_id:
        alerta = Alerta.query.filter(
            Alerta.estudiante_id == estudiante_id,
            Alerta.tipo == 'IMPRESION_OBSERVADOR',
            Alerta.descripcion.ilike('%ID_NOVEDAD:%')
        ).order_by(Alerta.fecha_creacion.desc()).first()

        if alerta:
            match = re.search(r'ID_NOVEDAD:(\d+)', alerta.descripcion or '')
            novedad_id = int(match.group(1)) if match else None

    return redirect(url_for(
        'docente.observador_pdf',
        estudiante_id=estudiante_id,
        novedad_id=novedad_id
    ))


@colegio_bp.app_context_processor
def inject_alertas_count():
    """Inyecta el conteo de alertas de impresión pendientes del colegio del usuario."""
    if (
        current_user.is_authenticated
        and current_user.rol in ['secretaria', 'coordinador', 'admin_colegio']
        and current_user.colegio_id
    ):
        consulta = Alerta.query.join(Estudiante).filter(
            Estudiante.colegio_id == current_user.colegio_id,
            Alerta.tipo.in_(['IMPRESION_OBSERVADOR', 'IMPRESION_CITACION']),
            Alerta.activa == True,
            Alerta.atendida == False
        )
        sede_id = session.get('sede_actual_id')
        if sede_id and current_user.rol == 'coordinador':
            consulta = consulta.filter(Estudiante.sede_id == sede_id)
        count = consulta.count()
        return dict(alertas_pendientes_count=count)

    return dict(alertas_pendientes_count=0)
