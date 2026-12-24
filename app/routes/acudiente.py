from flask import Blueprint, render_template, redirect, url_for, flash, abort, request, make_response
from flask_login import current_user

from app.services.acudiente_service import AcudienteService
from functools import wraps

acudiente_bp = Blueprint('acudiente', __name__, url_prefix='/acudiente')


def login_required_acudiente(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Por favor inicia sesión', 'warning')
            return redirect(url_for('auth.login'))

        if current_user.rol != 'acudiente':
            flash('No tienes acceso a esta sección', 'danger')
            return redirect(url_for('auth.login'))

        return f(*args, **kwargs)

    return decorated_function


@acudiente_bp.route('/')
@login_required_acudiente
def dashboard():
    """Dashboard principal del acudiente"""
    service = AcudienteService()
    user_id = current_user.id

    estudiantes = service.get_estudiantes_by_acudiente(user_id)
    novedades_recientes = service.get_novedades_recientes(estudiantes_ids=[e['id'] for e in estudiantes])
    citaciones_pendientes = service.get_citaciones_pendientes(estudiantes_ids=[e['id'] for e in estudiantes])

    return render_template('acudientes/dashboard_acudiente.html',
                           estudiantes=estudiantes,
                           novedades_recientes=novedades_recientes,
                           citaciones_pendientes=citaciones_pendientes)


@acudiente_bp.route('/mis-estudiantes')
@login_required_acudiente
def mis_estudiantes():
    """Lista de estudiantes a cargo"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)
    return render_template('acudientes/mis_estudiantes.html', estudiantes=estudiantes)


@acudiente_bp.route('/estudiante/<int:estudiante_id>')
@login_required_acudiente
def estudiante_detalle(estudiante_id):
    """Detalle completo de un estudiante (usa la vista simple para evitar errores)"""
    service = AcudienteService()
    user_id = current_user.id

    if not service.verificar_pertenencia(user_id, estudiante_id):
        flash('No tienes acceso a este estudiante', 'danger')
        return redirect(url_for('acudiente.mis_estudiantes'))

    estudiante = service.get_estudiante_info(estudiante_id)
    calificaciones = service.get_calificaciones(estudiante_id)
    promedio_general = service.get_promedio_general(estudiante_id)
    asistencia_stats = service.get_asistencia_stats(estudiante_id)

    return render_template('acudientes/detalle_estudiante.html',
                           estudiante=estudiante,
                           calificaciones=calificaciones,
                           promedio_general=promedio_general,
                           asistencia_stats=asistencia_stats)


@acudiente_bp.route('/calificaciones')
@login_required_acudiente
def calificaciones():
    """Vista de calificaciones de todos los estudiantes"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)

    for est in estudiantes:
        est['calificaciones'] = service.get_calificaciones(est['id'])

    return render_template('acudientes/calificaciones.html', estudiantes=estudiantes)


@acudiente_bp.route('/asistencia')
@login_required_acudiente
def asistencia():
    """Vista de asistencia de todos los estudiantes"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)

    for est in estudiantes:
        est['asistencia_stats'] = service.get_asistencia_stats(est['id'])
        est['asistencias'] = service.get_asistencias_recientes(est['id'])

    return render_template('acudientes/asistencia.html', estudiantes=estudiantes)


@acudiente_bp.route('/examenes')
@login_required_acudiente
def examenes():
    """Vista de exámenes de los estudiantes"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)

    for est in estudiantes:
        est['examenes'] = service.get_examenes_estudiante(est['id'])

    return render_template('acudientes/examenes.html', estudiantes=estudiantes)


@acudiente_bp.route('/novedades')
@login_required_acudiente
def novedades():
    """Vista de todas las novedades (AHORA SÍ ENVÍA LOS DATOS)"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)

    for est in estudiantes:
        est['novedades'] = service.get_novedades_estudiante(est['id'])

    return render_template('acudientes/novedades.html', estudiantes=estudiantes)


@acudiente_bp.route('/citaciones')
@login_required_acudiente
def citaciones():
    """Vista de todas las citaciones"""
    service = AcudienteService()
    user_id = current_user.id
    estudiantes = service.get_estudiantes_by_acudiente(user_id)

    for est in estudiantes:
        est['citaciones'] = service.get_citaciones_estudiante(est['id'])

    return render_template('acudientes/citaciones.html', estudiantes=estudiantes)


@acudiente_bp.route('/perfil')
@login_required_acudiente
def perfil():
    """Perfil del acudiente"""
    return render_template('acudientes/perfil.html')


@acudiente_bp.route('/observador/pdf/<int:estudiante_id>')
@login_required_acudiente
def observador_pdf(estudiante_id):
    """Ver PDF de observación (solo lectura, inline) para acudiente autorizado."""
    service = AcudienteService()
    user_id = current_user.id

    if not service.verificar_pertenencia(user_id, estudiante_id):
        abort(403)

    # Reusar generador existente de PDF (misma plantilla/formatos) sin duplicar lógica.
    from app.routes.docente_routes import observador_pdf as docente_observador_pdf
    response = docente_observador_pdf(estudiante_id)

    # Solo visualización inline en navegador (sin descarga forzada).
    disp = response.headers.get('Content-Disposition', '')
    if 'attachment' in disp.lower():
        response.headers['Content-Disposition'] = disp.replace('attachment', 'inline')
    elif 'inline' not in disp.lower():
        response.headers['Content-Disposition'] = f'inline; filename=observador_{estudiante_id}.pdf'
    return response


@acudiente_bp.route('/citaciones/pdf/<int:citacion_id>')
@login_required_acudiente
def citacion_pdf(citacion_id):
    """Ver PDF de citación (solo lectura, inline) para acudiente autorizado."""
    from app.models.citacion_acudiente import CitacionAcudiente
    from app.routes.colegio_routes import (
        _parse_citacion_form_payload, _extraer_campos_formato_citacion, _dia_semana_es,
        _grado_estudiante, _nombre_acudiente, _resolver_acudiente_citacion,
        _descripcion_citacion_default, _nombre_quien_cita, _limpiar_texto_firma,
        _escudo_pdf_src, _parse_fecha_date_raw
    )

    service = AcudienteService()
    user_id = current_user.id

    citacion = CitacionAcudiente.query.get_or_404(citacion_id)
    estudiante = citacion.estudiante
    if not estudiante or not service.verificar_pertenencia(user_id, estudiante.id):
        abort(403)

    payload = _parse_citacion_form_payload(citacion) or {}
    # Solo lectura: tomar datos guardados / por defecto, sin permitir POST/edición.
    campos = _extraer_campos_formato_citacion(request.form)
    _ = campos  # evita lint mental; no se usa (solo lectura)
    codigo = payload.get('codigo') or 'GC-PC-F02'
    fecha_emision = payload.get('fecha_emision_raw') or (citacion.fecha_creacion.date().strftime('%Y-%m-%d') if citacion.fecha_creacion else '')
    try:
        if fecha_emision and len(fecha_emision) == 10:
            from datetime import datetime as _dt
            fecha_emision = _dt.strptime(fecha_emision, '%Y-%m-%d').strftime('%d/%m/%Y')
    except Exception:
        pass
    fecha_cita_raw = payload.get('fecha_cita_raw') or (citacion.fecha_citacion.strftime('%Y-%m-%dT%H:%M') if citacion.fecha_citacion else '')
    fecha_cita = fecha_cita_raw
    fecha_cita_dt = None
    try:
        if fecha_cita_raw and 'T' in fecha_cita_raw:
            from datetime import datetime as _dt
            fecha_cita_dt = _dt.strptime(fecha_cita_raw, '%Y-%m-%dT%H:%M')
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
            raw_dia = payload.get('dia_citacion_fecha_raw') or ''
            if len(raw_dia) == 10:
                dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y')
            elif dia_citacion_dt.hour == 0 and dia_citacion_dt.minute == 0 and not raw_dia:
                dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y')
            else:
                dia_citacion_fecha = dia_citacion_dt.strftime('%d/%m/%Y %H:%M')
    except Exception:
        dia_citacion_fecha = ''

    from flask import render_template
    from weasyprint import HTML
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
    # Inline: solo visualización (sin descarga forzada)
    response.headers['Content-Disposition'] = f'inline; filename=citacion_{citacion.id}.pdf'
    return response