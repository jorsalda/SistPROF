# ==========================================================
# DOCENTE ROUTES - SistPROF (CORREGIDO)
# ==========================================================
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, abort, current_app
from flask_login import login_required, current_user
from datetime import datetime
from werkzeug.security import generate_password_hash
import json
import re
import os
import uuid
from werkzeug.utils import secure_filename
from sqlalchemy import or_, text
from sqlalchemy.orm import joinedload
from sqlalchemy import func, desc

# Imports de Modelos Existentes
from app.models.pregunta import Pregunta
from app.models.materia import Materia
from app.models.docente import Docente
from app.models.permiso import Permiso
from app.models.estudiante import Estudiante
from app.models.grupo import Grupo
from app.models.usuario import Usuario
from app.models.sede import Sede
from app.models.examen import Examen, ProgramacionExamen
from app.models.examen_contenido import ExamenContenido
from app.extensions import db

# ✅ NUEVOS IMPORTS PARA LA PLANILLA Y SEGUIMIENTO
from app.models.grupo_materia import GrupoMateria
from app.models.CompetenciaEstudiante import CompetenciaEstudiante
from app.models.indicador_logro import IndicadorLogro
from app.models.evaluacion_estudiante import EvaluacionEstudiante
from app.models.periodo_academico import PeriodoAcademico
from app.models.configuracion_periodo import ConfiguracionPeriodo
from app.models.nota_componente import NotaComponenteEstudiante
from app.services.ia_service import generar_analisis_pedagogico, logger
from app.models.colegio import Colegio
from app.models.citacion_acudiente import CitacionAcudiente

# ✅ NUEVOS IMPORTS PARA EL OBSERVADOR Y ALERTAS
from app.models.alerta import Alerta
from app.models.novedad import Novedad, TipoNovedad, TipoGravedad

import uuid
from supabase import create_client, Client
from flask import make_response
from weasyprint import HTML
from io import BytesIO
from flask import send_file
from weasyprint import HTML
# ✅ BLUEPRINT DEFINIDO DESPUÉS DE TODOS LOS IMPORTS
docente_bp = Blueprint("docente", __name__, url_prefix="/docentes")
# ✅ BLUEPRINT DEFINIDO DESPUÉS DE TODOS LOS IMPORTS
docente_bp = Blueprint("docente", __name__, url_prefix="/docentes")

# ==========================================================
# DASHBOARD DEL DOCENTE
# ==========================================================
@docente_bp.route("/dashboard")
@login_required
def dashboard():
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))

    hoy = datetime.now().date()

    # 1. GRUPOS QUE DIRIGE
    grupos_dirigidos = Grupo.query.filter_by(director_docente_id=docente.id, activo=True).all()
    ids_grupos_dirigidos = [g.id for g in grupos_dirigidos]

    # 2. GRUPOS DONDE ENSEÑA MATERIAS
    asignaciones_materias = GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).all()
    ids_grupos_materias = list(set([gm.grupo_id for gm in asignaciones_materias]))

    todos_ids_grupos = list(set(ids_grupos_dirigidos + ids_grupos_materias))

    if todos_ids_grupos:
        total_estudiantes = Estudiante.query.filter(
            Estudiante.grupo_id.in_(todos_ids_grupos),
            Estudiante.activo == True
        ).count()
    else:
        total_estudiantes = 0

    # 3. CARGA ACADÉMICA DETALLADA
    carga_academica = {}
    for asignacion in asignaciones_materias:
        materia_nombre = asignacion.materia.nombre if asignacion.materia else "Sin materia"
        grupo = asignacion.grupo
        if not grupo or not grupo.activo:
            continue

        grupo_key = f"{grupo.grado}{grupo.nombre}"
        if materia_nombre not in carga_academica:
            carga_academica[materia_nombre] = []

        grupo_info = {
            'id': grupo.id,
            'nombre': grupo_key,
            'sede': grupo.sede.nombre if grupo.sede else "N/A",
            'horas': asignacion.horas_semanales or 0
        }
        if grupo_info not in carga_academica[materia_nombre]:
            carga_academica[materia_nombre].append(grupo_info)

    # 4. PERMISOS
    total_permisos = Permiso.query.filter_by(docente_id=docente.id).count()
    permisos_activos = Permiso.query.filter(
        Permiso.docente_id == docente.id,
        Permiso.fecha_inicio <= hoy,
        Permiso.fecha_fin >= hoy
    ).count()
    ultimos_permisos = Permiso.query.filter_by(docente_id=docente.id).order_by(Permiso.fecha_inicio.desc()).limit(5).all()

    return render_template(
        "docentes/dashboard.html",
        docente=docente,
        total_estudiantes=total_estudiantes,
        total_permisos=total_permisos,
        permisos_activos=permisos_activos,
        ultimos_permisos=ultimos_permisos,
        hoy=hoy,
        carga_academica=carga_academica,
        total_materias=len(carga_academica),
        total_grupos=len(todos_ids_grupos)
    )


# ==========================================================
# MIS ESTUDIANTES
# ==========================================================
@docente_bp.route("/mis-estudiantes")
@login_required
def mis_estudiantes():
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))

    search = request.args.get('search', '').strip()
    sede_id = request.args.get('sede_id', type=int)
    grupo_id = request.args.get('grupo_id', type=int)

    grupos_dirigidos = Grupo.query.filter_by(director_docente_id=docente.id, activo=True).all()
    ids_grupos_dirigidos = [g.id for g in grupos_dirigidos]

    asignaciones_materias = GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).all()
    ids_grupos_materias = list(set([gm.grupo_id for gm in asignaciones_materias]))

    todos_ids_grupos = list(set(ids_grupos_dirigidos + ids_grupos_materias))

    grupos_disponibles = Grupo.query.filter(
        Grupo.id.in_(todos_ids_grupos), Grupo.activo == True
    ).order_by(Grupo.grado, Grupo.nombre).all() if todos_ids_grupos else []

    if todos_ids_grupos:
        consulta = Estudiante.query.filter(Estudiante.grupo_id.in_(todos_ids_grupos), Estudiante.activo == True)
        if search:
            # ✅ CORREGIDO: usar sqlalchemy.or_ en lugar de re.or_
            consulta = consulta.filter(
                or_(Estudiante.nombre.ilike(f"%{search}%"), Estudiante.apellido.ilike(f"%{search}%"))
            )
        if sede_id:
            consulta = consulta.filter_by(sede_id=sede_id)
        if grupo_id:
            consulta = consulta.filter_by(grupo_id=grupo_id)
        estudiantes_lista = consulta.order_by(Estudiante.nombre).all()
    else:
        estudiantes_lista = []

    sedes = Sede.query.filter_by(colegio_id=docente.colegio_id, activo=True).order_by(Sede.nombre).all()

    return render_template(
        "docentes/estudiantes.html",
        estudiantes=estudiantes_lista,
        docente=docente,
        sedes=sedes,
        grupos_disponibles=grupos_disponibles,
        search=search,
        current_sede_id=sede_id,
        current_grupo_id=grupo_id,
        total_estudiantes=len(estudiantes_lista),
        activos=sum(1 for e in estudiantes_lista if e.activo)
    )


# ==========================================================
# SEGUIMIENTO ACADÉMICO (REDIRIGE A PLANILLA)
# ==========================================================
@docente_bp.route("/seguimiento")
@login_required
def seguimiento():
    try:
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
        if not docente:
            flash("Perfil de docente no encontrado.", "danger")
            return redirect(url_for('docente.dashboard'))

        asignacion = GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).first()

        if asignacion:
            return redirect(url_for('docente.ver_planilla',
                                    grupo_id=asignacion.grupo_id,
                                    materia_id=asignacion.materia_id))
        else:
            flash("No tienes grupos o materias asignadas para ver seguimiento.", "warning")
            return redirect(url_for('docente.dashboard'))
    except Exception as e:
        print(f"Error en seguimiento: {e}")
        flash("Error al cargar el seguimiento.", "danger")
        return redirect(url_for('docente.dashboard'))


# ==========================================================
# GESTIÓN DE PERMISOS
# ==========================================================
@docente_bp.route("/mis-permisos")
@login_required
def mis_permisos():
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))
    permisos_lista = Permiso.query.filter_by(docente_id=docente.id).order_by(Permiso.fecha_inicio.desc()).all()
    return render_template("docentes/permisos.html", permisos=permisos_lista, docente=docente,
                           hoy=datetime.now().date())

@docente_bp.route("/mis-permisos/nuevo", methods=["GET", "POST"])
@login_required
def nuevo_permiso_docente():
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))

    if request.method == "POST":
        try:
            fecha_inicio_str = request.form.get("fecha_inicio")
            fecha_fin_str = request.form.get("fecha_fin")
            observacion = request.form.get("observacion", "").strip()

            total_dias = request.form.get("total_dias")
            total_horas = request.form.get("total_horas")
            hora_inicio_str = request.form.get("hora_inicio")
            hora_fin_str = request.form.get("hora_fin")
            fecha_solicitud_str = request.form.get("fecha_solicitud")

            # LÓGICA DE NEGOCIO: Puede ser por días o por horas
            if not fecha_inicio_str and not hora_inicio_str:
                flash("Debes registrar al menos un día o una hora para el permiso.", "danger")
                return redirect(url_for("docente.nuevo_permiso_docente"))

            # Si no hay fechas, usamos la fecha de hoy por defecto
            hoy = datetime.now().date()
            if fecha_inicio_str:
                fecha_inicio = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date()
            else:
                fecha_inicio = hoy

            if fecha_fin_str:
                fecha_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date()
            else:
                fecha_fin = fecha_inicio  # Si es por horas, inicio y fin son el mismo día

            # Horas
            hora_inicio = datetime.strptime(hora_inicio_str, '%H:%M').time() if hora_inicio_str else None
            hora_fin = datetime.strptime(hora_fin_str, '%H:%M').time() if hora_fin_str else None

            fecha_solicitud = datetime.strptime(fecha_solicitud_str, '%Y-%m-%d').date() if fecha_solicitud_str else hoy

            if not total_dias:
                total_dias = (fecha_fin - fecha_inicio).days + 1

            permiso = Permiso(
                docente_id=docente.id,
                fecha_inicio=fecha_inicio,
                fecha_fin=fecha_fin,
                tipo='personal',
                observacion=observacion if observacion else None,
                colegio_id=docente.colegio_id,
                estado='pendiente',
                total_dias=int(total_dias) if total_dias else 1,
                total_horas=float(total_horas) if total_horas else None,
                hora_inicio=hora_inicio,
                hora_fin=hora_fin,
                fecha_solicitud=fecha_solicitud
            )
            db.session.add(permiso)
            db.session.commit()
            flash("Permiso solicitado correctamente", "success")
            return redirect(url_for("docente.mis_permisos"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error al guardar: {str(e)}", "danger")
            return redirect(url_for("docente.nuevo_permiso_docente"))

    # ✅ NUEVO: Buscamos al Administrador del Colegio (Rector) para la firma
    from app.models.usuario import Usuario
    rector = Usuario.query.filter_by(
        colegio_id=docente.colegio_id,
        rol='admin_colegio'
    ).first()

    return render_template("docentes/nuevo_permiso.html", docente=docente, rector=rector)

@docente_bp.route("/mis-permisos/eliminar/<int:permiso_id>", methods=["POST"])
@login_required
def eliminar_permiso_docente(permiso_id):
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))
    permiso = Permiso.query.filter_by(id=permiso_id, docente_id=docente.id).first_or_404()
    try:
        db.session.delete(permiso)
        db.session.commit()
        flash("Permiso eliminado correctamente", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error al eliminar: {str(e)}", "danger")
    return redirect(url_for("docente.mis_permisos"))


# ==========================================================
# PERFIL Y CONTRASEÑA
# ==========================================================
@docente_bp.route("/mi-perfil", methods=["GET", "POST"])
@login_required
def mi_perfil():
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró información del docente", "danger")
        return redirect(url_for("auth.logout"))

    if request.method == "POST":
        try:
            telefono = request.form.get("telefono", "").strip()
            email = request.form.get("email", "").strip()
            email_existente = Usuario.query.filter(Usuario.email == email, Usuario.id != current_user.id).first()
            if email_existente:
                flash("El correo electrónico ya está registrado", "danger")
                return redirect(url_for("docente.mi_perfil"))

            docente.telefono = telefono if telefono else None
            docente.email = email if email else None
            current_user.email = email
            current_user.nombre = docente.nombre
            db.session.commit()
            flash("Perfil actualizado correctamente", "success")
        except Exception as e:
            db.session.rollback()
            flash(f"Error: {str(e)}", "danger")
        return redirect(url_for("docente.mi_perfil"))
    return render_template("docentes/perfil.html", docente=docente)


@docente_bp.route("/cambiar-password", methods=["GET", "POST"])
@login_required
def cambiar_password_docente():
    if current_user.rol != 'docente':
        abort(403)
    if request.method == "POST":
        nueva_password = request.form.get("password", "").strip()
        if not nueva_password or len(nueva_password) < 6:
            flash("La contraseña debe tener al menos 6 caracteres", "danger")
            return redirect(url_for("docente.cambiar_password_docente"))
        try:
            current_user.password_hash = generate_password_hash(nueva_password)
            db.session.commit()
            flash("Contraseña actualizada correctamente", "success")
            return redirect(url_for("docente.dashboard"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error: {str(e)}", "danger")
    return render_template("docentes/cambiar_password.html")


# ==========================================================
# CRUD DOCENTES (ADMINISTRACIÓN)
# ==========================================================
@docente_bp.route("/")
@login_required
def listar():
    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id).order_by(Docente.nombre).all()
    return render_template("docentes/listado.html", docentes=docentes)


@docente_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
def nuevo():
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        apellido = request.form.get("apellido", "").strip()
        documento = request.form.get("documento", "").strip()
        email = request.form.get("email", "").strip().lower()
        telefono = request.form.get("telefono", "").strip()
        sede_id = request.form.get("sede_id", "").strip()

        if not nombre or not apellido or not documento or not email or not sede_id:
            flash("Todos los campos obligatorios deben ser completados", "danger")
            return redirect(url_for("docente.nuevo"))
        if len(documento) < 6:
            flash("El documento debe tener al menos 6 caracteres", "danger")
            return redirect(url_for("docente.nuevo"))
        if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', email):
            flash("El correo electrónico no tiene un formato válido", "danger")
            return redirect(url_for("docente.nuevo"))
        if Docente.query.filter_by(documento=documento, colegio_id=current_user.colegio_id).first():
            flash("Ya existe un docente con ese documento", "danger")
            return redirect(url_for("docente.nuevo"))
        if Usuario.query.filter_by(email=email).first():
            flash("El correo electrónico ya está registrado", "danger")
            return redirect(url_for("docente.nuevo"))

        try:
            usuario = Usuario(
                email=email, password_hash=generate_password_hash(documento), nombre=nombre, apellido=apellido,
                rol='docente', colegio_id=current_user.colegio_id, sede_id=int(sede_id),
                is_active=True, is_approved=True, fecha_aprobacion=datetime.now(), failed_attempts=0
            )
            db.session.add(usuario)
            db.session.flush()
            docente = Docente(
                nombre=nombre, apellido=apellido, documento=documento, telefono=telefono if telefono else None,
                email=email, colegio_id=current_user.colegio_id, usuario_id=usuario.id, sede_id=int(sede_id),
                activo=True
            )
            db.session.add(docente)
            db.session.commit()
            flash(f"✅ Docente '{nombre} {apellido}' registrado. Contraseña inicial: {documento}", "success")
            return redirect(url_for("docente.listar"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error al registrar: {str(e)}", "danger")
    return render_template("docentes/formulario.html", docente=None, titulo="Nuevo Docente", sedes=sedes)


@docente_bp.route("/editar/<int:id>", methods=["GET", "POST"])
@login_required
def editar(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()

    if request.method == "POST":
        # ✅ CAPTURA SEGURA DE LOS 4 CAMPOS
        nombre = request.form.get("nombre", "").strip()
        segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
        apellido = request.form.get("apellido", "").strip()
        segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

        documento = request.form.get("documento", "").strip()
        email = request.form.get("email", "").strip().lower()
        telefono = request.form.get("telefono", "").strip()
        sede_id = request.form.get("sede_id", "").strip()
        activo = request.form.get("activo") == "on"

        # Validaciones (sin cambios)
        if not nombre or not apellido or not email:
            flash("Nombre, apellido y email son requeridos", "danger")
            return redirect(url_for("docente.editar", id=id))

        if Usuario.query.filter(Usuario.email == email, Usuario.id != docente.usuario_id).first():
            flash("El correo ya está registrado por otro usuario", "danger")
            return redirect(url_for("docente.editar", id=id))

        if documento and Docente.query.filter(Docente.documento == documento,
                                              Docente.colegio_id == current_user.colegio_id,
                                              Docente.id != id).first():
            flash("Ya existe otro docente con ese documento", "danger")
            return redirect(url_for("docente.editar", id=id))

        try:
            # ✅ ACTUALIZAR MODELO DOCENTE
            docente.nombre = nombre
            docente.segundo_nombre = segundo_nombre
            docente.apellido = apellido
            docente.segundo_apellido = segundo_apellido
            docente.documento = documento if documento else None
            docente.telefono = telefono if telefono else None
            docente.email = email
            docente.sede_id = int(sede_id) if sede_id else None
            docente.activo = activo

            # ✅ ACTUALIZAR MODELO USUARIO ASOCIADO CON FLUSH EXPLÍCITO
            if docente.usuario:
                u = docente.usuario
                u.nombre = nombre
                u.segundo_nombre = segundo_nombre
                u.apellido = apellido
                u.segundo_apellido = segundo_apellido
                u.email = email
                u.sede_id = int(sede_id) if sede_id else None

                # Forzar escritura en BD antes del commit final
                db.session.flush()

            db.session.commit()
            flash(f"✅ Docente '{nombre} {apellido}' actualizado correctamente", "success")
            return redirect(url_for("docente.listar"))

        except Exception as e:
            db.session.rollback()
            print(f"❌ ERROR AL EDITAR DOCENTE: {str(e)}")
            flash(f"Error al actualizar: {str(e)}", "danger")
            return redirect(url_for("docente.editar", id=id))

    return render_template("docentes/formulario.html", docente=docente, titulo="Editar Docente", sedes=sedes)


@docente_bp.route("/eliminar/<int:id>", methods=["POST"])
@login_required
def eliminar(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    nombre = docente.nombre
    if Permiso.query.filter_by(docente_id=id).first():
        docente.activo = False
        db.session.commit()
        flash(f"Docente '{nombre}' desactivado (tiene permisos asociados)", "warning")
    else:
        db.session.delete(docente)
        db.session.commit()
        flash(f"Docente '{nombre}' eliminado permanentemente", "success")
    return redirect(url_for("docente.listar"))


@docente_bp.route("/ver/<int:id>")
@login_required
def ver(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    permisos = Permiso.query.filter_by(docente_id=id).order_by(Permiso.fecha_inicio.desc()).all()
    return render_template("docentes/detalle.html", docente=docente, permisos=permisos)


@docente_bp.route("/cambiar-estado/<int:id>", methods=["POST"])
@login_required
def cambiar_estado(id):
    docente = Docente.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    docente.activo = not docente.activo
    db.session.commit()
    estado = "activado" if docente.activo else "desactivado"
    return jsonify({"success": True, "message": f"Docente {estado} correctamente", "activo": docente.activo})


# ==========================================================
# BANCO DE PREGUNTAS Y CREACIÓN DE EXÁMENES
# ==========================================================
@docente_bp.route("/banco-preguntas")
@login_required
def banco_preguntas():
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.dashboard"))

    # ✅ FIX: Filtrar por colegio_id (no solo por docente_id)
    preguntas_banco = Pregunta.query.filter_by(
        docente_id=docente.id,  # ✅ Filtro por docente (privado)
        activo=True
    ).order_by(Pregunta.fecha_creacion.desc()).all()

    materias = Materia.query.all()
    return render_template("docentes/banco_preguntas.html", preguntas=preguntas_banco, materias=materias)


@docente_bp.route("/crear-desde-banco", methods=["GET", "POST"])
@login_required
def crear_desde_banco():
    if current_user.rol not in ['docente', 'coordinador', 'admin_colegio']:
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.dashboard"))

    # ✅ Traer SOLO las materias que el docente tiene asignadas
    materias = db.session.query(Materia).join(
        GrupoMateria, GrupoMateria.materia_id == Materia.id
    ).filter(
        GrupoMateria.docente_id == docente.id,
        GrupoMateria.activo == True,
        Materia.estado == True
    ).distinct().order_by(Materia.nombre).all()

    # ✅ NUEVO: Traer SOLO los grupos que el docente tiene asignados
    grupos_docente = db.session.query(Grupo).join(
        GrupoMateria, GrupoMateria.grupo_id == Grupo.id
    ).filter(
        GrupoMateria.docente_id == docente.id,
        GrupoMateria.activo == True,
        Grupo.activo == True
    ).distinct().order_by(Grupo.grado, Grupo.nombre).all()

    preguntas_banco = Pregunta.query.filter_by(
        docente_id=docente.id,
        activo=True
    ).order_by(Pregunta.fecha_creacion.desc()).all()

    if request.method == "POST":
        try:
            titulo = request.form.get("titulo_examen", "").strip()
            materia_id = request.form.get("materia_id")
            grado = request.form.get("grado")  # Aquí llegará el nombre del grupo (ej. "11° 1")
            if not titulo or not materia_id:
                flash("Título y materia son obligatorios.", "danger")
                return redirect(url_for("docente.crear_desde_banco"))

            ids_seleccionados_json = request.form.get("ids_preguntas_banco")
            if not ids_seleccionados_json:
                flash("Debes seleccionar al menos una pregunta del banco.", "warning")
                return redirect(url_for("docente.crear_desde_banco"))

            ids_seleccionados = json.loads(ids_seleccionados_json)
            preguntas_validas = Pregunta.query.filter(Pregunta.id.in_(ids_seleccionados)).all()
            if len(preguntas_validas) != len(ids_seleccionados):
                flash("Algunas preguntas seleccionadas no son válidas.", "danger")
                return redirect(url_for("docente.crear_desde_banco"))

            # 🎯 CONSTRUIR contenido_json
            contenido_json = []
            for idx, p in enumerate(preguntas_validas, start=1):
                if isinstance(p.opciones, list):
                    opciones_arr = p.opciones
                elif isinstance(p.opciones, dict):
                    opciones_arr = list(p.opciones.values())
                else:
                    opciones_arr = []

                respuesta_raw = getattr(p, 'respuesta_correcta', '') or ''
                if isinstance(p.opciones, dict) and isinstance(respuesta_raw, str) and respuesta_raw in p.opciones:
                    respuesta_final = p.opciones[respuesta_raw]
                else:
                    respuesta_final = respuesta_raw

                contexto = None
                if hasattr(p, 'contexto') and p.contexto:
                    contexto = p.contexto
                elif getattr(p, 'url_contexto', None):
                    contexto = {
                        "tipo": getattr(p, 'tipo_contexto', 'texto') or 'texto',
                        "texto": "",
                        "src": p.url_contexto
                    }

                pregunta_dict = {
                    "numero": idx,
                    "pregunta": getattr(p, 'texto', '') or '',
                    "opciones": opciones_arr,
                    "respuesta": respuesta_final,
                    "explicacion": getattr(p, 'explicacion', '') or '',
                    "dificultad": getattr(p, 'dificultad', 'media') or 'media',
                    "puntos_maximos": getattr(p, 'puntos_maximos', 1) or 1,
                    "indicador_logro_id": getattr(p, 'indicador_logro_id', None)
                }

                if contexto:
                    pregunta_dict["contexto"] = contexto

                contenido_json.append(pregunta_dict)

            nuevo_examen = Examen(
                titulo=titulo,
                nombre=titulo,
                descripcion=f"Examen creado desde banco para {grado}",
                materia_id=materia_id,
                colegio_id=current_user.colegio_id,
                docente_id=docente.id,
                contenido_json=contenido_json,
                tiempo_limite_minutos=30,
                fecha_creacion=datetime.now(),
                activo=True,
                eliminado=False
            )
            db.session.add(nuevo_examen)
            db.session.commit()

            flash(f"✅ Examen '{titulo}' creado con {len(preguntas_validas)} preguntas.", "success")
            return redirect(url_for("examen.listar_examenes"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error al crear examen: {str(e)}", "danger")
            import traceback
            traceback.print_exc()

    from app.models.tipo_examen import TipoExamen
    tipos_examen = TipoExamen.query.filter_by(activo=True).all()

    return render_template(
        "examenes/crear_examen.html",
        docente=docente,
        materias=materias,
        grupos=grupos_docente,
        tipos_examen=tipos_examen,  # ✅ Agregado para llenar el desplegable
        preguntas_banco=preguntas_banco
    )

@docente_bp.route("/examen/<int:id>/asignar", methods=["GET", "POST"])
@login_required
def asignar_examen(id):
    if current_user.rol != 'docente':
        abort(403)

    examen = Examen.query.get_or_404(id)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("Error: No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.mis_examenes"))

    ids_grupos_docente = db.session.query(GrupoMateria.grupo_id).filter_by(docente_id=docente.id, activo=True).all()
    ids_grupos_docente = [g[0] for g in ids_grupos_docente]
    grupos_disponibles = Grupo.query.filter(Grupo.id.in_(ids_grupos_docente), Grupo.activo == True).order_by(
        Grupo.grado, Grupo.nombre).all() if ids_grupos_docente else []

    if request.method == "POST":
        grupo_id = request.form.get("grupo_id")
        fecha_apertura = request.form.get("fecha_apertura")
        fecha_cierre = request.form.get("fecha_cierre")
        if not grupo_id or not fecha_apertura or not fecha_cierre:
            flash("Todos los campos son obligatorios", "danger")
            return redirect(url_for("docente.asignar_examen", id=id))

        existe = ProgramacionExamen.query.filter_by(examen_id=id, grupo_id=int(grupo_id)).first()
        try:
            if existe:
                existe.fecha_apertura = fecha_apertura
                existe.fecha_cierre = fecha_cierre
                existe.activo = True
                flash("Programación actualizada correctamente", "success")
            else:
                nueva_prog = ProgramacionExamen(examen_id=id, grupo_id=int(grupo_id), fecha_apertura=fecha_apertura,
                                                fecha_cierre=fecha_cierre, activo=True)
                db.session.add(nueva_prog)
                flash("Examen asignado al grupo exitosamente", "success")
            db.session.commit()
            return redirect("/api/examen/mis-examenes")
        except Exception as e:
            db.session.rollback()
            flash(f"Error al guardar: {str(e)}", "danger")
    return render_template("docentes/asignar_examen.html", examen=examen, grupos=grupos_disponibles)


# ============================================================
# GENERADOR DE CÓDIGOS DE COMPETENCIA
# ============================================================
def generar_codigo_competencia(materia_id, nivel_educativo):
    """
    Genera un código único incremental basado en el nivel educativo.
    Rangos diferenciados por caso:
      - Bajo:     b200-b299  (minúscula)
      - Básico:   B300-B399  (mayúscula)
      - Alto:     A400-A499  (mayúscula)
      - Superior: S500-S599  (mayúscula)
    """
    config_codigos = {
        'Bajo': {'prefijo': 'b2', 'base': 200},
        'Básico': {'prefijo': 'B3', 'base': 300},
        'Alto': {'prefijo': 'A4', 'base': 400},
        'Superior': {'prefijo': 'S5', 'base': 500}
    }

    if nivel_educativo not in config_codigos:
        raise ValueError(f"Nivel educativo '{nivel_educativo}' no válido.")

    config = config_codigos[nivel_educativo]
    prefijo = config['prefijo']
    base = config['base']

    ultimo_codigo = CompetenciaEstudiante.query.filter(
        CompetenciaEstudiante.materia_id == materia_id,
        CompetenciaEstudiante.codigo.like(f"{prefijo}%")
    ).order_by(CompetenciaEstudiante.codigo.desc()).first()

    if ultimo_codigo:
        try:
            num_actual = int(''.join(filter(str.isdigit, ultimo_codigo.codigo)))
            nuevo_num = num_actual + 1
            limite_superior = base + 99
            if nuevo_num > limite_superior:
                raise ValueError(f"Límite alcanzado para nivel {nivel_educativo}.")
        except (ValueError, IndexError):
            nuevo_num = base
    else:
        nuevo_num = base

    return f"{prefijo}{nuevo_num}"


# ============================================================
# GENERAR COMPETENCIAS MADRE
# ============================================================
@docente_bp.route("/api/competencias-madre", methods=["POST"])
@login_required
def crear_competencia_madre():
    print("🔥 [DEBUG] Entrando a crear_competencia_madre")

    if current_user.rol != 'docente':
        abort(403)

    try:
        data = request.get_json()
        print(f"🔥 [DEBUG] Datos recibidos: {data}")

        materia_id = data.get('materia_id')
        grupo_id = data.get('grupo_id')
        descripcion_madre = data.get('descripcion_madre', '').strip()
        indicadores = data.get('indicadores', {})

        if not all([materia_id, descripcion_madre]):
            return jsonify({"error": "Materia y descripción son obligatorios"}), 400

        niveles_requeridos = ['bajo', 'basico', 'alto', 'superior']
        for nivel in niveles_requeridos:
            if nivel not in indicadores or not indicadores[nivel].strip():
                return jsonify({"error": f"Falta descripción para nivel: {nivel}"}), 400

        grupo_id_para_guardar = grupo_id

        if not grupo_id_para_guardar:
            print("⚠️ [WARN] No se recibió grupo_id, buscando en GrupoMateria...")
            grupo_materia = GrupoMateria.query.filter_by(
                docente_id=current_user.id,
                materia_id=materia_id,
                activo=True
            ).first()
            grupo_id_para_guardar = grupo_materia.grupo_id if grupo_materia else None

        print(f"📋 [DEBUG] Grupo detectado para guardar: {grupo_id_para_guardar}")

        ultima_comp = CompetenciaEstudiante.query.filter_by(
            materia_id=materia_id,
            grupo_id=grupo_id_para_guardar
        ).order_by(CompetenciaEstudiante.id.desc()).first()

        nuevo_numero = 1
        if ultima_comp and ultima_comp.codigo:
            try:
                num_actual = int(''.join(filter(str.isdigit, ultima_comp.codigo)))
                nuevo_numero = num_actual + 1
            except (ValueError, TypeError):
                pass

        codigo_madre = f"C{nuevo_numero}"
        print(f"🔥 [DEBUG] Código generado: {codigo_madre}")

        nueva_competencia = CompetenciaEstudiante(
            materia_id=materia_id,
            nombre=descripcion_madre[:150],
            descripcion=descripcion_madre,
            nivel_educativo='Integral',
            codigo=codigo_madre,
            porcentaje=20,
            grupo_id=grupo_id_para_guardar
        )
        db.session.add(nueva_competencia)
        db.session.flush()

        config_indicadores = {
            'bajo': {'codigo': 'b200', 'nombre': 'Bajo', 'orden': 1},
            'basico': {'codigo': 'B300', 'nombre': 'Basico', 'orden': 2},
            'alto': {'codigo': 'A400', 'nombre': 'Alto', 'orden': 3},
            'superior': {'codigo': 'S500', 'nombre': 'Superior', 'orden': 4}
        }

        for key, config in config_indicadores.items():
            descripcion_especifica = indicadores[key].strip()
            ind = IndicadorLogro(
                competencia_materia_id=nueva_competencia.id,
                descripcion=descripcion_especifica,  # Mantenemos la lógica anterior
                descripcion_nivel=descripcion_especifica,  # ✅ NUEVO: Guardamos la descripción específica
                codigo=config['codigo'],
                nivel=config['nombre'],
                orden=config['orden']
            )
            db.session.add(ind)

        db.session.commit()
        print(f"✅ [DEBUG] Guardado exitoso ID: {nueva_competencia.id}")

        return jsonify({
            "success": True,
            "message": f"Competencia {codigo_madre} creada exitosamente"
        }), 201

    except Exception as e:
        db.session.rollback()
        print(f"❌ [DEBUG] ERROR CRÍTICO: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


# ============================================================
# GESTIÓN DE COMPETENCIAS (VISTA INLINE)
# ============================================================

@docente_bp.route("/competencias")
@login_required
def gestionar_competencias():
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()

    # Buscar el periodo activo más reciente
    periodo_actual = PeriodoAcademico.query.filter_by(
        colegio_id=docente.colegio_id,
        activo=True
    ).order_by(PeriodoAcademico.anio.desc()).first()

    periodo_abierto = True
    if periodo_actual:
        config = ConfiguracionPeriodo.query.filter_by(periodo_id=periodo_actual.id).first()
        if config and config.permite_editar_competencias is False:
            periodo_abierto = False

    materias_raw = db.session.query(GrupoMateria, Materia, Grupo).join(
        Materia, GrupoMateria.materia_id == Materia.id
    ).join(
        Grupo, GrupoMateria.grupo_id == Grupo.id
    ).filter(
        GrupoMateria.docente_id == docente.id,
        GrupoMateria.activo == True
    ).order_by(Grupo.grado, Grupo.nombre, Materia.nombre).all()

    opciones_materias = []
    for gm, mat, grp in materias_raw:
        label = f"{mat.nombre} ({grp.grado}° {grp.nombre})"
        opciones_materias.append({
            'id': gm.materia_id,
            'grupo_id': grp.id,
            'label': label
        })

    seleccion_raw = request.args.get('seleccion', '')
    materia_id_seleccionada = None
    grupo_id_seleccionado = None

    if '-' in str(seleccion_raw):
        parts = str(seleccion_raw).split('-')
        try:
            materia_id_seleccionada = int(parts[0])
            grupo_id_seleccionado = int(parts[1])
        except ValueError:
            pass

    # ✅ LÓGICA NUEVA: Si no hay selección, buscar la primera materia que tenga competencias
    if not materia_id_seleccionada and opciones_materias:
        materia_con_competencias = None
        for opcion in opciones_materias:
            # Verificamos si esta materia tiene competencias
            tiene_comp = CompetenciaEstudiante.query.filter_by(
                materia_id=opcion['id'],
                grupo_id=opcion['grupo_id']
            ).first()
            if tiene_comp:
                materia_con_competencias = opcion
                break

        if materia_con_competencias:
            materia_id_seleccionada = materia_con_competencias['id']
            grupo_id_seleccionado = materia_con_competencias['grupo_id']
        else:
            materia_id_seleccionada = opciones_materias[0]['id']
            grupo_id_seleccionado = opciones_materias[0]['grupo_id']

    competencias_madres = []
    if materia_id_seleccionada and grupo_id_seleccionado:
        # Buscamos las competencias (con or_ por si acaso tienen grupo_id nulo)
        competencias_madres = CompetenciaEstudiante.query.filter(
            CompetenciaEstudiante.materia_id == materia_id_seleccionada,
            or_(
                CompetenciaEstudiante.grupo_id == grupo_id_seleccionado,
                CompetenciaEstudiante.grupo_id == None
            )
        ).order_by(CompetenciaEstudiante.codigo).all()

    ids_madres = [c.id for c in competencias_madres]
    indicadores_hijos = []
    if ids_madres:
        indicadores_hijos = IndicadorLogro.query.filter(
            IndicadorLogro.competencia_materia_id.in_(ids_madres)
        ).order_by(IndicadorLogro.orden).all()

    competencias_agrupadas = {}
    for comp in competencias_madres:
        competencias_agrupadas[comp.id] = {
            'madre': comp,
            'hijos': []
        }

    for ind in indicadores_hijos:
        if ind.competencia_materia_id in competencias_agrupadas:
            competencias_agrupadas[ind.competencia_materia_id]['hijos'].append(ind)

    lista_final = list(competencias_agrupadas.values())

    return render_template(
        "docentes/gestion_competencias.html",
        periodo_abierto=periodo_abierto,
        opciones_materias=opciones_materias,
        competencias=lista_final,
        periodo_actual=periodo_actual,
        materia_seleccionada_id=materia_id_seleccionada,
        grupo_id_seleccionado=grupo_id_seleccionado
    )



# ============================================================
# ENDPOINT IA PARA ANÁLISIS PEDAGÓGICO
# ============================================================
@docente_bp.route("/api/ia/analizar-estudiante", methods=["POST"])
@login_required
def analizar_estudiante_ia():
    """Genera fortalezas, debilidades y plan de apoyo usando IA."""
    data = request.get_json()
    est_id = data.get('estudiante_id')
    mat_id = data.get('materia_id')
    per_id = data.get('periodo_id')

    if not all([est_id, mat_id, per_id]):
        return jsonify({"error": "Faltan parámetros requeridos"}), 400

    try:
        evaluaciones = EvaluacionEstudiante.query.filter_by(
            estudiante_id=est_id,
            periodo_id=per_id
        ).join(IndicadorLogro).join(CompetenciaEstudiante).all()

        if not evaluaciones:
            return jsonify({
                "fortalezas": ["No hay datos suficientes para analizar"],
                "debilidades": [],
                "plan_apoyo": "Registre calificaciones para obtener un análisis pedagógico."
            }), 200

        contexto_notas = []
        for ev in evaluaciones:
            contexto_notas.append({
                "competencia": ev.competencia_materia.nombre,
                "codigo": ev.competencia_materia.codigo,
                "indicador": ev.indicador_logro.codigo,
                "nota": float(ev.calificacion) if ev.calificacion else 0.0
            })

        resultado_ia = generar_analisis_pedagogico(contexto_notas)

        return jsonify({
            "fortalezas": resultado_ia.get('fortalezas', []),
            "debilidades": resultado_ia.get('debilidades', []),
            "plan_apoyo": resultado_ia.get('plan_apoyo', '')
        })

    except Exception as e:
        logger.error(f"Error en análisis IA para estudiante {est_id}: {str(e)}")
        return jsonify({
            "error": "No se pudo completar el análisis.",
            "detalle": str(e)
        }), 500


# =============================================================================
# PLANILLA DE CALIFICACIONES
# =============================================================================
from sqlalchemy import text


@docente_bp.route("/planilla-selector")
@login_required
def ver_planilla_selector():
    """Vista intermedia para que el docente elija Grupo y Materia antes de ir a la planilla."""
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("Perfil de docente no encontrado.", "danger")
        return redirect(url_for('docente.dashboard'))

    asignaciones = GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).all()

    materias_con_grupos = {}
    for asig in asignaciones:
        mat_nombre = asig.materia.nombre if asig.materia else "Sin Nombre"
        if mat_nombre not in materias_con_grupos:
            materias_con_grupos[mat_nombre] = {
                'id': asig.materia_id,
                'grupos': []
            }

        grupo = asig.grupo
        if grupo and grupo.activo:
            materias_con_grupos[mat_nombre]['grupos'].append({
                'id': grupo.id,
                'nombre': f"{grupo.grado} {grupo.nombre}"
            })

    return render_template(
        "docentes/selector_planilla.html",
        materias=materias_con_grupos
    )


@docente_bp.route("/planilla/<int:grupo_id>/<int:materia_id>", methods=["GET", "POST"])
@login_required
def ver_planilla(grupo_id, materia_id):
    if current_user.rol not in ['docente', 'coordinador']:
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first_or_404()

    asignacion = GrupoMateria.query.filter_by(
        grupo_id=grupo_id,
        materia_id=materia_id,
        docente_id=docente.id,
        activo=True
    ).first_or_404()

    grupo = asignacion.grupo
    materia = asignacion.materia

    periodo = PeriodoAcademico.query.filter_by(
        colegio_id=docente.colegio_id,
        activo=True
    ).order_by(PeriodoAcademico.anio.desc()).first()

    if not periodo:
        flash("No hay un periodo académico activo.", "warning")
        return redirect(url_for("docente.dashboard"))

    periodo_id = periodo.id

    from app.models.colegio import Colegio
    colegio = Colegio.query.get(docente.colegio_id)
    activa_recuperacion = colegio.activa_recuperacion if colegio else False
    nota_minima_recuperacion = float(
        colegio.nota_minima_recuperacion) if colegio and colegio.nota_minima_recuperacion else 3.0

    try:
        config_eval = db.session.execute(text("""
            SELECT tipo_captura FROM configuracion_evaluacion 
            WHERE colegio_id = :cid
        """), {"cid": docente.colegio_id}).fetchone()
        tipo_captura = config_eval.tipo_captura if config_eval else 'NUMERICA'
    except Exception:
        db.session.rollback()
        tipo_captura = 'NUMERICA'

    if request.method == "POST":
        try:
            db.session.execute(
                text("SET LOCAL app.current_user_id = :uid"),
                {"uid": current_user.id}
            )

            if request.is_json:
                data = request.get_json()
                notas = data.get('notas', {})
                componentes = data.get('componentes', {})
                ponderaciones = data.get('ponderaciones', {})
                niveles = data.get('niveles', {})
                recuperaciones = data.get('recuperaciones', {})
            else:
                notas = {}
                componentes = {}
                ponderaciones = {}
                niveles = {}
                recuperaciones = {}
                for key, val in request.form.items():
                    if key.startswith('nota_'):
                        parts = key.split('_')
                        if len(parts) == 3:
                            est_id, comp_id = parts[1], parts[2]
                            if est_id not in notas:
                                notas[est_id] = {}
                            notas[est_id][comp_id] = val
                    elif key.startswith('autoeval_'):
                        est_id = key.split('_')[1]
                        if est_id not in componentes:
                            componentes[est_id] = {}
                        componentes[est_id]['autoevaluacion'] = val
                    elif key.startswith('examen_'):
                        est_id = key.split('_')[1]
                        if est_id not in componentes:
                            componentes[est_id] = {}
                        componentes[est_id]['examen_final'] = val
                    elif key.startswith('nivel_'):
                        parts = key.split('_')
                        if len(parts) == 3:
                            est_id, comp_id = parts[1], parts[2]
                            if est_id not in niveles:
                                niveles[est_id] = {}
                            niveles[est_id][comp_id] = val
                    elif key.startswith('recuperacion_'):
                        parts = key.split('_')
                        if len(parts) == 3:
                            est_id = parts[1]
                            if est_id not in recuperaciones:
                                recuperaciones[est_id] = {}
                            recuperaciones[est_id]['valor'] = val

            for est_id, competencias in notas.items():
                for comp_id, valor in competencias.items():
                    if valor is None or str(valor).strip() == '':
                        continue
                    nota_val = float(valor)
                    if nota_val < 0 or nota_val > 5:
                        msg = f"Nota fuera de rango (0-5): {nota_val}"
                        if request.is_json:
                            return jsonify({"success": False, "error": msg}), 400
                        flash(msg, "danger")
                        return redirect(url_for('docente.ver_planilla', grupo_id=grupo_id, materia_id=materia_id))

                    indicador = IndicadorLogro.query.filter_by(
                        competencia_materia_id=int(comp_id)
                    ).order_by(IndicadorLogro.id).first()

                    if not indicador:
                        indicador = IndicadorLogro(
                            competencia_materia_id=int(comp_id),
                            descripcion=f"Indicador para Competencia {comp_id}",
                            codigo=f"C{comp_id}"
                        )
                        db.session.add(indicador)
                        db.session.flush()

                    ev = EvaluacionEstudiante.query.filter_by(
                        estudiante_id=int(est_id),
                        indicador_id=indicador.id,
                        periodo_id=periodo_id
                    ).first()

                    if ev:
                        ev.calificacion = nota_val
                    else:
                        db.session.add(EvaluacionEstudiante(
                            estudiante_id=int(est_id),
                            indicador_id=indicador.id,
                            periodo_id=periodo_id,
                            calificacion=nota_val
                        ))

            for est_id, comps in niveles.items():
                for comp_id, nivel in comps.items():
                    if not nivel or str(nivel).strip() == '':
                        continue
                    indicador = IndicadorLogro.query.filter_by(
                        competencia_materia_id=int(comp_id)
                    ).order_by(IndicadorLogro.id).first()
                    if not indicador:
                        continue
                    ev = EvaluacionEstudiante.query.filter_by(
                        estudiante_id=int(est_id),
                        indicador_id=indicador.id,
                        periodo_id=periodo_id
                    ).first()
                    if ev:
                        ev.nivel_desempeño = nivel
                    else:
                        db.session.add(EvaluacionEstudiante(
                            estudiante_id=int(est_id),
                            indicador_id=indicador.id,
                            periodo_id=periodo_id,
                            nivel_desempeño=nivel
                        ))

            for est_id, comps in componentes.items():
                for tipo, valor in comps.items():
                    if valor is None or str(valor).strip() == '':
                        continue
                    nota_val = float(valor)
                    if nota_val < 0 or nota_val > 5:
                        msg = f"Componente fuera de rango (0-5): {nota_val}"
                        if request.is_json:
                            return jsonify({"success": False, "error": msg}), 400
                        flash(msg, "danger")
                        return redirect(url_for('docente.ver_planilla', grupo_id=grupo_id, materia_id=materia_id))

                    nc = NotaComponenteEstudiante.query.filter_by(
                        estudiante_id=int(est_id),
                        grupo_materia_id=asignacion.id,
                        periodo_academico_id=periodo_id,
                        tipo_componente=tipo
                    ).first()

                    if nc:
                        nc.calificacion = nota_val
                        nc.registrada_por = current_user.id
                    else:
                        db.session.add(NotaComponenteEstudiante(
                            estudiante_id=int(est_id),
                            grupo_materia_id=asignacion.id,
                            periodo_academico_id=periodo_id,
                            tipo_componente=tipo,
                            calificacion=nota_val,
                            registrada_por=current_user.id
                        ))

            for est_id, data_rec in recuperaciones.items():
                valor_rec = data_rec.get('valor')
                if valor_rec is None or str(valor_rec).strip() == '':
                    continue

                nota_val = float(valor_rec)

                nc = NotaComponenteEstudiante.query.filter_by(
                    estudiante_id=int(est_id),
                    grupo_materia_id=asignacion.id,
                    periodo_academico_id=periodo_id,
                    tipo_componente='recuperacion'
                ).first()

                if nc:
                    nc.calificacion = nota_val
                    nc.registrada_por = current_user.id
                else:
                    db.session.add(NotaComponenteEstudiante(
                        estudiante_id=int(est_id),
                        grupo_materia_id=asignacion.id,
                        periodo_academico_id=periodo_id,
                        tipo_componente='recuperacion',
                        calificacion=nota_val,
                        registrada_por=current_user.id
                    ))

            if ponderaciones:
                for comp_id, nuevo_pct in ponderaciones.items():
                    comp = CompetenciaEstudiante.query.filter_by(
                        id=int(comp_id), materia_id=materia_id
                    ).first()
                    if comp:
                        comp.porcentaje = float(nuevo_pct)

            db.session.commit()

            if request.is_json:
                return jsonify({"success": True, "message": "Notas guardadas correctamente"})

            flash("✅ Notas guardadas correctamente", "success")
            return redirect(url_for('docente.ver_planilla', grupo_id=grupo_id, materia_id=materia_id))

        except Exception as e:
            db.session.rollback()
            import traceback
            traceback.print_exc()
            error_msg = str(e.orig) if hasattr(e, 'orig') else str(e)

            if request.is_json:
                return jsonify({"success": False, "error": error_msg}), 500

            flash(f"Error al guardar: {error_msg}", "danger")
            return redirect(url_for('docente.ver_planilla', grupo_id=grupo_id, materia_id=materia_id))

    puede_editar = True
    try:
        result = db.session.execute(text("""
            SELECT permite_editar_notas 
            FROM configuracion_periodo 
            WHERE colegio_id = :colegio_id AND periodo_id = :periodo_id
        """), {
            "colegio_id": docente.colegio_id,
            "periodo_id": periodo_id
        }).fetchone()
        if result and result.permite_editar_notas is False:
            puede_editar = False
    except Exception:
        pass

    # ✅ AQUÍ ESTÁ EL ARREGLO: Ordenar por código (C1, C2... C10) en lugar de por ID
    competencias_raw = CompetenciaEstudiante.query.filter_by(
        materia_id=materia_id,
        grupo_id=grupo_id
    ).order_by(
        func.cast(func.substring(CompetenciaEstudiante.codigo, 2), db.Integer).asc()
    ).all()

    comp_ids = [c.id for c in competencias_raw]
    primer_indicador_por_comp = {}
    if comp_ids:
        todos_indicadores = IndicadorLogro.query.filter(
            IndicadorLogro.competencia_materia_id.in_(comp_ids)
        ).order_by(IndicadorLogro.competencia_materia_id, IndicadorLogro.id).all()
        for ind in todos_indicadores:
            if ind.competencia_materia_id not in primer_indicador_por_comp:
                primer_indicador_por_comp[ind.competencia_materia_id] = ind.id

    estructura = []
    for comp in competencias_raw:
        estructura.append({
            "id": comp.id,
            "nombre": comp.nombre,
            "codigo": comp.codigo or f"C{comp.id}",
            "porcentaje": float(comp.porcentaje) if comp.porcentaje else 0,
            "primer_indicador_id": primer_indicador_por_comp.get(comp.id)
        })

    estudiantes_raw = Estudiante.query.filter_by(
        grupo_id=grupo_id, activo=True
    ).order_by(Estudiante.apellido, Estudiante.nombre).all()

    estudiantes_ids = [e.id for e in estudiantes_raw]

    evaluaciones = EvaluacionEstudiante.query.filter(
        EvaluacionEstudiante.estudiante_id.in_(estudiantes_ids),
        EvaluacionEstudiante.periodo_id == periodo_id
    ).all()

    evals_por_indicador = {}
    for ev in evaluaciones:
        if ev.estudiante_id not in evals_por_indicador:
            evals_por_indicador[ev.estudiante_id] = {}
        descripcion_real = ev.indicador.descripcion_nivel if ev.indicador and ev.indicador.descripcion_nivel else (
            ev.indicador.descripcion if ev.indicador else "Sin descripción")
        evals_por_indicador[ev.estudiante_id][ev.indicador_id] = {
            "calificacion": float(ev.calificacion) if ev.calificacion is not None else None,
            "nivel_desempeño": ev.nivel_desempeño,
            "codigo_indicador": ev.indicador.codigo if ev.indicador else "",
            "descripcion_indicador": descripcion_real
        }

    evaluaciones_por_competencia = {}
    for est_id in estudiantes_ids:
        evaluaciones_por_competencia[est_id] = {}
        for comp in competencias_raw:
            primer_ind_id = primer_indicador_por_comp.get(comp.id)
            eval_data = None
            if primer_ind_id and primer_ind_id in evals_por_indicador.get(est_id, {}):
                eval_data = evals_por_indicador[est_id][primer_ind_id]

            descripcion_final = "Sin descripción"
            if eval_data and eval_data.get("calificacion") is not None:
                nota = float(eval_data["calificacion"])
                if nota >= 4.7:
                    nivel_buscado = "Superior"
                elif nota >= 4.0:
                    nivel_buscado = "Alto"
                elif nota >= 3.0:
                    nivel_buscado = "Basico"
                else:
                    nivel_buscado = "Bajo"
                for ind in IndicadorLogro.query.filter_by(competencia_materia_id=comp.id).all():
                    if ind.nivel == nivel_buscado:
                        descripcion_final = ind.descripcion_nivel or ind.descripcion or "Sin descripción"
                        break

            if eval_data:
                evaluaciones_por_competencia[est_id][comp.id] = {
                    "calificacion": eval_data.get("calificacion"),
                    "nivel_desempeño": eval_data.get("nivel_desempeño"),
                    "codigo_indicador": eval_data.get("codigo_indicador", ""),
                    "descripcion_indicador": descripcion_final
                }
            else:
                ind_b200 = IndicadorLogro.query.filter_by(
                    competencia_materia_id=comp.id,
                    nivel="Bajo"
                ).first()
                desc_b200 = ind_b200.descripcion_nivel if ind_b200 else "Sin descripción"
                evaluaciones_por_competencia[est_id][comp.id] = {
                    "calificacion": None,
                    "nivel_desempeño": None,
                    "codigo_indicador": "",
                    "descripcion_indicador": desc_b200
                }

    componentes = NotaComponenteEstudiante.query.filter(
        NotaComponenteEstudiante.estudiante_id.in_(estudiantes_ids),
        NotaComponenteEstudiante.grupo_materia_id == asignacion.id,
        NotaComponenteEstudiante.periodo_academico_id == periodo_id
    ).all()

    componentes_por_estudiante = {}
    for comp in componentes:
        if comp.estudiante_id not in componentes_por_estudiante:
            componentes_por_estudiante[comp.estudiante_id] = {}
        componentes_por_estudiante[comp.estudiante_id][comp.tipo_componente] = float(
            comp.calificacion) if comp.calificacion else None

    PCT_AUTOEVAL = 5.0
    PCT_EXAMEN = 20.0

    estudiantes = []
    for est in estudiantes_raw:
        piar_activo = False
        if hasattr(est, 'piar') and est.piar:
            piar_activo = getattr(est.piar, 'activo', False)

        evals_est = evaluaciones_por_competencia.get(est.id, {})
        comps_est = componentes_por_estudiante.get(est.id, {})

        nota_auto = comps_est.get("autoevaluacion")
        nota_examen = comps_est.get("examen_final")
        nota_recuperacion = comps_est.get("recuperacion")

        val_auto_calc = float(nota_auto) if nota_auto is not None else 0.0
        val_examen_calc = float(nota_examen) if nota_examen is not None else 0.0

        aporte_fijo = 0.0
        if nota_auto is not None:
            aporte_fijo += val_auto_calc * (PCT_AUTOEVAL / 100)
        if nota_examen is not None:
            aporte_fijo += val_examen_calc * (PCT_EXAMEN / 100)

        aporte_competencias = 0.0
        suma_pcts_docente = 0.0

        for comp in estructura:
            comp_id = comp["id"]
            pct_comp = comp["porcentaje"]
            suma_pcts_docente += pct_comp
            eval_data = evals_est.get(comp_id, {})
            nota_comp = eval_data.get("calificacion")
            if nota_comp is not None:
                val_comp = float(nota_comp)
                aporte_competencias += val_comp * (pct_comp / 100)

        puntaje_total = aporte_competencias + aporte_fijo
        definitiva = round(puntaje_total, 1)

        estudiantes.append({
            "id": est.id,
            "nombre": est.nombre or "",
            "apellido": est.apellido or "",
            "piar_activo": piar_activo,
            "evaluaciones": evaluaciones_por_competencia.get(est.id, {}),
            "autoeval": nota_auto,
            "examen": nota_examen,
            "nota_recuperacion": nota_recuperacion,
            "definitiva_calculada": definitiva,
            "suma_pcts_comps": suma_pcts_docente
        })

    return render_template(
        "docentes/planilla.html",
        grupo=grupo,
        materia=materia,
        periodo=periodo,
        estructura=estructura,
        estudiantes=estudiantes,
        pct_autoeval=PCT_AUTOEVAL,
        pct_examen=PCT_EXAMEN,
        puede_editar=puede_editar,
        tipo_captura=tipo_captura,
        activa_recuperacion=activa_recuperacion,
        nota_minima_recuperacion=nota_minima_recuperacion
    )

# ==========================================================
# OBSERVADOR Y CITACIONES
# ==========================================================
@docente_bp.route("/observador", methods=["GET", "POST"])
@login_required
def observador():
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.dashboard"))

    colegio = Colegio.query.get(docente.colegio_id)

    # Traer TODOS los grupos y estudiantes del colegio
    grupos = Grupo.query.filter_by(colegio_id=docente.colegio_id, activo=True).order_by(Grupo.grado, Grupo.nombre).all()

    # ✅ CORRECCIÓN: Concatenar grado + nombre para obtener "11° 1" en lugar de solo "11°"
    mapa_grupos = {g.id: f"{g.grado} {g.nombre}".strip() for g in grupos}

    # Consultar estudiantes SIN joinedload (porque grupo es columna, no relación)
    estudiantes = Estudiante.query.filter_by(
        colegio_id=docente.colegio_id,
        activo=True
    ).order_by(Estudiante.apellido, Estudiante.nombre).all()

    # ✅ PRE-PROCESAR EL NOMBRE DEL GRADO PARA CADA ESTUDIANTE
    for e in estudiantes:
        id_grupo = None

        if hasattr(e, 'grupo_id') and e.grupo_id is not None:
            id_grupo = e.grupo_id
        elif hasattr(e, 'grupo') and isinstance(e.grupo, int):
            id_grupo = e.grupo
        elif hasattr(e, 'grupo') and hasattr(e.grupo, 'id'):
            id_grupo = e.grupo.id

        if id_grupo and id_grupo in mapa_grupos:
            e.nombre_grupo_display = mapa_grupos[id_grupo]
        else:
            e.nombre_grupo_display = "Sin Grado"

    if request.method == "POST":
        try:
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
                return redirect(url_for("docente.observador"))

            # Concatenar todo en el informe
            informe_completo = f"CEL: {cel}\nARTÍCULO MANUAL: {articulo_manual}\n\nSITUACIÓN:\n{informe}\n\nVERSIÓN DEL ESTUDIANTE:\n{version_estudiante}\n\nACCIONES PEDAGÓGICAS:\n{acciones}"

            duplicada = Novedad.query.filter_by(
                estudiante_id=estudiante_id,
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
                return redirect(url_for("docente.observador"))

            nueva_novedad = Novedad(
                estudiante_id=estudiante_id,
                tipo_novedad=TipoNovedad[tipo_novedad_str],
                gravedad=TipoGravedad[gravedad_str],
                informe=informe_completo,
                fecha=fecha_obj,
                registrada_por=current_user.id
            )
            db.session.add(nueva_novedad)
            db.session.flush()  # Para obtener el ID antes del commit

            # Lógica de Alerta (Ligada al docente)
            if gravedad_str == 'TIPO_3':
                alerta_existente = Alerta.query.filter_by(estudiante_id=estudiante_id, activa=True).first()
                if not alerta_existente:
                    nueva_alerta = Alerta(
                        estudiante_id=estudiante_id,
                        tipo="CONVIVENCIAL",
                        descripcion=f"Alerta generada por falta Tipo 3: {informe[:100]}...",
                        activa=True,
                        atendida=False,
                        atendida_por=current_user.id
                    )
                    db.session.add(nueva_alerta)
                else:
                    alerta_existente.atendida_por = current_user.id

            # ✅ ALERTA AUTOMÁTICA A SECRETARÍA PARA IMPRESIÓN (Incluye Tipo 1, 2 y 3)
            if gravedad_str in ['TIPO_1', 'TIPO_2', 'TIPO_3']:
                estudiante_ref = Estudiante.query.get(estudiante_id)

                descripcion_alerta = (
                    f"ID_NOVEDAD:{nueva_novedad.id} | "
                    f"Imprimir observador de: {estudiante_ref.apellido}, {estudiante_ref.nombre} | "
                    f"Fecha: {fecha_obj.strftime('%d/%m/%Y')} | "
                    f"Gravedad: {gravedad_str}"
                )

                # ✅ CREAMOS SIEMPRE UNA NUEVA ALERTA PARA CADA NOVEDAD REGISTRADA
                alerta_impresion = Alerta(
                    estudiante_id=estudiante_id,
                    tipo="IMPRESION_OBSERVADOR",
                    descripcion=descripcion_alerta,
                    activa=True,
                    atendida=False
                )
                db.session.add(alerta_impresion)

            # ✅ Citación automática + alerta al superior inmediato (configurable)
            from app.services.convivencia_service import procesar_convivencia_por_novedad
            resumen_cit = procesar_convivencia_por_novedad(novedad=nueva_novedad, actor=current_user)

            db.session.commit()
            if resumen_cit.get("citacion_ids"):
                citacion_id = resumen_cit["citacion_ids"][0]
                flash("✅ Observación registrada. Se generó una citación: revísala/edítala antes de despachar.", "warning")
                return redirect(url_for("colegio.formato_citacion", citacion_id=citacion_id))
            flash("✅ Observación registrada exitosamente.", "success")
            return redirect(url_for("docente.observador"))

        except Exception as e:
            db.session.rollback()
            print(f"ERROR EN DB: {str(e)}")
            flash(f"Error al registrar novedad: {str(e)}", "danger")
            return redirect(url_for("docente.observador"))

    # Mostrar novedades recientes y AGRUPARLAS por estudiante
    novedades_raw = Novedad.query.join(Estudiante).filter(
        Estudiante.colegio_id == docente.colegio_id
    ).order_by(Novedad.fecha.desc()).all()

    # Citaciones vinculadas (por estudiante y por novedad) para mostrarlas en el historial
    estudiante_ids = list({n.estudiante_id for n in novedades_raw if n.estudiante_id})
    citaciones_por_est = {}
    if estudiante_ids:
        citaciones_raw = CitacionAcudiente.query.filter(
            CitacionAcudiente.estudiante_id.in_(estudiante_ids)
        ).order_by(
            CitacionAcudiente.fecha_citacion.desc().nullslast(),
            CitacionAcudiente.id.desc()
        ).all()
        for cit in citaciones_raw:
            citaciones_por_est.setdefault(cit.estudiante_id, []).append(cit)

    novedades_agrupadas = {}
    for nov in novedades_raw:
        est_id = nov.estudiante.id
        if est_id not in novedades_agrupadas:
            novedades_agrupadas[est_id] = {
                'estudiante': nov.estudiante,
                'novedades': [],
                'citaciones': citaciones_por_est.get(est_id, []),
            }
        novedades_agrupadas[est_id]['novedades'].append(nov)

    # Incluir estudiantes con citaciones pero sin novedades en el listado actual (caso borde)
    ids_en_historial = set(novedades_agrupadas.keys())
    for est_id, cits in citaciones_por_est.items():
        if est_id in ids_en_historial:
            continue
        est_obj = next((c.estudiante for c in cits if getattr(c, 'estudiante', None)), None)
        if est_obj:
            novedades_agrupadas[est_id] = {
                'estudiante': est_obj,
                'novedades': [],
                'citaciones': cits,
            }

    lista_agrupada = list(novedades_agrupadas.values())

    alertas_activas = Alerta.query.join(Estudiante).filter(
        Estudiante.colegio_id == docente.colegio_id,
        Alerta.activa == True,
        Alerta.atendida == False,
        Alerta.atendida_por == current_user.id
    ).all()

    return render_template(
        "docentes/observador.html",
        colegio=colegio,
        docente=docente,
        grupos=grupos,
        estudiantes=estudiantes,
        novedades_agrupadas=lista_agrupada,
        alertas_activas=alertas_activas,
        tipos_novedad=[t.value for t in TipoNovedad],
        tipos_gravedad=[g.value for g in TipoGravedad],
        layout="docentes/docente_base.html",
        observador_endpoint="docente.observador",
        observador_pdf_endpoint="docente.observador_pdf",
        resolver_alerta_endpoint="docente.resolver_alerta",
        puede_resolver_alertas=True,
        datetime=datetime,
    )

@docente_bp.route("/alerta/<int:alerta_id>/resolver", methods=["POST"])
@login_required
def resolver_alerta(alerta_id):
    if current_user.rol != 'docente':
        abort(403)

    alerta = Alerta.query.get_or_404(alerta_id)

    # Validar que la alerta esté asignada a este docente
    if alerta.atendida_por != current_user.id:
        flash("No tienes permiso para resolver esta alerta.", "danger")
        return redirect(url_for("docente.observador"))

    try:
        alerta.atendida = True
        alerta.activa = False
        alerta.fecha_atencion = datetime.now()
        db.session.commit()
        flash("✅ Alerta marcada como resuelta.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error: {str(e)}", "danger")

    return redirect(url_for("docente.observador"))


def _docente_citaciones_query(docente, solo_gestionables=False):
    """Alcance docente para citaciones.
    - Ver: estudiantes de sus grupos activos y/o citaciones registradas por el propio docente.
    - Gestionar: solo citaciones registradas por el propio docente (o autoría de novedad se valida por objeto).
    """
    mis_grupos = [gm.grupo_id for gm in GrupoMateria.query.filter_by(docente_id=docente.id, activo=True).all()]
    consulta = CitacionAcudiente.query.options(
        joinedload(CitacionAcudiente.estudiante).joinedload(Estudiante.grupo_rel),
        joinedload(CitacionAcudiente.acudiente),
        joinedload(CitacionAcudiente.novedad)
    ).join(Estudiante, CitacionAcudiente.estudiante_id == Estudiante.id).filter(
        Estudiante.colegio_id == docente.colegio_id
    )

    condiciones = [CitacionAcudiente.registrado_por == docente.usuario_id]
    if not solo_gestionables and mis_grupos:
        condiciones.append(Estudiante.grupo_id.in_(mis_grupos))

    consulta = consulta.filter(or_(*condiciones))
    return consulta


@docente_bp.route("/citaciones")
@login_required
def citaciones():
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.dashboard"))

    citaciones = _docente_citaciones_query(docente).order_by(
        CitacionAcudiente.fecha_creacion.desc().nullslast(), CitacionAcudiente.id.desc()
    ).all()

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

    return render_template(
        "citaciones/lista_citaciones.html",
        citaciones_agrupadas=list(agrupadas.values()),
        total_citaciones=len(citaciones),
        layout="docentes/docente_base.html",
        docente=docente,
        formato_endpoint='docente.formato_citacion'
    )


@docente_bp.route("/citaciones/<int:citacion_id>/formato")
@login_required
def formato_citacion(citacion_id):
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        abort(403)

    citacion = _docente_citaciones_query(docente, solo_gestionables=False).filter(CitacionAcudiente.id == citacion_id).first_or_404()
    from app.routes.colegio_routes import _contexto_formato_citacion, _docente_puede_gestionar_citacion
    puede_gestionar = _docente_puede_gestionar_citacion(docente, citacion, citacion.estudiante)
    ctx = _contexto_formato_citacion(
        citacion,
        layout="docentes/docente_base.html",
        pdf_endpoint='docente.citacion_pdf',
        volver_url=url_for('docente.citaciones'),
        modo_docente=True,
        enviar_impresion_endpoint='docente.enviar_citacion_impresion' if puede_gestionar else None,
        despachar_endpoint='docente.enviar_citacion_impresion' if puede_gestionar else None,
        solo_lectura=not puede_gestionar,
    )
    ctx['docente'] = docente
    ctx['puede_gestionar_citacion'] = puede_gestionar
    return render_template("citaciones/formato_citacion.html", **ctx)


@docente_bp.route("/citaciones/<int:citacion_id>/enviar-impresion", methods=["POST"])
@login_required
def enviar_citacion_impresion(citacion_id):
    if current_user.rol != 'docente':
        abort(403)
    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        abort(403)

    # Solo autor/generador puede despachar (docente relacionado: solo lectura)
    citacion = _docente_citaciones_query(docente, solo_gestionables=True).filter(CitacionAcudiente.id == citacion_id).first_or_404()
    estudiante = citacion.estudiante
    from app.routes.colegio_routes import (
        _extraer_campos_formato_citacion, _guardar_citacion_form_payload, _crear_alerta_impresion_citacion,
        _resolver_acudiente_citacion, _parse_citacion_form_payload
    )
    from app.services.citacion_notifier import enviar_citacion_por_correo

    campos = _extraer_campos_formato_citacion(request.form)
    if campos.get("fecha_cita_dt"):
        citacion.fecha_citacion = campos["fecha_cita_dt"]
    # Guardar siempre payload editable (incluye día y firma de quien cita)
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

    _, creada = _crear_alerta_impresion_citacion(citacion, estudiante)
    estado_prev = (citacion.estado or '').upper()
    if estado_prev in ('BORRADOR', 'PENDIENTE', '', 'PENDIENTE_ENVIO'):
        citacion.estado = 'DESPACHADA'
    db.session.commit()

    acudiente = _resolver_acudiente_citacion(citacion)
    payload = _parse_citacion_form_payload(citacion) or {}
    if not payload.get('fecha_cita'):
        payload['fecha_cita'] = campos.get('fecha_cita') or (citacion.fecha_citacion.strftime('%d/%m/%Y %H:%M') if citacion.fecha_citacion else '')
    if not payload.get('fecha_emision'):
        payload['fecha_emision'] = campos.get('fecha_emision')
    if not payload.get('dia_citacion_fecha_raw'):
        payload['dia_citacion_fecha_raw'] = campos.get('dia_citacion_fecha_raw') or ''
    if not payload.get('dia_citacion'):
        try:
            from app.routes.colegio_routes import _dia_semana_es, _nombre_quien_cita, _parse_fecha_date_raw
        except Exception:
            _dia_semana_es = lambda dt: ''
            _nombre_quien_cita = lambda c: ''
            _parse_fecha_date_raw = lambda v: None
        base_dt = _parse_fecha_date_raw(payload.get('dia_citacion_fecha_raw')) or citacion.fecha_citacion
        payload['dia_citacion'] = campos.get('dia_citacion') or _dia_semana_es(base_dt)
    try:
        from app.routes.colegio_routes import _nombre_quien_cita, _limpiar_texto_firma
    except Exception:
        _nombre_quien_cita = lambda c: ''
        _limpiar_texto_firma = lambda v, max_len=120: (v or '').strip()[:max_len]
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
        if resultado_correo.get('success'):
            citacion.estado = 'NOTIFICADA'
            citacion.fecha_notificacion = datetime.utcnow()
            db.session.commit()
        elif resultado_correo.get('skipped'):
            db.session.commit()
        else:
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
    return redirect(url_for('docente.citaciones'))


@docente_bp.route("/citaciones/<int:citacion_id>/pdf", methods=["POST"])
@login_required
def citacion_pdf(citacion_id):
    # Docente no descarga PDF directo: solo envía a impresión
    return redirect(url_for('docente.formato_citacion', citacion_id=citacion_id))




from flask import send_file


@docente_bp.route("/mis-permisos/imprimir/<int:id>")
@login_required
def imprimir_permiso_docente(id):
    permiso = Permiso.query.get_or_404(id)

    # Si no hay docente asociado, redirigir
    if not permiso.docente:
        flash("Error: No se encontraron datos del docente.", "danger")
        return redirect(url_for('docente.mis_permisos'))

    d = permiso.docente

    # Construir nombres seguros (evita "None" a toda costa)
    sol_nombre = d.nombre or ""
    sol_seg_nom = d.segundo_nombre or ""
    sol_apellido = d.apellido or ""
    sol_seg_ape = d.segundo_apellido or ""
    sol_doc = d.documento or ""

    # Nombre completo para la firma
    firma_sol = f"{sol_nombre} {sol_seg_nom} {sol_apellido} {sol_seg_ape}".strip()

    # Datos del rector/admin actual
    u = current_user
    rect_nom = u.nombre or ""
    rect_seg_nom = getattr(u, 'segundo_nombre', None) or ""
    rect_ape = u.apellido or ""
    rect_seg_ape = getattr(u, 'segundo_apellido', None) or ""
    firma_rect = f"{rect_nom} {rect_seg_nom} {rect_ape} {rect_seg_ape}".strip() or "Rector (a)"

    colegio = getattr(permiso, 'colegio', None) or getattr(d, 'colegio', None) or Colegio.query.get(getattr(d, 'colegio_id', None))
    escudo_pdf_src = None
    if colegio and getattr(colegio, 'escudo_path', None):
        try:
            from app.routes.colegio_routes import _escudo_abs_path
            abs_p = _escudo_abs_path(colegio.escudo_path)
            if abs_p and os.path.exists(abs_p):
                from pathlib import Path
                escudo_pdf_src = Path(abs_p).as_uri()
        except Exception:
            escudo_pdf_src = None

    return render_template(
        "docentes/planilla_permiso_pdf.html",
        permiso=permiso,
        docente=d,
        colegio=colegio,
        escudo_pdf_src=escudo_pdf_src,
        # Pasar variables simples y limpias
        sol_nombre=sol_nombre,
        sol_seg_nom=sol_seg_nom,
        sol_apellido=sol_apellido,
        sol_seg_ape=sol_seg_ape,
        sol_doc=sol_doc,
        firma_sol=firma_sol,
        firma_rect=firma_rect,
        now=datetime.now()
    )


# ============================================================
# EDITAR COMPETENCIA (Actualización de competencia madre e hijos)
# ============================================================
# ============================================================
# EDITAR COMPETENCIA (Actualización de competencia madre e hijos)
# ============================================================
@docente_bp.route("/competencias/<int:competencia_id>/editar", methods=["POST"])
@login_required
def editar_competencia(competencia_id):
    if current_user.rol != 'docente':
        abort(403)

    try:
        data = request.get_json()
        descripcion_madre = data.get('descripcion_madre', '').strip()
        indicadores = data.get('indicadores', {})  # {bajo: '...', basico: '...', ...}

        competencia = CompetenciaEstudiante.query.get_or_404(competencia_id)

        # 1. Actualizar la competencia madre
        competencia.descripcion = descripcion_madre
        competencia.nombre = descripcion_madre[:150]

        # 2. Actualizar los indicadores hijos
        for key, desc in indicadores.items():
            if not desc or not desc.strip():
                continue

            codigo_map = {
                'bajo': 'b200',
                'basico': 'B300',
                'alto': 'A400',
                'superior': 'S500'
            }
            codigo = codigo_map.get(key)
            if not codigo:
                continue

            # ✅ Búsqueda sin importar mayúsculas/minúsculas
            ind = IndicadorLogro.query.filter(
                IndicadorLogro.competencia_materia_id == competencia.id,
                IndicadorLogro.codigo.ilike(codigo)
            ).first()

            if ind:
                ind.descripcion = desc.strip()
                ind.descripcion_nivel = desc.strip()
                print(f"✅ Indicador {ind.codigo} actualizado a: {desc.strip()}")
            else:
                print(f"⚠️ No se encontró indicador con código {codigo} para competencia {competencia.id}")

        db.session.commit()
        return jsonify({"success": True, "message": "Competencia actualizada correctamente"})

    except Exception as e:
        db.session.rollback()
        print(f"❌ Error al editar competencia: {e}")
        return jsonify({"error": str(e)}), 500
@docente_bp.route("/competencias/<int:competencia_id>/datos", methods=["GET"])
@login_required
def datos_competencia(competencia_id):
    if current_user.rol != 'docente':
        abort(403)

    comp = CompetenciaEstudiante.query.get_or_404(competencia_id)
    indicadores = IndicadorLogro.query.filter_by(competencia_materia_id=comp.id).order_by(IndicadorLogro.orden).all()

    data = {
        "id": comp.id,
        "descripcion_madre": comp.descripcion,
        "indicadores": {}
    }

    for ind in indicadores:
        key = ind.codigo.lower() if ind.codigo else ""
        # Mapear códigos a llaves
        if 'b200' in key or ind.nivel == 'Bajo': key = 'bajo'
        elif 'b300' in key or ind.nivel == 'Basico': key = 'basico'
        elif 'a400' in key or ind.nivel == 'Alto': key = 'alto'
        elif 's500' in key or ind.nivel == 'Superior': key = 'superior'

        data["indicadores"][key] = ind.descripcion_nivel or ind.descripcion or ""

    return jsonify(data)


# ============================================================
# CREAR PREGUNTA MANUAL (BANCO DE PREGUNTAS)
# ============================================================
@docente_bp.route("/banco-preguntas/nueva", methods=["GET", "POST"])
@login_required
def nueva_pregunta_banco():
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("No se encontró perfil de docente.", "danger")
        return redirect(url_for("docente.dashboard"))

    # ✅ FIX: Traer SOLO las materias que el docente tiene asignadas
    materias = db.session.query(Materia).join(
        GrupoMateria, GrupoMateria.materia_id == Materia.id
    ).filter(
        GrupoMateria.docente_id == docente.id,
        GrupoMateria.activo == True,
        Materia.estado == True
    ).distinct().order_by(Materia.nombre).all()

    if request.method == "POST":
        try:
            texto = request.form.get("texto", "").strip()
            materia_id = request.form.get("materia_id")
            opcion_a = request.form.get("opcion_a", "").strip()
            opcion_b = request.form.get("opcion_b", "").strip()
            opcion_c = request.form.get("opcion_c", "").strip()
            opcion_d = request.form.get("opcion_d", "").strip()
            respuesta_correcta = request.form.get("respuesta_correcta", "").strip()
            explicacion = request.form.get("explicacion", "").strip()
            dificultad = request.form.get("dificultad", "media")
            tema = request.form.get("tema", "").strip()

            tipo_contexto = request.form.get("tipo_contexto", "texto")
            archivo_contexto = request.files.get("archivo_contexto")

            if not texto or not materia_id or not respuesta_correcta:
                flash("Texto, materia y respuesta correcta son obligatorios.", "danger")
                return redirect(url_for("docente.nueva_pregunta_banco"))

            opciones = {
                "A": opcion_a,
                "B": opcion_b,
                "C": opcion_c,
                "D": opcion_d
            }

            contexto = None
            if tipo_contexto in ['imagen', 'video'] and archivo_contexto and archivo_contexto.filename:
                # 1. Preparar el archivo y nombre único
                extension = os.path.splitext(secure_filename(archivo_contexto.filename))[1]
                nombre_unico = f"{uuid.uuid4().hex}{extension}"

                # 2. Conectar a Supabase usando las variables de entorno
                supabase_url = os.environ.get("SUPABASE_URL")
                supabase_key = os.environ.get("SUPABASE_KEY")

                if not supabase_url or not supabase_key:
                    raise Exception("Faltan las credenciales de Supabase en el archivo .env")

                supabase: Client = create_client(supabase_url, supabase_key)

                # 3. Leer el archivo en memoria y subirlo al bucket 'contexto'
                contenido_archivo = archivo_contexto.read()
                supabase.storage.from_("contexto").upload(
                    path=nombre_unico,
                    file=contenido_archivo,
                    file_options={"content-type": archivo_contexto.mimetype}
                )

                # 4. Obtener la URL pública de Supabase
                url_publica = supabase.storage.from_("contexto").get_public_url(nombre_unico)

                contexto = {
                    "tipo": tipo_contexto,
                    "src": url_publica
                }

            nueva_pregunta = Pregunta(
                tipo='icfes',
                texto=texto,
                opciones=opciones,
                respuesta_correcta=respuesta_correcta,
                explicacion=explicacion if explicacion else None,
                tema=tema if tema else None,
                dificultad=dificultad,
                materia_id=int(materia_id),
                docente_id=docente.id,
                colegio_id=docente.colegio_id,
                activo=True,
                fecha_creacion=datetime.now(),
                contexto=contexto
            )
            db.session.add(nueva_pregunta)
            db.session.commit()

            flash("✅ Pregunta creada y agregada al banco exitosamente.", "success")
            return redirect(url_for("docente.banco_preguntas"))

        except Exception as e:
            db.session.rollback()
            flash(f"Error al crear pregunta: {str(e)}", "danger")
            return redirect(url_for("docente.nueva_pregunta_banco"))

    return render_template(
        "docentes/banco_preguntas_form.html",
        materias=materias,
        docente=docente
    )


@docente_bp.route("/api/ia/plan-recuperacion", methods=["POST"])
@login_required
def plan_recuperacion_ia():
    """Genera un plan de recuperación basado en los indicadores de logro con nota baja."""
    if current_user.rol != 'docente':
        abort(403)

    data = request.get_json()
    est_id = data.get('estudiante_id')
    mat_id = data.get('materia_id')
    per_id = data.get('periodo_id')

    if not all([est_id, mat_id, per_id]):
        return jsonify({"success": False, "error": "Faltan parámetros requeridos"}), 400

    try:
        # 1. Buscar los indicadores de logro donde el estudiante tiene nota baja (< 3.0)
        from app.models.indicador_logro import IndicadorLogro
        from app.models.evaluacion_estudiante import EvaluacionEstudiante
        from app.models.CompetenciaEstudiante import CompetenciaEstudiante

        evaluaciones_bajas = db.session.query(EvaluacionEstudiante, IndicadorLogro). \
            join(IndicadorLogro, EvaluacionEstudiante.indicador_id == IndicadorLogro.id). \
            join(CompetenciaEstudiante, IndicadorLogro.competencia_materia_id == CompetenciaEstudiante.id). \
            filter(
            EvaluacionEstudiante.estudiante_id == est_id,
            EvaluacionEstudiante.periodo_id == per_id,
            CompetenciaEstudiante.materia_id == mat_id,
            EvaluacionEstudiante.calificacion < 3.0
        ).all()

        if not evaluaciones_bajas:
            return jsonify({
                "success": True,
                "fortalezas": ["El estudiante no tiene notas bajas en esta materia."],
                "debilidades": [],
                "plan_apoyo": "No se requiere plan de recuperación."
            })

        # 2. Construir el contexto para la IA (Buscando la relación de forma segura)
        contexto_notas = []
        for ev, ind in evaluaciones_bajas:
            # Buscamos la competencia usando la relación correcta (puede ser 'competencia' o 'competencia_materia_rel')
            competencia = getattr(ind, 'competencia_materia', None)
            if not competencia:
                # Si no se llama así, intentamos con el nombre de la clase en minúsculas
                competencia = getattr(ind, 'competencia', None)

            contexto_notas.append({
                "competencia": competencia.nombre if competencia else "Competencia General",
                "codigo": competencia.codigo if competencia else "N/A",
                "indicador": ind.descripcion or "Sin descripción",
                "nota": float(ev.calificacion) if ev.calificacion else 0.0
            })

        # 3. Llamar al servicio de IA
        from app.services.ia_service import generar_analisis_pedagogico
        resultado_ia = generar_analisis_pedagogico(contexto_notas)

        return jsonify({
            "success": True,
            "fortalezas": resultado_ia.get('fortalezas', []),
            "debilidades": resultado_ia.get('debilidades', []),
            "plan_apoyo": resultado_ia.get('plan_apoyo', '')
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

# 1. RUTA PARA OBTENER INDICADORES BAJOS (MANUAL)
@docente_bp.route("/api/plan-refuerzo", methods=["POST"])
@login_required
def plan_refuerzo():
    """Obtiene los indicadores de logro con nota baja para el plan de refuerzo."""
    if current_user.rol != 'docente':
        abort(403)

    data = request.get_json()
    est_id = data.get('estudiante_id')
    mat_id = data.get('materia_id')
    per_id = data.get('periodo_id')

    if not all([est_id, mat_id, per_id]):
        return jsonify({"success": False, "error": "Faltan parámetros"}), 400

    try:
        from app.models.indicador_logro import IndicadorLogro
        from app.models.evaluacion_estudiante import EvaluacionEstudiante
        from app.models.CompetenciaEstudiante import CompetenciaEstudiante
        from app.models.estudiante import Estudiante

        # ✅ OBTENER GRUPO_ID INTERNAMENTE DESDE EL ESTUDIANTE (SIN DEPENDER DEL FRONTEND)
        estudiante = Estudiante.query.get(est_id)
        if not estudiante or not estudiante.grupo_id:
            return jsonify({"success": False, "error": "Estudiante o grupo no encontrado"}), 404

        grupo_id = estudiante.grupo_id

        # 1. OBTENER COMPETENCIAS ORDENADAS POR CÓDIGO (IGUAL QUE LA PLANILLA)
        competencias_raw = CompetenciaEstudiante.query.filter_by(
            materia_id=mat_id,
            grupo_id=grupo_id
        ).order_by(CompetenciaEstudiante.codigo.asc()).all()

        debilidades = []

        # 2. RECORRER CADA COMPETENCIA EN ORDEN Y BUSCAR SU INDICADOR BAJO
        for comp in competencias_raw:
            # Buscar el indicador específico de nivel 'Bajo' para esta competencia
            ind_bajo = IndicadorLogro.query.filter_by(
                competencia_materia_id=comp.id,
                nivel='Bajo'
            ).first()

            if not ind_bajo:
                continue

            # Buscar la evaluación del estudiante para ESE indicador específico
            ev = EvaluacionEstudiante.query.filter_by(
                estudiante_id=est_id,
                indicador_id=ind_bajo.id,
                periodo_id=per_id
            ).first()

            # Solo agregar si existe evaluación y la nota es menor a 3.0
            if ev and ev.calificacion is not None and float(ev.calificacion) < 3.0:
                debilidades.append({
                    "competencia_codigo": comp.codigo or f"C{comp.id}",
                    "competencia_nombre": comp.nombre,
                    "indicador_descripcion": ind_bajo.descripcion_nivel or ind_bajo.descripcion or "Sin descripción",
                    "nota": float(ev.calificacion)
                })

        return jsonify({"success": True, "debilidades": debilidades})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

# 2. RUTA PARA GUARDAR EL PLAN MANUAL


@docente_bp.route("/guardar-plan-refuerzo-form/<int:estudiante_id>/<int:materia_id>/<int:periodo_id>", methods=["POST"])
@login_required
def guardar_plan_refuerzo_form(estudiante_id, materia_id, periodo_id):
    """Guarda el plan de refuerzo manual como una evaluación tipo 'Refuerzo' en la tabla examenes."""
    if current_user.rol != 'docente':
        abort(403)

    actividades = request.form.get("actividades", "").strip()

    if not actividades:
        flash("Debes escribir las actividades del plan de refuerzo.", "warning")
        return redirect(url_for('docente.formulario_plan_refuerzo', estudiante_id=estudiante_id, materia_id=materia_id,
                                periodo_id=periodo_id))

    try:
        from app.models.docente import Docente
        from app.models.examen import Examen
        from app.models.tipo_examen import TipoExamen

        docente = Docente.query.filter_by(usuario_id=current_user.id).first()

        # 1. Obtener el tipo "Refuerzo" (o crearlo si no existe)
        tipo_refuerzo = TipoExamen.query.filter_by(nombre='Refuerzo').first()
        if not tipo_refuerzo:
            tipo_refuerzo = TipoExamen(nombre='Refuerzo', activo=True)
            db.session.add(tipo_refuerzo)
            db.session.flush()

        # 2. Procesar MÚLTIPLES archivos (si se subieron)
        archivos = request.files.getlist('archivo_refuerzo')
        rutas_archivos = []

        for archivo in archivos:
            if archivo and archivo.filename:
                extension = os.path.splitext(secure_filename(archivo.filename))[1]
                nombre_unico = f"refuerzo_{uuid.uuid4().hex}{extension}"
                upload_folder = os.path.join(current_app.static_folder, 'uploads', 'refuerzos')
                if not os.path.exists(upload_folder):
                    os.makedirs(upload_folder)
                ruta_archivo = os.path.join(upload_folder, nombre_unico)
                archivo.save(ruta_archivo)
                rutas_archivos.append(f"/static/uploads/refuerzos/{nombre_unico}")

        # Convertir la lista de rutas a un JSON string para guardar en la BD
        ruta_archivo_json = json.dumps(rutas_archivos) if rutas_archivos else None

        # 3. Crear el examen (refuerzo) e incluir el TAG [EST:ID] en el título
        titulo_refuerzo = f"Plan de Refuerzo [EST:{estudiante_id}] - {actividades[:30]}..."

        nuevo_refuerzo = Examen(
            titulo=titulo_refuerzo,
            nombre=titulo_refuerzo,
            descripcion=actividades,
            materia_id=materia_id,
            colegio_id=current_user.colegio_id,
            docente_id=docente.id,
            tipo_examen_id=tipo_refuerzo.id,
            fecha_creacion=datetime.now(),
            activo=True,
            eliminado=False,
            archivo_json=ruta_archivo_json
        )
        db.session.add(nuevo_refuerzo)
        db.session.commit()

        flash("✅ Plan de refuerzo guardado correctamente.", "success")

        estudiante = Estudiante.query.get(estudiante_id)
        return redirect(url_for('docente.ver_planilla', grupo_id=estudiante.grupo_id, materia_id=materia_id))

    except Exception as e:
        db.session.rollback()
        flash(f"Error al guardar: {str(e)}", "danger")
        return redirect(url_for('docente.formulario_plan_refuerzo', estudiante_id=estudiante_id, materia_id=materia_id,
                                periodo_id=periodo_id))


@docente_bp.route("/plan-refuerzo/<int:estudiante_id>/<int:materia_id>/<int:periodo_id>")
@login_required
def formulario_plan_refuerzo(estudiante_id, materia_id, periodo_id):
    if current_user.rol != 'docente':
        abort(403)

    docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    if not docente:
        flash("Perfil de docente no encontrado.", "danger")
        return redirect(url_for("docente.dashboard"))

    estudiante = Estudiante.query.get_or_404(estudiante_id)
    materia = Materia.query.get_or_404(materia_id)
    periodo = PeriodoAcademico.query.get_or_404(periodo_id)

    from app.models.indicador_logro import IndicadorLogro
    from app.models.evaluacion_estudiante import EvaluacionEstudiante
    from app.models.CompetenciaEstudiante import CompetenciaEstudiante
    from app.models.examen import Examen
    from app.models.tipo_examen import TipoExamen
    import json

    # 1. Competencias y notas (Lógica que ya funcionaba)
    competencias_materia = CompetenciaEstudiante.query.filter_by(
        materia_id=materia_id, grupo_id=estudiante.grupo_id
    ).order_by(CompetenciaEstudiante.id.asc()).all()

    comp_ids = [c.id for c in competencias_materia]
    primer_indicador_por_comp = {}
    if comp_ids:
        todos_indicadores = IndicadorLogro.query.filter(
            IndicadorLogro.competencia_materia_id.in_(comp_ids)
        ).order_by(IndicadorLogro.competencia_materia_id, IndicadorLogro.id).all()
        for ind in todos_indicadores:
            if ind.competencia_materia_id not in primer_indicador_por_comp:
                primer_indicador_por_comp[ind.competencia_materia_id] = ind.id

    evaluaciones = EvaluacionEstudiante.query.filter(
        EvaluacionEstudiante.estudiante_id == estudiante_id,
        EvaluacionEstudiante.periodo_id == periodo_id
    ).all()

    evals_por_indicador = {}
    for ev in evaluaciones:
        evals_por_indicador[ev.indicador_id] = {
            "calificacion": float(ev.calificacion) if ev.calificacion is not None else None,
            "nivel_desempeño": ev.nivel_desempeño
        }

    debilidades = []
    for comp in competencias_materia:
        primer_ind_id = primer_indicador_por_comp.get(comp.id)
        eval_data = evals_por_indicador.get(primer_ind_id) if primer_ind_id else None

        if eval_data and eval_data.get("calificacion") is not None:
            nota = eval_data["calificacion"]
            if nota < 3.0:
                comp_code = comp.codigo or f"C{comp.id}"
                etiqueta = f"{comp_code}-Bajo"
                ind_bajo = IndicadorLogro.query.filter_by(competencia_materia_id=comp.id, nivel='Bajo').first()
                descripcion = ind_bajo.descripcion_nivel if ind_bajo else "No alcanza los conceptos básicos."
                debilidades.append({
                    "codigo": etiqueta, "descripcion": descripcion, "nota": nota
                })

    # 2. Buscar archivos y el ÚLTIMO TEXTO guardado
    tipo_refuerzo = TipoExamen.query.filter_by(nombre='Refuerzo').first()
    archivos_subidos = []
    actividades_actuales = ""

    if tipo_refuerzo:
        # Buscamos ordenados por fecha descendente para traer el último
        refuerzos = Examen.query.filter(
            Examen.docente_id == docente.id,
            Examen.materia_id == materia_id,
            Examen.tipo_examen_id == tipo_refuerzo.id,
            Examen.activo == True,
            Examen.titulo.like(f"%[EST:{estudiante_id}]%")
        ).order_by(Examen.fecha_creacion.desc()).all()

        # Recorremos todos los refuerzos para juntar TODOS los archivos
        for r in refuerzos:
            if not actividades_actuales and r.descripcion:
                actividades_actuales = r.descripcion  # Tomamos la descripción del más reciente

            if r.archivo_json:
                try:
                    rutas = json.loads(r.archivo_json)
                    for ruta in rutas:
                        archivos_subidos.append({
                            "ruta": ruta,
                            "nombre": ruta.split('/')[-1],
                            "fecha": r.fecha_creacion.strftime('%d/%m/%Y %H:%M') if r.fecha_creacion else 'Sin fecha'
                        })
                except:
                    pass

    return render_template(
        "docentes/formulario_refuerzo.html",
        estudiante=estudiante,
        materia=materia,
        periodo=periodo,
        debilidades=debilidades,
        archivos_subidos=archivos_subidos,
        actividades_actuales=actividades_actuales  # ✅ Enviamos el texto al HTML
    )


# ==========================================
# RUTAS PARA EL BANCO DE PREGUNTAS (VER / ELIMINAR)
# ==========================================

@docente_bp.route("/api/pregunta/<int:pregunta_id>", methods=["GET"])
@login_required
def api_ver_pregunta(pregunta_id):
    """Devuelve los datos de una pregunta en formato JSON para el modal."""
    if current_user.rol != 'docente':
        abort(403)

    from app.models.pregunta import Pregunta
    pregunta = Pregunta.query.get_or_404(pregunta_id)

    # Verificación de seguridad: que la pregunta sea del colegio del docente
    if pregunta.colegio_id != current_user.colegio_id:
        abort(403)

    # Extraer opciones (asumiendo que se guardan en el JSON 'opciones')
    opciones = pregunta.opciones or {}

    return jsonify({
        "id": pregunta.id,
        "texto": pregunta.texto,
        "materia": pregunta.materia.nombre if pregunta.materia else "Sin materia",
        "tema": pregunta.tema or "Sin tema",
        "dificultad": pregunta.dificultad or "Media",
        "contexto_texto": pregunta.contexto.get('texto') if pregunta.contexto else None,
        "opcion_a": opciones.get('A', ''),
        "opcion_b": opciones.get('B', ''),
        "opcion_c": opciones.get('C', ''),
        "opcion_d": opciones.get('D', ''),
        "respuesta_correcta": pregunta.respuesta_correcta,
        "explicacion": pregunta.explicacion or ""
    })


@docente_bp.route("/api/pregunta/<int:pregunta_id>/eliminar", methods=["POST"])
@login_required
def api_eliminar_pregunta(pregunta_id):
    """Elimina (o desactiva) una pregunta del banco."""
    if current_user.rol != 'docente':
        abort(403)

    from app.models.pregunta import Pregunta
    pregunta = Pregunta.query.get_or_404(pregunta_id)

    # Verificación de seguridad
    if pregunta.colegio_id != current_user.colegio_id:
        return jsonify({"success": False, "error": "No tienes permiso para eliminar esta pregunta."}), 403

    try:
        # En lugar de borrar físicamente (que puede romper exámenes), la desactivamos
        pregunta.activo = False
        db.session.commit()
        return jsonify({"success": True, "message": "Pregunta eliminada correctamente del banco."})
    except Exception as e:
        db.session.rollback()
        return jsonify({"success": False, "error": str(e)}), 500


from weasyprint import HTML
from flask import make_response


@docente_bp.route("/observador/imprimir-pdf/<int:estudiante_id>")
@login_required
def observador_pdf(estudiante_id):
    """Genera PDF oficial del observador usando WeasyPrint"""
    if current_user.rol not in ['docente', 'secretaria', 'coordinador', 'admin_colegio']:
        abort(403)

    estudiante = Estudiante.query.get_or_404(estudiante_id)
    if estudiante.colegio_id != current_user.colegio_id:
        abort(403)

    novedad_ref_id = request.args.get('novedad_id', type=int)
    if novedad_ref_id:
        novedad_ref = Novedad.query.get(novedad_ref_id)
    else:
        novedad_ref = Novedad.query.filter_by(
            estudiante_id=estudiante_id
        ).order_by(Novedad.fecha.desc()).first()

    if current_user.rol == 'docente':
        docente = Docente.query.filter_by(usuario_id=current_user.id).first()
    else:
        docente = None
        if novedad_ref and novedad_ref.registrada_por:
            docente = Docente.query.filter_by(
                usuario_id=novedad_ref.registrada_por
            ).first()
            if not docente:
                docente = Usuario.query.get(novedad_ref.registrada_por)

    colegio = Colegio.query.get(estudiante.colegio_id)

    # 3. ✅ CORRECCIÓN GRADO: priorizar la relación grupo_rel
    grado_nombre = "Sin Grado"

    # Opción A: relationship grupo_rel
    grupo_obj = getattr(estudiante, 'grupo_rel', None)
    # Opción B: fallback por grupo_id
    if not grupo_obj and getattr(estudiante, 'grupo_id', None):
        grupo_obj = Grupo.query.get(estudiante.grupo_id)

    if grupo_obj:
        partes_grado = [
            getattr(grupo_obj, 'grado', None),
            getattr(grupo_obj, 'nombre', None)
        ]
        grado_nombre = " ".join([p for p in partes_grado if p]).strip() or "Sin Grado"
    # Opción C: último fallback vía relación
    elif getattr(estudiante, 'grupo_rel', None) and estudiante.grupo_rel.nombre:
        grado_nombre = estudiante.grupo_rel.nombre.strip()

    # 4. Buscar novedad específica o última
    novedad_id = request.args.get('novedad_id', type=int)
    if novedad_id:
        ultima_novedad = Novedad.query.get(novedad_id)
    else:
        ultima_novedad = Novedad.query.filter_by(
            estudiante_id=estudiante_id
        ).order_by(Novedad.fecha.desc()).first()

    # Objeto dummy por seguridad
    novedad_obj = ultima_novedad if ultima_novedad else type('obj', (object,), {
        'fecha': datetime.now(), 'gravedad': type('val', (object,), {'value': ''})(),
        'tipo_novedad': type('val', (object,), {'value': ''})(), 'descargo': None
    })()

    # 5. ✅ EXTRACCIÓN DE TEXTO INFALIBLE
    informe_texto = ultima_novedad.informe if ultima_novedad else ""
    situacion = acciones = cel = articulo = version_estudiante = ""

    if ultima_novedad and informe_texto:
        import re
        import unicodedata
        texto_orig = unicodedata.normalize(
            'NFC', informe_texto.replace('\r\n', '\n').replace('\r', '\n')
        )
        texto_lower = texto_orig.lower()

        def buscar_y_extraer(marcador_busqueda, marcadores_corte):
            idx_start_lower = texto_lower.find(marcador_busqueda.lower())
            if idx_start_lower == -1:
                return ""

            start_pos = idx_start_lower + len(marcador_busqueda)
            end_pos = len(texto_orig)

            for corte in marcadores_corte:
                idx_corte = texto_lower.find(corte.lower(), idx_start_lower + 1)
                if idx_corte != -1 and idx_corte < end_pos:
                    end_pos = idx_corte

            raw_content = texto_orig[start_pos:end_pos]
            clean_content = re.sub(r'\n\s*\n', '\n', raw_content).strip()
            return clean_content

        cortes_comunes = ["CEL:", "ARTÍCULO MANUAL:", "SITUACIÓN:",
                          "VERSIÓN DEL ESTUDIANTE:", "VERSION DEL ESTUDIANTE:",
                          "DESCARGO:", "ACCIONES PEDAGÓGICAS:", "ACCIONES:"]

        cel = buscar_y_extraer("CEL:", cortes_comunes)
        articulo = buscar_y_extraer("ARTÍCULO MANUAL:", cortes_comunes)
        situacion = buscar_y_extraer("SITUACIÓN:", cortes_comunes)

        version_estudiante = buscar_y_extraer("VERSIÓN DEL ESTUDIANTE:", cortes_comunes)
        if not version_estudiante:
            version_estudiante = buscar_y_extraer("VERSION DEL ESTUDIANTE:", cortes_comunes)
        if not version_estudiante:
            version_estudiante = buscar_y_extraer("DESCARGO:", cortes_comunes)

        acciones = buscar_y_extraer("ACCIONES PEDAGÓGICAS:", cortes_comunes)
        if not acciones:
            acciones = buscar_y_extraer("ACCIONES:", cortes_comunes)

    # 6. Renderizar
    escudo_pdf_src = None
    if colegio and getattr(colegio, 'escudo_path', None):
        try:
            from app.routes.colegio_routes import _escudo_abs_path
            abs_p = _escudo_abs_path(colegio.escudo_path)
            if abs_p and os.path.exists(abs_p):
                from pathlib import Path
                escudo_pdf_src = Path(abs_p).as_uri()
        except Exception:
            escudo_pdf_src = None

    html_content = render_template(
        "pdf/observacion_pdf.html",
        estudiante=estudiante,
        docente=docente,
        colegio=colegio,
        grado_nombre=grado_nombre,
        novedad=novedad_obj,
        cel=cel,
        articulo=articulo,
        situacion=situacion,
        version_estudiante=version_estudiante,
        acciones=acciones,
        datetime=datetime,
        escudo_pdf_src=escudo_pdf_src,
    )

    pdf = HTML(string=html_content, base_url=request.url_root).write_pdf()
    response = make_response(pdf)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'inline; filename=observador_{estudiante_id}.pdf'
    return response