# ==========================================================
# SECRETARIA ROUTES - SistPROF
# ==========================================================
from flask import Blueprint, render_template, abort, redirect, url_for, flash
from flask import request, jsonify, make_response
from flask_login import login_required, current_user
from datetime import datetime

# Modelos
from app.models.docente import Docente
from app.models.estudiante import Estudiante
from app.models.acudiente import Acudiente
from app.models.coordinador import Coordinador
from app.models.alerta import Alerta
from app.models.permiso import Permiso
from app.models.usuario import Usuario
from app.extensions import db

# Permisos
from app.utils.permisos import requiere_permiso
from app.utils.permisos_catalogo import SECRETARIA_IMPRIMIR_OBSERVADORES

secretaria_bp = Blueprint("secretaria", __name__, url_prefix="/secretaria")

ROLES_IMPRESION_PERMISOS = ('secretaria', 'coordinador', 'admin_colegio')


# ==========================================================
# CONTEXT PROCESSOR: Badge de alertas en el menú
# ==========================================================
@secretaria_bp.app_context_processor
def inject_alertas_pendientes():
    if current_user.is_authenticated and current_user.rol == 'secretaria':
        count = Alerta.query.join(Estudiante).filter(
            Estudiante.colegio_id == current_user.colegio_id,
            Alerta.tipo.in_(["IMPRESION_OBSERVADOR", "IMPRESION_CITACION"]),
            Alerta.activa == True,
            Alerta.atendida == False
        ).count()
        return dict(alertas_pendientes_count=count)
    return dict(alertas_pendientes_count=0)


@secretaria_bp.app_context_processor
def inject_permisos_por_imprimir_count():
    colegio_id = getattr(current_user, 'colegio_id', None)
    if current_user.is_authenticated and colegio_id:
        count = Permiso.query.filter_by(
            colegio_id=colegio_id,
            estado='autorizado',
            impreso=False
        ).count()
    else:
        count = 0
    return dict(permisos_por_imprimir_count=count)


# ==========================================================
# RUTAS
# ==========================================================
@secretaria_bp.route("/dashboard")
@login_required
def dashboard():
    """Panel principal de la secretaría."""
    if current_user.rol != 'secretaria':
        abort(403)

    colegio_id = current_user.colegio_id

    total_docentes = Docente.query.filter_by(
        colegio_id=colegio_id, activo=True
    ).count()

    total_estudiantes = Estudiante.query.filter_by(
        colegio_id=colegio_id, activo=True
    ).count()

    total_acudientes = Acudiente.query.filter_by(
        colegio_id=colegio_id
    ).count()

    total_coordinadores = Coordinador.query.filter_by(
        colegio_id=colegio_id
    ).count()

    return render_template(
        "secretaria/dashboard.html",
        total_docentes=total_docentes,
        total_estudiantes=total_estudiantes,
        total_acudientes=total_acudientes,
        total_coordinadores=total_coordinadores,
    )


@secretaria_bp.route("/alertas-impresion")
@login_required
@requiere_permiso(SECRETARIA_IMPRIMIR_OBSERVADORES)
def alertas_impresion():
    if current_user.rol != 'secretaria':
        abort(403)

    # Cola compartida (misma plantilla/acciones que coordinador/admin)
    alertas = Alerta.query.join(Estudiante).filter(
        Estudiante.colegio_id == current_user.colegio_id,
        Alerta.tipo.in_(["IMPRESION_OBSERVADOR", "IMPRESION_CITACION"]),
        Alerta.activa == True,
        Alerta.atendida == False
    ).order_by(Alerta.fecha_creacion.desc()).all()

    from app.routes.colegio_routes import _enriquecer_alerta_impresion
    for alerta in alertas:
        _enriquecer_alerta_impresion(alerta)

    return render_template(
        "colegio/alertas_impresion.html",
        alertas=alertas,
        layout="secretaria/secretaria_base.html"
    )


@secretaria_bp.route("/alerta/<int:alerta_id>/atender", methods=["POST"])
@login_required
@requiere_permiso(SECRETARIA_IMPRIMIR_OBSERVADORES)
def marcar_alerta_atendida(alerta_id):
    if current_user.rol != 'secretaria':
        abort(403)

    alerta = Alerta.query.get_or_404(alerta_id)

    # Validar que la alerta sea del colegio de la secretaria
    if alerta.estudiante.colegio_id != current_user.colegio_id:
        abort(403)

    alerta.atendida = True
    alerta.fecha_atencion = datetime.now()
    db.session.commit()
    flash("✅ Alerta marcada como atendida.", "success")
    return redirect(url_for('secretaria.alertas_impresion'))


# ==========================================================
# IMPRESIÓN DE PERMISOS DOCENTES
# ==========================================================
@secretaria_bp.route("/permisos-impresion")
@login_required
def permisos_impresion():
    """Lista los permisos autorizados pendientes de impresión."""
    if current_user.rol not in ROLES_IMPRESION_PERMISOS:
        abort(403)

    if not current_user.colegio_id:
        abort(403)

    permisos_pendientes = Permiso.query.filter_by(
        colegio_id=current_user.colegio_id,
        estado='autorizado',
        impreso=False
    ).order_by(Permiso.fecha_solicitud.desc()).all()

    return render_template(
        "secretaria/permisos_impresion.html",
        permisos_pendientes=permisos_pendientes
    )


@secretaria_bp.route("/marcar-e-imprimir-permiso/<int:permiso_id>", methods=["POST"])
@login_required
def marcar_e_imprimir_permiso(permiso_id):
    """Marca el permiso como impreso y redirige (o responde JSON) al PDF."""
    if current_user.rol not in ROLES_IMPRESION_PERMISOS:
        abort(403)

    permiso = Permiso.query.get_or_404(permiso_id)

    if not current_user.colegio_id or permiso.colegio_id != current_user.colegio_id:
        abort(403)

    if permiso.estado != 'autorizado':
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                "status": "error",
                "message": "El permiso no está autorizado"
            }), 400
        abort(400)

    permiso.impreso = True
    permiso.fecha_impresion = datetime.now()
    permiso.impreso_por = current_user.id
    db.session.commit()

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({"status": "ok", "message": "Permiso marcado"})

    return redirect(url_for(
        'secretaria.imprimir_permiso_pdf',
        permiso_id=permiso.id
    ))


@secretaria_bp.route("/imprimir-permiso-pdf/<int:permiso_id>")
@login_required
def imprimir_permiso_pdf(permiso_id):
    """Genera el PDF del permiso firmado por el administrador del colegio."""
    if current_user.rol not in ROLES_IMPRESION_PERMISOS:
        abort(403)

    permiso = Permiso.query.get_or_404(permiso_id)

    if not current_user.colegio_id or permiso.colegio_id != current_user.colegio_id:
        abort(403)

    docente = permiso.docente

    sol_nombre = getattr(docente, 'nombre', '') or ''
    sol_seg_nom = getattr(docente, 'segundo_nombre', '') or ''
    sol_apellido = getattr(docente, 'apellido', '') or ''
    sol_seg_ape = getattr(docente, 'segundo_apellido', '') or ''
    sol_doc = getattr(docente, 'documento', '') or 'N/A'

    firma_sol = f"{sol_nombre} {sol_seg_nom} {sol_apellido} {sol_seg_ape}".strip()

    admin_colegio = Usuario.query.filter_by(
        colegio_id=permiso.colegio_id,
        rol='admin_colegio'
    ).order_by(Usuario.id.asc()).first()

    if admin_colegio:
        firma_rect = " ".join(filter(None, [
            admin_colegio.nombre,
            admin_colegio.segundo_nombre,
            admin_colegio.apellido,
            admin_colegio.segundo_apellido
        ])).strip()
    else:
        firma_rect = ''

    firma_rect = firma_rect or 'Rector(a)'
    now = datetime.now()

    from weasyprint import HTML

    html_content = render_template(
        "docentes/planilla_permiso_pdf.html",
        permiso=permiso,
        docente=docente,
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
    response.headers['Content-Disposition'] = f'inline; filename=permiso_{permiso.id}.pdf'
    return response