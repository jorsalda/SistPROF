from datetime import datetime

from flask_login import login_required, current_user
from flask import Blueprint, render_template, abort, session, redirect, url_for, flash, request
from sqlalchemy import or_

from app.extensions import db
from app.models.acudiente import Acudiente
from app.models.alerta import Alerta
from app.models.colegio import Colegio
from app.models.estudiante import Estudiante
from app.models.grupo import Grupo
from app.models.novedad import Novedad, TipoGravedad, TipoNovedad
from app.models.permiso import Permiso
from app.models.sede import Sede
from app.models.diagnostico_estudiante import DiagnosticoEstudiante
from app.models.docente import Docente

coordinador_bp = Blueprint(
    "coordinador",
    __name__,
    url_prefix="/coordinador"
)


# 1. DASHBOARD (Solo bienvenida)
@coordinador_bp.route("/")
@login_required
def dashboard():
    if not current_user.es_coordinador:
        abort(403)

    # Por ahora enviamos datos estáticos. Luego conectaremos esto a la BD filtrando por session['sede_actual_id']
    return render_template(
        "coordinador/coordinador_dashboard.html",
        total_docentes=15,
        total_estudiantes=120,
        total_permisos=5,
        total_novedades=2,
        # Las 3 nuevas opciones que pediste:
        total_acudientes=0,
        total_citaciones=0,
        total_observador=0
    )


# 2. SEDES (Aquí van las tarjetas para elegir)
@coordinador_bp.route("/sedes")
@login_required
def sedes():
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id).all()
    return render_template("coordinador/sedes.html", sedes=sedes)


# 3. SELECCIONAR SEDE (Guarda en memoria y lleva a Estudiantes)
@coordinador_bp.route("/seleccionar-sede/<int:sede_id>")
@login_required
def seleccionar_sede(sede_id):
    sede = Sede.query.filter_by(id=sede_id, colegio_id=current_user.colegio_id).first()
    if sede:
        session['sede_actual_id'] = sede_id
        flash(f"Has seleccionado la sede: {sede.nombre}", "success")
    # Lo enviamos directo a Estudiantes como usted pidió
    return redirect(url_for('coordinador.estudiantes'))


# 4. DOCENTES (Usa la sede guardada)
@coordinador_bp.route("/docentes")
@login_required
def lista_docentes():
    if not current_user.es_coordinador:
        abort(403)
    sede_id_arg = request.args.get('sede_id')
    if sede_id_arg is None:
        sede_actual = session.get('sede_actual_id')
        sede_id = str(sede_actual) if sede_actual else ''
    else:
        sede_id = sede_id_arg

    consulta = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    if sede_id:
        consulta = consulta.filter_by(sede_id=sede_id)
    docentes = consulta.order_by(Docente.nombre).all()
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()
    return render_template("coordinador/docentes.html", docentes=docentes, sedes=sedes, sede_id=sede_id)


# 5. PERMISOS
@coordinador_bp.route("/permisos")
@login_required
def permisos():
    permisos = Permiso.query.filter_by(colegio_id=current_user.colegio_id).order_by(Permiso.fecha_inicio.desc()).all()
    return render_template(
        "colegio/permisos.html",
        permisos=permisos,
        hoy=datetime.utcnow().date(),
        layout="coordinador/coordinador_base.html",
    )


# 6. ESTUDIANTES (Misma lógica que el listado real, filtrado por colegio)
@coordinador_bp.route("/estudiantes")
@login_required
def estudiantes():
    search = request.args.get('search', '').strip()
    sede_id = request.args.get('sede_id', type=int) or session.get('sede_actual_id')
    grado = request.args.get('grado', '').strip()
    grupo_id = request.args.get('grupo_id', type=int)

    consulta = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    if search:
        consulta = consulta.filter(
            or_(Estudiante.nombre.ilike(f"%{search}%"), Estudiante.apellido.ilike(f"%{search}%")))
    if sede_id:
        consulta = consulta.filter_by(sede_id=sede_id)
    if grado:
        consulta = consulta.filter_by(grado=grado)
    if grupo_id:
        consulta = consulta.filter_by(grupo_id=grupo_id)

    estudiantes_lista = consulta.order_by(Estudiante.nombre).all()

    ids_estudiantes = [e.id for e in estudiantes_lista]
    ids_con_diagnostico = set()
    if ids_estudiantes:
        diagnosticos = DiagnosticoEstudiante.query.filter(
            DiagnosticoEstudiante.estudiante_id.in_(ids_estudiantes)
        ).all()
        ids_con_diagnostico = {d.estudiante_id for d in diagnosticos}

    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()
    grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(
        Grupo.grado, Grupo.nombre).all()
    grados_unicos = db.session.query(Estudiante.grado).filter_by(
        colegio_id=current_user.colegio_id, activo=True
    ).distinct().order_by(Estudiante.grado).all()
    grados_lista = [g[0] for g in grados_unicos if g[0]]

    return render_template(
        "estudiantes/listado.html",
        estudiantes=estudiantes_lista,
        sedes=sedes,
        grupos=grupos,
        grados_lista=grados_lista,
        current_sede_id=sede_id,
        current_grado=grado,
        current_grupo_id=grupo_id,
        layout="coordinador/coordinador_base.html",
        ids_con_diagnostico=ids_con_diagnostico,
    )

# ==========================================================
# RUTAS FALTANTES PARA EL MENÚ DEL COORDINADOR
# ==========================================================

@coordinador_bp.route("/acudientes")
@login_required
def acudientes():
    acudientes = Acudiente.query.filter_by(
        colegio_id=current_user.colegio_id
    ).order_by(Acudiente.nombre).all()
    return render_template(
        "acudientes/acudientes.html",
        acudientes=acudientes,
        layout="coordinador/coordinador_base.html",
        puede_crear_acudiente=True,
        puede_editar_acudiente=True,
        puede_eliminar_acudiente=True,
    )

@coordinador_bp.route("/observador", methods=["GET", "POST"])
@login_required
def observador():
    if not current_user.es_coordinador:
        abort(403)

    colegio = Colegio.query.get(current_user.colegio_id)
    sede_id = session.get('sede_actual_id')

    consulta_grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    if sede_id:
        consulta_grupos = consulta_grupos.filter_by(sede_id=sede_id)
    grupos = consulta_grupos.order_by(Grupo.grado, Grupo.nombre).all()
    mapa_grupos = {g.id: f"{g.grado} {g.nombre}".strip() for g in grupos}

    consulta_estudiantes = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    if sede_id:
        consulta_estudiantes = consulta_estudiantes.filter_by(sede_id=sede_id)
    estudiantes = consulta_estudiantes.order_by(Estudiante.apellido, Estudiante.nombre).all()

    for e in estudiantes:
        id_grupo = None
        if hasattr(e, 'grupo_id') and e.grupo_id is not None:
            id_grupo = e.grupo_id
        elif hasattr(e, 'grupo') and isinstance(e.grupo, int):
            id_grupo = e.grupo
        elif hasattr(e, 'grupo') and hasattr(e.grupo, 'id'):
            id_grupo = e.grupo.id
        e.nombre_grupo_display = mapa_grupos.get(id_grupo, "Sin Grado")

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
                return redirect(url_for("coordinador.observador"))

            filtros_estudiante = {
                "id": estudiante_id,
                "colegio_id": current_user.colegio_id,
                "activo": True,
            }
            if sede_id:
                filtros_estudiante["sede_id"] = sede_id
            estudiante_ref = Estudiante.query.filter_by(**filtros_estudiante).first_or_404()

            informe_completo = f"CEL: {cel}\nARTÍCULO MANUAL: {articulo_manual}\n\nSITUACIÓN:\n{informe}\n\nVERSIÓN DEL ESTUDIANTE:\n{version_estudiante}\n\nACCIONES PEDAGÓGICAS:\n{acciones}"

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
                return redirect(url_for("coordinador.observador"))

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
            return redirect(url_for("coordinador.observador"))
        except Exception as e:
            db.session.rollback()
            flash(f"Error al registrar novedad: {str(e)}", "danger")
            return redirect(url_for("coordinador.observador"))

    consulta_novedades = Novedad.query.join(Estudiante).filter(
        Estudiante.colegio_id == current_user.colegio_id
    )
    if sede_id:
        consulta_novedades = consulta_novedades.filter(Estudiante.sede_id == sede_id)
    novedades_raw = consulta_novedades.order_by(Novedad.fecha.desc()).all()

    novedades_agrupadas = {}
    for nov in novedades_raw:
        est_id = nov.estudiante.id
        if est_id not in novedades_agrupadas:
            novedades_agrupadas[est_id] = {
                'estudiante': nov.estudiante,
                'novedades': []
            }
        novedades_agrupadas[est_id]['novedades'].append(nov)

    consulta_alertas = Alerta.query.join(Estudiante).filter(
        Estudiante.colegio_id == current_user.colegio_id,
        Alerta.activa == True,
        Alerta.atendida == False
    )
    if sede_id:
        consulta_alertas = consulta_alertas.filter(Estudiante.sede_id == sede_id)
    alertas_activas = consulta_alertas.all()

    return render_template(
        "docentes/observador.html",
        colegio=colegio,
        docente=None,
        grupos=grupos,
        estudiantes=estudiantes,
        novedades_agrupadas=list(novedades_agrupadas.values()),
        alertas_activas=alertas_activas,
        tipos_novedad=[t.value for t in TipoNovedad],
        tipos_gravedad=[g.value for g in TipoGravedad],
        layout="coordinador/coordinador_base.html",
        observador_endpoint="coordinador.observador",
        observador_pdf_endpoint="docente.observador_pdf",
        resolver_alerta_endpoint="docente.resolver_alerta",
        puede_resolver_alertas=False,
        datetime=datetime,
    )

@coordinador_bp.route("/citaciones")
@login_required
def citaciones():
    if not current_user.es_coordinador:
        abort(403)
    return redirect(url_for('colegio.citaciones'))

@coordinador_bp.route("/convivencia")
@login_required
def convivencia():
    if not current_user.es_coordinador:
        abort(403)
    return redirect(url_for('colegio.convivencia'))

@coordinador_bp.route("/seguimiento")
@login_required
def seguimiento():
    flash("El módulo de Seguimiento Académico está en construcción.", "info")
    return redirect(url_for('coordinador.dashboard'))

@coordinador_bp.route("/piar")
@login_required
def piar():
    flash("El módulo de PIAR está en construcción.", "info")
    return redirect(url_for('coordinador.dashboard'))

