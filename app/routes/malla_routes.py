from datetime import datetime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models.docente import Docente
from app.models.plan_estudios import PlanEstudios
from app.models.grupo import Grupo
from app.models.grupo_materia import GrupoMateria
from app.models.materia import Materia
from app.models.periodo_academico import PeriodoAcademico
from app.models.permiso_usuario import PermisoUsuario
from app.services.malla_curricular_service import (
    JEFE_AREA_PREFIX,
    MIEMBRO_AREA_PREFIX,
    
    
    _is_admin_like,
    asignaciones_visibles,
    asegurar_periodo_siguiente,
    cargar_malla,
    es_jefe_area,
    get_docente_actual,
    guardar_malla,
    jefe_area_ids,
    periodo_bloqueado_por_estado,
    puede_editar_malla,
    puede_ver_malla,
    periodos_colegio,
)

malla_bp = Blueprint("malla", __name__, url_prefix="/malla-curricular")


def _colegio_id():
    return getattr(current_user, "colegio_id", None)


def _base_template():
    if getattr(current_user, "rol", None) == "docente":
        return "docentes/docente_base.html"
    if getattr(current_user, "es_coordinador", False):
        return "coordinador/coordinador_base.html"
    return "colegio/colegio_base.html"


def _require_access():
    if not current_user.is_authenticated:
        abort(403)
    if _is_admin_like(current_user):
        return
    if get_docente_actual(current_user):
        return
    # allow secretaría? no explicit; deny
    abort(403)


def _resolver_periodo(colegio_id, anio, periodo_id=None):
    periodos = periodos_colegio(colegio_id, anio)
    if not periodos:
        return None, []
    seleccionado = None
    if periodo_id:
        seleccionado = next((p for p in periodos if p.id == periodo_id), None)
    if not seleccionado:
        # prefer active by date/name/order fallback: first active else first
        seleccionado = next((p for p in periodos if p.activo), periodos[0])
    return seleccionado, periodos


def _anio_default(colegio_id):
    # prefer current year if periods exist else latest
    actual = datetime.now().year
    periodos = periodos_colegio(colegio_id)
    anios = sorted({p.anio for p in periodos}, reverse=True)
    if actual in anios:
        return actual
    return anios[0] if anios else actual


def _normalizar_planeacion_count(valor, default=4):
    try:
        n = int(valor)
    except Exception:
        n = default
    # 0 permite ocultar/omitir planeación semanal para instituciones que no la diligencian
    return max(0, min(16, n))


def _normalizar_competencias_count(valor, default=1):
    try:
        n = int(valor)
    except Exception:
        n = default
    return max(1, min(10, n))


@malla_bp.route("/", methods=["GET"])
@login_required
def index():
    _require_access()
    colegio_id = _colegio_id()
    if not colegio_id and not getattr(current_user, "es_superadmin", False):
        abort(403)

    anio = request.args.get("anio", type=int) or _anio_default(colegio_id)
    asignaciones = asignaciones_visibles(current_user, colegio_id, anio=anio)
    # if no year match, fall back to all
    if not asignaciones:
        asignaciones = asignaciones_visibles(current_user, colegio_id, anio=None)

    grupos = {}
    for gm in asignaciones:
        g = gm.grupo
        grupos.setdefault(g.id, g)
    grupos_list = sorted(grupos.values(), key=lambda g: ((g.grado or ""), (g.nombre or "")))

    grupo_id = request.args.get("grupo_id", type=int)
    grupo_sel = next((g for g in grupos_list if g.id == grupo_id), None) or (grupos_list[0] if grupos_list else None)

    asignaciones_grupo = [gm for gm in asignaciones if grupo_sel and gm.grupo_id == grupo_sel.id]
    # sort by materia name
    asignaciones_grupo.sort(key=lambda x: ((x.materia.nombre if x.materia else ""), x.id))

    gm_id = request.args.get("gm_id", type=int)
    gm_sel = next((gm for gm in asignaciones_grupo if gm.id == gm_id), None) or (asignaciones_grupo[0] if asignaciones_grupo else None)

    periodo_id = request.args.get("periodo_id", type=int)
    periodo_sel, periodos = _resolver_periodo(colegio_id, anio, periodo_id)
    # if selected year has no periods, try any year
    if not periodos:
        any_periodos = periodos_colegio(colegio_id)
        if any_periodos:
            anios = sorted({p.anio for p in any_periodos}, reverse=True)
            anio = anios[0]
            periodo_sel, periodos = _resolver_periodo(colegio_id, anio, periodo_id)
    # UI: mostrar hasta 5 periodos configurados
    periodos = sorted(periodos, key=lambda x: ((x.orden or 0), x.id))[:5]
    if periodo_sel and all(p.id != periodo_sel.id for p in periodos) and periodos:
        periodo_sel = periodos[0]

    planeacion_count_param = request.args.get("planeacion_count")
    aplicar_semanas = request.args.get("aplicar_semanas") == "1"
    planeacion_count = _normalizar_planeacion_count(planeacion_count_param, default=4)

    competencias_count_param = request.args.get("competencias_count")
    aplicar_competencias = request.args.get("aplicar_competencias") == "1"
    competencias_count = _normalizar_competencias_count(competencias_count_param, default=1)

    malla = None
    filas = []
    control_cambios_doc = [{"fecha": "", "cambios": "", "responsables": "", "revisaron": "", "aprobaron": ""}]
    puede_editar = False
    periodo_bloqueado = False
    periodo_bloqueado_motivo = ""
    periodos_bloqueados_ids = []
    periodos_estado = {}
    siguiente_periodo = None
    estado_malla = {"cerrado": False, "fecha_cierre": "", "cerrado_por": None}
    if gm_sel and periodo_sel:
        if not puede_ver_malla(current_user, grupo_materia=gm_sel):
            abort(403)
        for p in periodos:
            bloqueado, motivo = periodo_bloqueado_por_estado(gm_sel, p, anio, periodos)
            periodos_estado[p.id] = {"bloqueado": bloqueado, "motivo": motivo}
            if bloqueado:
                periodos_bloqueados_ids.append(p.id)
        periodo_bloqueado = periodos_estado.get(periodo_sel.id, {}).get("bloqueado", False)
        periodo_bloqueado_motivo = periodos_estado.get(periodo_sel.id, {}).get("motivo", "")

        # Cada periodo tiene su propia cantidad de semanas/competencias (independiente).
        # - Periodo congelado: SIEMPRE usa su conteo guardado (inmutable).
        # - Periodo editable: usa conteo guardado salvo que el usuario aplique uno nuevo explícitamente.
        malla_tmp, filas_tmp, _ctrl_tmp, estado_malla_tmp = cargar_malla(gm_sel, periodo_sel, anio, planeacion_count=4, competencias_count=1)
        stored_count = _normalizar_planeacion_count(filas_tmp[0].get("planeacion_count", 4), default=4) if filas_tmp else 4
        stored_comp_count = _normalizar_competencias_count(filas_tmp[0].get("competencias_count", 1), default=1) if filas_tmp else 1
        if periodo_bloqueado or not aplicar_semanas:
            planeacion_count = stored_count
        if periodo_bloqueado or not aplicar_competencias:
            competencias_count = stored_comp_count

        malla, filas, control_cambios_doc, estado_malla = cargar_malla(gm_sel, periodo_sel, anio, planeacion_count=planeacion_count, competencias_count=competencias_count)
        # siguiente periodo (por orden) para flujo "guardar y abrir siguiente"
        ordenados = sorted(periodos, key=lambda x: ((x.orden or 0), x.id))
        for idxp, p in enumerate(ordenados):
            if p.id == periodo_sel.id and idxp + 1 < len(ordenados):
                siguiente_periodo = ordenados[idxp + 1]
                break
        # Normalizar visualmente filas existentes al conteo efectivo del PERIODO seleccionado (siempre)
        for row in filas:
            pvals = list(row.get("planeacion_semanas") or [])
            pr = list(row.get("planeacion_rangos") or [])
            rvals = list(row.get("registro_semanas") or [])
            rr = list(row.get("registro_rangos") or [])
            cvals = list(row.get("competencia_items") or [])
            ivals = list(row.get("indicador_items") or [])
            while len(pvals) < planeacion_count: pvals.append("")
            while len(rvals) < planeacion_count: rvals.append("")
            while len(pr) < planeacion_count: pr.append({"desde": "", "hasta": ""})
            while len(rr) < planeacion_count: rr.append({"desde": "", "hasta": ""})
            while len(cvals) < competencias_count: cvals.append("")
            while len(ivals) < competencias_count: ivals.append("")
            row["planeacion_semanas"] = pvals[:planeacion_count]
            row["registro_semanas"] = rvals[:planeacion_count]
            row["planeacion_rangos"] = pr[:planeacion_count]
            row["registro_rangos"] = rr[:planeacion_count]
            row["planeacion_count"] = planeacion_count
            row["competencia_items"] = cvals[:competencias_count]
            row["indicador_items"] = ivals[:competencias_count]
            row["competencias_count"] = competencias_count
        puede_editar = puede_editar_malla(current_user, gm_sel) and not periodo_bloqueado

    # gestión de área curricular (admin/coordinador) - fuente real: materias del colegio
    areas = []
    jefes_por_area = {}
    docentes_area = {}
    todos_docentes = []
    area_sel_admin = None
    es_admin = _is_admin_like(current_user)
    if es_admin:
        # Materias activas del colegio por plan_estudios activo (sin depender de areas_gestion)
        areas = (
            Materia.query
            .join(PlanEstudios, PlanEstudios.materia_id == Materia.id)
            .filter(
                PlanEstudios.colegio_id == colegio_id,
                PlanEstudios.activo.is_(True),
                Materia.estado.is_(True),
            )
            .distinct()
            .order_by(Materia.nombre.asc())
            .all()
        )
        # Respaldo: materias usadas en asignaciones activas del colegio
        if not areas:
            areas = (
                Materia.query
                .join(GrupoMateria, GrupoMateria.materia_id == Materia.id)
                .join(Grupo, Grupo.id == GrupoMateria.grupo_id)
                .filter(
                    Grupo.colegio_id == colegio_id,
                    GrupoMateria.activo.is_(True),
                    Grupo.activo.is_(True),
                )
                .distinct()
                .order_by(Materia.nombre.asc())
                .all()
            )
        todos_docentes = Docente.query.filter_by(colegio_id=colegio_id, activo=True).order_by(Docente.nombre).all()
        for area in areas:
            clave_jefe = f"{JEFE_AREA_PREFIX}{area.id}"
            permisos_jefe = PermisoUsuario.query.filter_by(clave=clave_jefe, valor=True).all()
            user_ids_jefe = [p.usuario_id for p in permisos_jefe]
            jefes = Docente.query.filter(
                Docente.usuario_id.in_(user_ids_jefe),
                Docente.colegio_id == colegio_id,
                Docente.activo.is_(True),
            ).order_by(Docente.nombre).all() if user_ids_jefe else []
            jefes_por_area[area.id] = jefes

            clave_miembro = f"{MIEMBRO_AREA_PREFIX}{area.id}"
            permisos_miembro = PermisoUsuario.query.filter_by(clave=clave_miembro, valor=True).all()
            user_ids_miembro = [p.usuario_id for p in permisos_miembro]
            docentes_area[area.id] = Docente.query.filter(
                Docente.usuario_id.in_(user_ids_miembro),
                Docente.colegio_id == colegio_id,
                Docente.activo.is_(True),
            ).order_by(Docente.nombre).all() if user_ids_miembro else []

        area_admin_id = request.args.get("area_admin_id", type=int)
        area_sel_admin = next((a for a in areas if a.id == area_admin_id), None) or (areas[0] if areas else None)

    # vista compacta para jefe de área (no admin): sus áreas curriculares y docentes/asignaciones
    area_jefe_info = []
    es_jefe_no_admin = (es_jefe_area(current_user) and not es_admin)
    if es_jefe_no_admin:
        jefe_materia_ids = jefe_area_ids(current_user)
        if jefe_materia_ids:
            materias_jefe = Materia.query.filter(Materia.id.in_(jefe_materia_ids)).order_by(Materia.nombre.asc()).all()
            for mat in materias_jefe:
                clave_jefe = f"{JEFE_AREA_PREFIX}{mat.id}"
                clave_miembro = f"{MIEMBRO_AREA_PREFIX}{mat.id}"
                perms = PermisoUsuario.query.filter(
                    PermisoUsuario.clave.in_([clave_jefe, clave_miembro]),
                    PermisoUsuario.valor.is_(True),
                ).all()
                user_ids = list({p.usuario_id for p in perms})
                docentes_area_jefe = Docente.query.filter(
                    Docente.usuario_id.in_(user_ids),
                    Docente.colegio_id == colegio_id,
                    Docente.activo.is_(True),
                ).order_by(Docente.nombre).all() if user_ids else []
                jefes_ids = {p.usuario_id for p in perms if p.clave == clave_jefe}
                asigns = [gm for gm in asignaciones if getattr(gm, "materia_id", None) == mat.id]
                # dedupe por docente+materia+grado (sin repetir grupos paralelos 11°1/11°2)
                accesos_area = []
                vistos = set()
                for gm in asigns:
                    grado_norm = (getattr(gm.grupo, "grado", "") or "").strip().lower()
                    key = (
                        getattr(gm, "docente_id", None),
                        getattr(gm, "materia_id", None),
                        grado_norm,
                    )
                    if key in vistos:
                        continue
                    vistos.add(key)
                    accesos_area.append({
                        "gm_id": gm.id,  # representativo para abrir la malla del grado
                        "grupo_id": gm.grupo_id,  # representativo
                        "grupo_nombre": getattr(gm.grupo, "nombre", ""),
                        "grado": getattr(gm.grupo, "grado", ""),
                        "docente_id": getattr(gm, "docente_id", None),
                        "docente_nombre": getattr(getattr(gm, "docente", None), "nombre", ""),
                        "materia_id": mat.id,
                        "materia_nombre": mat.nombre,
                    })
                docentes_items = []
                for d in docentes_area_jefe:
                    d_accesos = []
                    vistos_doc = set()
                    for a in accesos_area:
                        if a.get("docente_id") != d.id:
                            continue
                        k = (a.get("docente_id"), a.get("materia_id"), (a.get("grado") or "").strip().lower())
                        if k in vistos_doc:
                            continue
                        vistos_doc.add(k)
                        d_accesos.append(a)
                    docentes_items.append({
                        "id": d.id,
                        "nombre": d.nombre,
                        "es_jefe": (d.usuario_id in jefes_ids),
                        "accesos": d_accesos[:20],
                    })
                area_jefe_info.append({
                    "materia_id": mat.id,
                    "nombre": mat.nombre,
                    "docentes": docentes_items,
                    "asignaciones_count": len(accesos_area),
                    "accesos": accesos_area[:20],
                })

    return render_template(
        "malla/malla_index.html",
        base_template=_base_template(),
        asignaciones=asignaciones,
        grupos=grupos_list,
        grupo_sel=grupo_sel,
        asignaciones_grupo=asignaciones_grupo,
        gm_sel=gm_sel,
        periodos=periodos,
        periodo_sel=periodo_sel,
        periodos_bloqueados_ids=periodos_bloqueados_ids,
        periodos_estado=periodos_estado,
        periodo_bloqueado=periodo_bloqueado,
        periodo_bloqueado_motivo=periodo_bloqueado_motivo,
        siguiente_periodo=siguiente_periodo,
        estado_malla=estado_malla,
        anio=anio,
        malla=malla,
        filas=filas,
        control_cambios_doc=control_cambios_doc,
        planeacion_count=planeacion_count,
        competencias_count=competencias_count,
        puede_editar=puede_editar,
        es_admin=es_admin,
        es_jefe_area=es_jefe_area(current_user) and not es_admin,
    area_jefe_info=(area_jefe_info if (es_jefe_area(current_user) and not es_admin) else []),
        areas=areas,
        jefes_por_area=jefes_por_area,
        docentes_area=docentes_area,
        todos_docentes=todos_docentes,
        area_sel_admin=area_sel_admin,
    )


@malla_bp.route("/guardar", methods=["POST"])
@login_required
def guardar():
    _require_access()
    colegio_id = _colegio_id()
    gm_id = request.form.get("gm_id", type=int)
    periodo_id = request.form.get("periodo_id", type=int)
    anio = request.form.get("anio", type=int) or datetime.now().year
    planeacion_count = _normalizar_planeacion_count(request.form.get("planeacion_count"), default=4)
    competencias_count = _normalizar_competencias_count(request.form.get("competencias_count"), default=1)
    gm = GrupoMateria.query.get_or_404(gm_id)
    if gm.grupo.colegio_id != colegio_id and not getattr(current_user, "es_superadmin", False):
        abort(403)
    if not puede_editar_malla(current_user, gm):
        abort(403)
    periodo = PeriodoAcademico.query.filter_by(id=periodo_id, colegio_id=gm.grupo.colegio_id).first_or_404()

    # Congelamiento real: periodo cerrado explícitamente o periodo anterior con posterior con contenido.
    periodos = periodos_colegio(gm.grupo.colegio_id, anio)
    bloqueado, motivo = periodo_bloqueado_por_estado(gm, periodo, anio, periodos)
    accion = (request.form.get("accion") or "guardar").strip()

    # Acción especial: agregar/abrir siguiente periodo (máx. 5) desde el botón +Periodo
    if accion == "agregar_periodo":
        if bloqueado:
            msg = "Este periodo está congelado y no se puede modificar." if motivo != "cerrado" else "Este periodo está cerrado/congelado y no se puede modificar."
            flash(msg, "warning")
            return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count))
        try:
            siguiente, creado = asegurar_periodo_siguiente(gm.grupo.colegio_id, anio, periodo_actual=periodo, max_periodos=5)
            if not siguiente:
                flash("Ya se alcanzó el máximo de 5 periodos para este año.", "warning")
                return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count))
            db.session.commit()
            flash(f"{'Se creó' if creado else 'Se abrió'} {siguiente.nombre} para diligenciarlo.", "success")
            # Misma página /malla-curricular: solo cambia el periodo seleccionado
            return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=siguiente.id, anio=anio, planeacion_count=planeacion_count))
        except Exception as e:
            db.session.rollback()
            flash(f"No se pudo abrir el siguiente periodo: {e}", "danger")
            return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count))

    if bloqueado:
        msg = "Este periodo está cerrado/congelado y no se puede editar." if motivo == "cerrado" else "Este periodo está congelado porque ya existe información en un periodo posterior. No se puede editar."
        flash(msg, "warning")
        return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count))

    # collect rows by index
    indices = request.form.getlist("row_index")
    filas_data = []
    for idx in indices:
        planeacion_semanas = []
        planeacion_rangos = []
        registro_semanas = []
        registro_rangos = []
        competencia_items = []
        indicador_items = []
        for s in range(1, planeacion_count + 1):
            planeacion_semanas.append(request.form.get(f"rows[{idx}][planeacion_semana_{s}]", ""))
            planeacion_rangos.append({
                "desde": request.form.get(f"rows[{idx}][planeacion_desde_{s}]", ""),
                "hasta": request.form.get(f"rows[{idx}][planeacion_hasta_{s}]", ""),
            })
            registro_semanas.append(request.form.get(f"rows[{idx}][registro_semana_{s}]", ""))
            registro_rangos.append({
                "desde": request.form.get(f"rows[{idx}][registro_desde_{s}]", ""),
                "hasta": request.form.get(f"rows[{idx}][registro_hasta_{s}]", ""),
            })
        for c in range(1, competencias_count + 1):
            competencia_items.append(request.form.get(f"rows[{idx}][competencia_item_{c}]", ""))
            indicador_items.append(request.form.get(f"rows[{idx}][indicador_item_{c}]", ""))
        filas_data.append({
            "id": request.form.get(f"rows[{idx}][id]"),
            "competencia_items": competencia_items,
            "indicador_items": indicador_items,
            "planeacion_semanas": planeacion_semanas,
            "planeacion_rangos": planeacion_rangos,
            "registro_semanas": registro_semanas,
            "registro_rangos": registro_rangos,
            "rubrica_superior": request.form.get(f"rows[{idx}][rubrica_superior]", ""),
            "rubrica_alto": request.form.get(f"rows[{idx}][rubrica_alto]", ""),
            "rubrica_basico": request.form.get(f"rows[{idx}][rubrica_basico]", ""),
            "rubrica_bajo": request.form.get(f"rows[{idx}][rubrica_bajo]", ""),
            "resultados_texto": request.form.get(f"rows[{idx}][resultados_texto]", ""),
            "plan_apoyo_texto": request.form.get(f"rows[{idx}][plan_apoyo_texto]", ""),
            "notas_control": request.form.get(f"rows[{idx}][notas_control]", ""),
        })

    control_cambios_doc = []
    for i in request.form.getlist("control_index"):
        control_cambios_doc.append({
            "fecha": request.form.get(f"control[{i}][fecha]", ""),
            "cambios": request.form.get(f"control[{i}][cambios]", ""),
            "responsables": request.form.get(f"control[{i}][responsables]", ""),
            "revisaron": request.form.get(f"control[{i}][revisaron]", ""),
            "aprobaron": request.form.get(f"control[{i}][aprobaron]", ""),
        })

    cerrar_periodo = accion in ("guardar_cerrar", "guardar_abrir_siguiente")

    try:
        guardar_malla(gm, periodo, anio, filas_data, current_user.id, planeacion_count=planeacion_count, control_cambios_doc=control_cambios_doc, cerrar_periodo=cerrar_periodo, competencias_count=competencias_count)
        db.session.commit()
        if cerrar_periodo:
            flash("Periodo guardado y congelado correctamente.", "success")
        else:
            flash("Malla curricular guardada correctamente.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Error al guardar la malla: {e}", "danger")
        return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count, competencias_count=competencias_count, aplicar_semanas=1, aplicar_competencias=1))

    # Al congelar/abrir siguiente: permanecer en la MISMA página /malla-curricular y seleccionar el siguiente periodo.
    if cerrar_periodo or accion == "guardar_abrir_siguiente":
        ordenados = sorted(periodos_colegio(gm.grupo.colegio_id, anio), key=lambda x: ((x.orden or 0), x.id))
        siguiente = None
        for idxp, p in enumerate(ordenados):
            if p.id == periodo.id and idxp + 1 < len(ordenados):
                siguiente = ordenados[idxp + 1]
                break
        if not siguiente:
            try:
                siguiente, _creado = asegurar_periodo_siguiente(gm.grupo.colegio_id, anio, periodo_actual=periodo, max_periodos=5)
                if siguiente:
                    db.session.commit()
            except Exception:
                db.session.rollback()
                siguiente = None
        if siguiente:
            flash(f"{periodo.nombre} quedó congelado. Ahora puedes diligenciar {siguiente.nombre} en esta misma página.", "info")
            # No forzar conteos del periodo anterior: el nuevo periodo carga sus propios conteos.
            return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=siguiente.id, anio=anio))
        flash("No hay un siguiente periodo configurado para este año (máximo 5).", "warning")

    # Misma página /malla-curricular (sin abrir otra vista)
    return redirect(url_for("malla.index", gm_id=gm.id, grupo_id=gm.grupo_id, periodo_id=periodo.id, anio=anio, planeacion_count=planeacion_count, competencias_count=competencias_count, aplicar_semanas=1, aplicar_competencias=1))


def _redirect_malla_admin(area_id=None):
    args = {}
    if area_id:
        args["area_admin_id"] = area_id
    # conservar contexto actual si viene en form
    for k in ("anio", "grupo_id", "gm_id", "periodo_id", "planeacion_count", "competencias_count"):
        v = request.form.get(k)
        if v:
            args[k] = v
    return redirect(url_for("malla.index", **args))


def _is_ajax_malla():
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.accept_mimetypes.best == "application/json"


def _json_malla_area(area, jefes, docentes, message, ok=True, status=200):
    payload = {
        "ok": ok,
        "message": message,
        "area_id": area.id if area else None,
        "jefes": [{"id": d.id, "nombre": d.nombre, "email": d.email or ""} for d in (jefes or [])],
        "docentes": [{"id": d.id, "nombre": d.nombre, "email": d.email or ""} for d in (docentes or [])],
    }
    return jsonify(payload), status


def _estado_malla_area(colegio_id, area_id):
    clave_jefe = f"{JEFE_AREA_PREFIX}{area_id}"
    permisos_jefe = PermisoUsuario.query.filter_by(clave=clave_jefe, valor=True).all()
    user_ids_jefe = [p.usuario_id for p in permisos_jefe]
    jefes = Docente.query.filter(
        Docente.usuario_id.in_(user_ids_jefe),
        Docente.colegio_id == colegio_id,
        Docente.activo.is_(True),
    ).order_by(Docente.nombre).all() if user_ids_jefe else []

    clave_miembro = f"{MIEMBRO_AREA_PREFIX}{area_id}"
    permisos_miembro = PermisoUsuario.query.filter_by(clave=clave_miembro, valor=True).all()
    user_ids_miembro = [p.usuario_id for p in permisos_miembro]
    docentes = Docente.query.filter(
        Docente.usuario_id.in_(user_ids_miembro),
        Docente.colegio_id == colegio_id,
        Docente.activo.is_(True),
    ).order_by(Docente.nombre).all() if user_ids_miembro else []
    return jefes, docentes


def _materia_area_colegio(colegio_id, area_id, ajax=False):
    """Materia (área curricular) válida para el colegio, por plan_estudios activo o asignaciones activas."""
    if not area_id:
        if ajax:
            return None
        abort(404)
    materia = (
        Materia.query
        .join(PlanEstudios, PlanEstudios.materia_id == Materia.id)
        .filter(
            Materia.id == area_id,
            PlanEstudios.colegio_id == colegio_id,
            PlanEstudios.activo.is_(True),
            Materia.estado.is_(True),
        )
        .first()
    )
    if materia:
        return materia
    materia = (
        Materia.query
        .join(GrupoMateria, GrupoMateria.materia_id == Materia.id)
        .join(Grupo, Grupo.id == GrupoMateria.grupo_id)
        .filter(
            Materia.id == area_id,
            Grupo.colegio_id == colegio_id,
            GrupoMateria.activo.is_(True),
            Grupo.activo.is_(True),
        )
        .first()
    )
    if not materia:
        if ajax:
            return None
        abort(404)
    return materia


@malla_bp.route("/jefe-area/asignar", methods=["POST"])
@login_required
def asignar_jefe_area():
    if not _is_admin_like(current_user):
        abort(403)
    colegio_id = _colegio_id()
    area_id = request.form.get("area_id", type=int)
    docente_id = request.form.get("docente_id", type=int)
    area = _materia_area_colegio(colegio_id, area_id, ajax=_is_ajax_malla())
    if not area:
        return jsonify({"ok": False, "message": "Área curricular no válida para este colegio.", "area_id": area_id, "jefes": [], "docentes": []}), 404
    docente = Docente.query.filter_by(id=docente_id, colegio_id=colegio_id, activo=True).first()
    if not docente:
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, "Docente no válido para este colegio.", ok=False, status=400)
        abort(404)
    if not docente.usuario_id:
        msg = "El docente no tiene usuario asociado."
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=False, status=400)
        flash(msg, "warning")
        return _redirect_malla_admin(area.id)

    clave = f"{JEFE_AREA_PREFIX}{area.id}"
    perm = PermisoUsuario.query.filter_by(usuario_id=docente.usuario_id, clave=clave).first()
    if not perm:
        perm = PermisoUsuario(usuario_id=docente.usuario_id, clave=clave, valor=True)
        db.session.add(perm)
    else:
        perm.valor = True
    try:
        db.session.commit()
        msg = f"{docente.nombre} asignado como jefe de área para {area.nombre}."
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=True)
        flash(msg, "success")
    except Exception as e:
        db.session.rollback()
        msg = f"Error al asignar jefe de área: {e}"
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=False, status=400)
        flash(msg, "danger")
    return _redirect_malla_admin(area.id)


@malla_bp.route("/jefe-area/quitar", methods=["POST"])
@login_required
def quitar_jefe_area():
    if not _is_admin_like(current_user):
        abort(403)
    colegio_id = _colegio_id()
    area_id = request.form.get("area_id", type=int)
    docente_id = request.form.get("docente_id", type=int)
    area = _materia_area_colegio(colegio_id, area_id, ajax=_is_ajax_malla())
    if not area:
        return jsonify({"ok": False, "message": "Área curricular no válida para este colegio.", "area_id": area_id, "jefes": [], "docentes": []}), 404
    docente = Docente.query.filter_by(id=docente_id, colegio_id=colegio_id).first()
    if not docente:
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, "Docente no válido para este colegio.", ok=False, status=400)
        abort(404)
    clave = f"{JEFE_AREA_PREFIX}{area.id}"
    perm = PermisoUsuario.query.filter_by(usuario_id=docente.usuario_id, clave=clave).first()
    msg = "No había jefatura activa para ese docente."
    ok = True
    status = 200
    if perm:
        perm.valor = False
        try:
            db.session.commit()
            msg = f"Jefatura de área removida para {docente.nombre} ({area.nombre})."
        except Exception as e:
            db.session.rollback()
            msg = f"Error al quitar jefe de área: {e}"
            ok = False
            status = 400
            if not _is_ajax_malla():
                flash(msg, "danger")
                return _redirect_malla_admin(area.id)
    if _is_ajax_malla():
        jefes, docentes = _estado_malla_area(colegio_id, area.id)
        return _json_malla_area(area, jefes, docentes, msg, ok=ok, status=status)
    if ok and perm:
        flash(msg, "warning")
    return _redirect_malla_admin(area.id)


@malla_bp.route("/area-docentes/agregar", methods=["POST"])
@login_required
def agregar_docente_area():
    if not _is_admin_like(current_user):
        abort(403)
    colegio_id = _colegio_id()
    area_id = request.form.get("area_id", type=int)
    docente_id = request.form.get("docente_id", type=int)
    area = _materia_area_colegio(colegio_id, area_id, ajax=_is_ajax_malla())
    if not area:
        return jsonify({"ok": False, "message": "Área curricular no válida para este colegio.", "area_id": area_id, "jefes": [], "docentes": []}), 404
    docente = Docente.query.filter_by(id=docente_id, colegio_id=colegio_id, activo=True).first()
    if not docente:
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, "Docente no válido para este colegio.", ok=False, status=400)
        abort(404)
    if not docente.usuario_id:
        msg = "El docente no tiene usuario asociado."
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=False, status=400)
        flash(msg, "warning")
        return _redirect_malla_admin(area.id)

    clave = f"{MIEMBRO_AREA_PREFIX}{area.id}"
    perm = PermisoUsuario.query.filter_by(usuario_id=docente.usuario_id, clave=clave).first()
    try:
        if not perm:
            db.session.add(PermisoUsuario(usuario_id=docente.usuario_id, clave=clave, valor=True))
        else:
            perm.valor = True
        db.session.commit()
        msg = f"{docente.nombre} agregado al área {area.nombre}."
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=True)
        flash(msg, "success")
    except Exception as e:
        db.session.rollback()
        msg = f"Error al agregar docente al área: {e}"
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, msg, ok=False, status=400)
        flash(msg, "danger")
    return _redirect_malla_admin(area.id)


@malla_bp.route("/area-docentes/quitar", methods=["POST"])
@login_required
def quitar_docente_area():
    if not _is_admin_like(current_user):
        abort(403)
    colegio_id = _colegio_id()
    area_id = request.form.get("area_id", type=int)
    docente_id = request.form.get("docente_id", type=int)
    area = _materia_area_colegio(colegio_id, area_id, ajax=_is_ajax_malla())
    if not area:
        return jsonify({"ok": False, "message": "Área curricular no válida para este colegio.", "area_id": area_id, "jefes": [], "docentes": []}), 404
    docente = Docente.query.filter_by(id=docente_id, colegio_id=colegio_id).first()
    if not docente:
        if _is_ajax_malla():
            jefes, docentes = _estado_malla_area(colegio_id, area.id)
            return _json_malla_area(area, jefes, docentes, "Docente no válido para este colegio.", ok=False, status=400)
        abort(404)

    clave = f"{MIEMBRO_AREA_PREFIX}{area.id}"
    perm = PermisoUsuario.query.filter_by(usuario_id=docente.usuario_id, clave=clave, valor=True).first()
    msg = "No había asignación activa para ese docente."
    ok = True
    status = 200
    if perm:
        try:
            perm.valor = False
            db.session.commit()
            msg = f"{docente.nombre} fue retirado del área {area.nombre}."
        except Exception as e:
            db.session.rollback()
            msg = f"Error al quitar docente del área: {e}"
            ok = False
            status = 400
            if not _is_ajax_malla():
                flash(msg, "danger")
                return _redirect_malla_admin(area.id)
    if _is_ajax_malla():
        jefes, docentes = _estado_malla_area(colegio_id, area.id)
        return _json_malla_area(area, jefes, docentes, msg, ok=ok, status=status)
    if ok and perm:
        flash(msg, "warning")
    return _redirect_malla_admin(area.id)


@malla_bp.route("/area-estado/<int:area_id>", methods=["GET"])
@login_required
def area_estado(area_id):
    if not _is_admin_like(current_user):
        return jsonify({"ok": False, "message": "No autorizado.", "area_id": area_id, "jefes": [], "docentes": []}), 403
    colegio_id = _colegio_id()
    area = _materia_area_colegio(colegio_id, area_id, ajax=True)
    if not area:
        return jsonify({"ok": False, "message": "Área curricular no válida para este colegio.", "area_id": area_id, "jefes": [], "docentes": []}), 404
    jefes, docentes = _estado_malla_area(colegio_id, area.id)
    return _json_malla_area(area, jefes, docentes, "Estado cargado.", ok=True)
