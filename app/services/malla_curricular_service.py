import json
from datetime import datetime

from app.extensions import db
from app.models.docente import Docente
from app.models.docente_area import DocenteAreas
from app.models.grupo import Grupo
from app.models.grupo_materia import GrupoMateria
from app.models.materia import Materia
from app.models.periodo_academico import PeriodoAcademico
from app.models.permiso_usuario import PermisoUsuario
from app.models.mallas_historial import MallaEvaluacion, MallaEvaluacionDetalle

JEFE_AREA_PREFIX = "malla.jefe_area."  # marca existente: jefe de área (id = materia/área curricular)
MIEMBRO_AREA_PREFIX = "malla.miembro_area."  # integrantes del área curricular (sin esquema nuevo)


def _is_admin_like(user):
    return bool(user and (getattr(user, "es_superadmin", False) or getattr(user, "es_admin_colegio", False) or getattr(user, "es_coordinador", False)))


def _ids_por_prefijo(user, prefix):
    if not user or not getattr(user, "is_authenticated", False):
        return []
    rows = PermisoUsuario.query.filter(
        PermisoUsuario.usuario_id == user.id,
        PermisoUsuario.clave.like(f"{prefix}%"),
        PermisoUsuario.valor.is_(True),
    ).all()
    ids = []
    for r in rows:
        raw = (r.clave or "")[len(prefix):]
        if raw.isdigit():
            ids.append(int(raw))
    return ids


def jefe_area_ids(user):
    """Return area_ids (areas_gestion legacy) where user is area chief."""
    return _ids_por_prefijo(user, JEFE_AREA_PREFIX)


def miembro_area_ids(user):
    """Return materia_ids (área curricular) where user is assigned as member (sin esquema nuevo)."""
    return _ids_por_prefijo(user, MIEMBRO_AREA_PREFIX)


def es_jefe_area(user, area_id=None):
    ids = jefe_area_ids(user)
    if area_id is None:
        return len(ids) > 0
    return int(area_id) in ids


def get_docente_actual(user):
    if not user or not getattr(user, "is_authenticated", False):
        return None
    if getattr(user, "rol", None) != "docente":
        return None
    return Docente.query.filter_by(usuario_id=user.id).first()


def _docentes_ids_por_areas(area_ids, colegio_id):
    if not area_ids:
        return []
    rows = DocenteAreas.query.filter(
        DocenteAreas.area_id.in_(area_ids),
        DocenteAreas.activo.is_(True),
    ).all()
    docente_ids = [r.docente_id for r in rows]
    if not docente_ids:
        return []
    # limitar a colegio
    valid = [d.id for d in Docente.query.filter(Docente.id.in_(docente_ids), Docente.colegio_id == colegio_id).all()]
    return valid


def _docentes_ids_por_materias(materia_ids, colegio_id):
    """Docentes vinculados a área curricular (materia) por permisos existentes (sin esquema nuevo)."""
    if not materia_ids:
        return []
    claves = []
    for mid in materia_ids:
        claves.append(f"{JEFE_AREA_PREFIX}{int(mid)}")
        claves.append(f"{MIEMBRO_AREA_PREFIX}{int(mid)}")
    rows = PermisoUsuario.query.filter(
        PermisoUsuario.clave.in_(claves),
        PermisoUsuario.valor.is_(True),
    ).all()
    user_ids = [r.usuario_id for r in rows]
    if not user_ids:
        return []
    valid = [d.id for d in Docente.query.filter(Docente.usuario_id.in_(user_ids), Docente.colegio_id == colegio_id).all()]
    return valid


def puede_ver_malla(user, grupo_materia=None, docente_id=None, colegio_id=None):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if _is_admin_like(user):
        if colegio_id is not None:
            return getattr(user, "colegio_id", None) == colegio_id or getattr(user, "es_superadmin", False)
        if grupo_materia is not None:
            return grupo_materia.grupo.colegio_id == getattr(user, "colegio_id", None) or getattr(user, "es_superadmin", False)
        return True

    doc = get_docente_actual(user)
    if not doc:
        return False
    if grupo_materia is not None:
        if grupo_materia.docente_id == doc.id:
            return True
        docente_id = grupo_materia.docente_id
        colegio_id = grupo_materia.grupo.colegio_id
    if docente_id == doc.id:
        return True
    col_id = colegio_id or doc.colegio_id
    # alcance legado por areas_gestion (si existiera)
    area_ids_legacy = []  # no dependemos de areas_gestion para UI nueva; se conserva compatibilidad por IDs ya guardados
    _ = area_ids_legacy
    # jefe/miebro por área curricular (materia)
    materia_ids = list(set(jefe_area_ids(user) + miembro_area_ids(user)))
    if materia_ids:
        permitidos = set(_docentes_ids_por_materias(materia_ids, col_id))
        if docente_id and int(docente_id) in permitidos:
            return True
        # jefe de área curricular: puede ver mallas de la materia
        jefe_ids = set(jefe_area_ids(user))
        if jefe_ids and grupo_materia is not None and int(getattr(grupo_materia, "materia_id", 0) or 0) in jefe_ids:
            return True
        if not docente_id and jefe_ids:
            return True
    return False


def puede_editar_malla(user, grupo_materia):
    """Docente only edits own assignment; admin/coordinador can edit too."""
    if not user or not getattr(user, "is_authenticated", False) or not grupo_materia:
        return False
    if _is_admin_like(user):
        return grupo_materia.grupo.colegio_id == getattr(user, "colegio_id", None) or getattr(user, "es_superadmin", False)
    doc = get_docente_actual(user)
    return bool(doc and grupo_materia.docente_id == doc.id)


def asignaciones_visibles(user, colegio_id, anio=None):
    """Return GrupoMateria queryset/list visible to user."""
    base = GrupoMateria.query.join(Grupo, Grupo.id == GrupoMateria.grupo_id).filter(
        Grupo.colegio_id == colegio_id,
        GrupoMateria.activo.is_(True),
        Grupo.activo.is_(True),
    )
    if anio:
        base = base.filter(Grupo.anio_lectivo == anio)
    if _is_admin_like(user):
        return base.order_by(Grupo.grado, Grupo.nombre, GrupoMateria.id).all()

    doc = get_docente_actual(user)
    if not doc:
        return []
    materia_ids_jefe = jefe_area_ids(user)
    materia_ids_miembro = miembro_area_ids(user)
    materia_ids = list(set(materia_ids_jefe + materia_ids_miembro))
    docente_ids = {doc.id}
    if materia_ids:
        docente_ids.update(_docentes_ids_por_materias(materia_ids, colegio_id))

    q = base.filter(GrupoMateria.docente_id.in_(list(docente_ids)))
    # Jefe de área curricular (materia): ve asignaciones de esa materia en el colegio.
    if materia_ids_jefe:
        q = base.filter((GrupoMateria.docente_id.in_(list(docente_ids))) | (GrupoMateria.materia_id.in_(list(materia_ids_jefe))))
    return q.order_by(Grupo.grado, Grupo.nombre, GrupoMateria.id).all()


def periodos_colegio(colegio_id, anio=None):
    q = PeriodoAcademico.query.filter_by(colegio_id=colegio_id)
    if anio:
        q = q.filter_by(anio=anio)
    return q.order_by(PeriodoAcademico.anio.desc(), PeriodoAcademico.orden.asc(), PeriodoAcademico.id.asc()).all()


def asegurar_periodo_siguiente(colegio_id, anio, periodo_actual=None, max_periodos=5):
    """Devuelve el siguiente periodo existente; si no existe y hay cupo, lo crea (sin migraciones)."""
    periodos = periodos_colegio(colegio_id, anio)
    ordenados = sorted(periodos, key=lambda x: ((x.orden or 0), x.id))
    if periodo_actual:
        for idx, p in enumerate(ordenados):
            if p.id == periodo_actual.id and idx + 1 < len(ordenados):
                return ordenados[idx + 1], False
        orden_actual = int(periodo_actual.orden or 0)
    else:
        orden_actual = int(ordenados[-1].orden) if ordenados else 0

    siguiente_orden = orden_actual + 1
    if siguiente_orden < 1:
        siguiente_orden = 1
    if siguiente_orden > max_periodos:
        return None, False

    existente = next((p for p in ordenados if int(p.orden or 0) == siguiente_orden), None)
    if existente:
        return existente, False

    nombres = {
        1: "Periodo 1",
        2: "Periodo 2",
        3: "Periodo 3",
        4: "Periodo 4",
        5: "Periodo 5",
    }
    nuevo = PeriodoAcademico(
        nombre=nombres.get(siguiente_orden, f"Periodo {siguiente_orden}"),
        anio=anio,
        orden=siguiente_orden,
        activo=(siguiente_orden == 1),
        colegio_id=colegio_id,
    )
    db.session.add(nuevo)
    db.session.flush()
    return nuevo, True


def periodos_por_anio(colegio_id):
    rows = periodos_colegio(colegio_id)
    grouped = {}
    for p in rows:
        grouped.setdefault(p.anio, []).append(p)
    # keep only up to 3 active/ordered periods per year by orden? no, return all ordered
    return grouped


def obtener_o_crear_malla(grupo_materia, periodo, anio_lectivo):
    grado = (grupo_materia.grupo.grado or "").strip() or "Sin grado"
    malla = MallaEvaluacion.query.filter_by(
        colegio_id=grupo_materia.grupo.colegio_id,
        docente_id=grupo_materia.docente_id,
        materia_id=grupo_materia.materia_id,
        grado=grado,
        periodo_id=periodo.id,
        anio_lectivo=anio_lectivo,
    ).first()
    if not malla:
        malla = MallaEvaluacion(
            colegio_id=grupo_materia.grupo.colegio_id,
            docente_id=grupo_materia.docente_id,
            materia_id=grupo_materia.materia_id,
            grado=grado,
            periodo_id=periodo.id,
            anio_lectivo=anio_lectivo,
            activo=True,
        )
        db.session.add(malla)
        db.session.flush()
    else:
        if malla.activo is False:
            malla.activo = True
    return malla


def _json_load(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dump(value):
    return json.dumps(value, ensure_ascii=False)


def _norm_semanas_list(value, count=4):
    try:
        count = int(count)
    except Exception:
        count = 4
    count = max(0, min(16, count))
    vals = [str(v or "") for v in (value or [])] if isinstance(value, list) else []
    if len(vals) < count:
        vals.extend([""] * (count - len(vals)))
    return vals[:count]


def _norm_rangos_list(value, count=4):
    try:
        count = int(count)
    except Exception:
        count = 4
    count = max(0, min(16, count))
    vals = value if isinstance(value, list) else []
    out = []
    for i in range(count):
        item = vals[i] if i < len(vals) and isinstance(vals[i], dict) else {}
        out.append({
            "desde": str(item.get("desde", "") or ""),
            "hasta": str(item.get("hasta", "") or ""),
        })
    return out


def _texto_a_semanas_legacy(texto, count):
    texto = str(texto or "").strip()
    if not texto:
        return ["" for _ in range(count)]
    # si existía texto plano, conservarlo en Semana 1
    vals = ["" for _ in range(count)]
    if count > 0:
        vals[0] = texto
    return vals


def _norm_items_list(value, count=1):
    try:
        count = int(count)
    except Exception:
        count = 1
    count = max(1, min(10, count))
    vals = [str(v or "") for v in value] if isinstance(value, list) else []
    if len(vals) < count:
        vals.extend([""] * (count - len(vals)))
    return vals[:count]


def _parse_items_text(raw, count=1):
    """Acepta JSON {"items":[...]} o texto plano legado (1 bloque)."""
    raw = "" if raw is None else str(raw)
    if raw.strip().startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and isinstance(obj.get("items"), list):
                return _norm_items_list(obj.get("items"), count)
        except Exception:
            pass
    # legado: texto plano = primer bloque
    items = [raw] + ([""] * (max(1, count) - 1))
    return _norm_items_list(items, count)


def _items_to_text(items):
    return _json_dump({"items": [str(v or "") for v in (items or [])]})


def detalle_a_fila(det, planeacion_count=4, competencias_count=1):
    rubrica = _json_load(det.rubrica_texto, {})
    planeacion = _json_load(det.planeacion_texto, {})
    registro = _json_load(det.registro_texto, {})
    meta = _json_load(det.analisis_texto, {})  # control de cambios / notas
    p_count = planeacion.get("count", planeacion_count)
    try:
        p_count = int(p_count)
    except Exception:
        p_count = planeacion_count
    p_count = max(0, min(16, p_count))

    c_count = meta.get("competencias_count", competencias_count)
    try:
        c_count = int(c_count)
    except Exception:
        c_count = competencias_count
    c_count = max(1, min(10, c_count))

    # Registro semanal sincronizado con planeación. Compatibilidad con formato previo {"texto":...}
    reg_semanas_raw = registro.get("semanas")
    if isinstance(reg_semanas_raw, list):
        reg_semanas = _norm_semanas_list(reg_semanas_raw, p_count)
    else:
        reg_semanas = _texto_a_semanas_legacy(registro.get("texto", ""), p_count)

    comp_items = _parse_items_text(det.competencia_texto or "", c_count)
    ind_items = _parse_items_text(det.indicador_texto or "", c_count)

    return {
        "id": det.id,
        "competencia_items": comp_items,
        "indicador_items": ind_items,
        "competencias_count": c_count,
        "planeacion_semanas": _norm_semanas_list(planeacion.get("semanas", []), p_count),
        "planeacion_rangos": _norm_rangos_list(planeacion.get("rangos", []), p_count),
        "registro_semanas": reg_semanas,
        "registro_rangos": _norm_rangos_list(registro.get("rangos", []), p_count),
        "planeacion_count": p_count,
        "rubrica": {
            "superior": rubrica.get("superior", ""),
            "alto": rubrica.get("alto", ""),
            "basico": rubrica.get("basico", ""),
            "bajo": rubrica.get("bajo", ""),
        },
        "resultados_texto": det.resultados_texto or "",
        "plan_apoyo_texto": det.plan_apoyo_texto or "",
        "notas_control": meta.get("notas_control", ""),
        "cambios": meta.get("cambios", []),
    }


def _control_doc_desde_detalles(detalles):
    for det in detalles:
        meta = _json_load(det.analisis_texto, {})
        docs = meta.get("control_cambios_doc")
        if isinstance(docs, list) and docs:
            # normalize
            out = []
            for item in docs[:30]:
                if isinstance(item, dict):
                    out.append({
                        "fecha": str(item.get("fecha", "")),
                        "cambios": str(item.get("cambios", "")),
                        "responsables": str(item.get("responsables", "")),
                        "revisaron": str(item.get("revisaron", "")),
                        "aprobaron": str(item.get("aprobaron", "")),
                    })
            if out:
                return out
    return []


def _estado_malla_desde_detalles(detalles):
    for det in detalles:
        meta = _json_load(det.analisis_texto, {})
        estado = meta.get("estado_malla")
        if isinstance(estado, dict):
            return {
                "cerrado": bool(estado.get("cerrado")),
                "fecha_cierre": str(estado.get("fecha_cierre", "") or ""),
                "cerrado_por": estado.get("cerrado_por"),
            }
    return {"cerrado": False, "fecha_cierre": "", "cerrado_por": None}


def malla_tiene_contenido(grupo_materia, periodo, anio_lectivo):
    grado = (grupo_materia.grupo.grado or "").strip() or "Sin grado"
    malla = MallaEvaluacion.query.filter_by(
        colegio_id=grupo_materia.grupo.colegio_id,
        docente_id=grupo_materia.docente_id,
        materia_id=grupo_materia.materia_id,
        grado=grado,
        periodo_id=periodo.id,
        anio_lectivo=anio_lectivo,
        activo=True,
    ).first()
    if not malla:
        return False
    detalles = MallaEvaluacionDetalle.query.filter_by(malla_id=malla.id).all()
    for det in detalles:
        planeacion = _json_load(det.planeacion_texto, {})
        registro = _json_load(det.registro_texto, {})
        rubrica = _json_load(det.rubrica_texto, {})
        meta = _json_load(det.analisis_texto, {})
        vals = [
            det.competencia_texto, det.indicador_texto, det.resultados_texto, det.plan_apoyo_texto,
            meta.get("notas_control"),
        ]
        vals += [str(x or "") for x in (planeacion.get("semanas") or [])]
        vals += [str(x or "") for x in (registro.get("semanas") or [])]
        for r in (planeacion.get("rangos") or []) + (registro.get("rangos") or []):
            if isinstance(r, dict):
                vals += [str(r.get("desde", "")), str(r.get("hasta", ""))]
        if isinstance(rubrica, dict):
            vals += [str(rubrica.get(k, "")) for k in ("superior", "alto", "basico", "bajo")]
        if any(str(v or "").strip() for v in vals):
            return True
    return False


def cargar_malla(grupo_materia, periodo, anio_lectivo, planeacion_count=4, competencias_count=1):
    grado = (grupo_materia.grupo.grado or "").strip() or "Sin grado"
    malla = MallaEvaluacion.query.filter_by(
        colegio_id=grupo_materia.grupo.colegio_id,
        docente_id=grupo_materia.docente_id,
        materia_id=grupo_materia.materia_id,
        grado=grado,
        periodo_id=periodo.id,
        anio_lectivo=anio_lectivo,
        activo=True,
    ).first()
    filas = []
    control_cambios_doc = []
    estado_malla = {"cerrado": False, "fecha_cierre": "", "cerrado_por": None}
    if malla:
        detalles = MallaEvaluacionDetalle.query.filter_by(malla_id=malla.id).order_by(
            MallaEvaluacionDetalle.orden.asc(), MallaEvaluacionDetalle.id.asc()
        ).all()
        filas = [detalle_a_fila(d, planeacion_count=planeacion_count, competencias_count=competencias_count) for d in detalles]
        control_cambios_doc = _control_doc_desde_detalles(detalles)
        estado_malla = _estado_malla_desde_detalles(detalles)
    if not filas:
        filas = [fila_vacia(planeacion_count=planeacion_count, competencias_count=competencias_count)]
    if not control_cambios_doc:
        control_cambios_doc = [{"fecha": "", "cambios": "", "responsables": "", "revisaron": "", "aprobaron": ""}]
    return malla, filas, control_cambios_doc, estado_malla


def fila_vacia(planeacion_count=4, competencias_count=1):
    try:
        planeacion_count = int(planeacion_count)
    except Exception:
        planeacion_count = 4
    planeacion_count = max(0, min(16, planeacion_count))
    try:
        competencias_count = int(competencias_count)
    except Exception:
        competencias_count = 1
    competencias_count = max(1, min(10, competencias_count))
    try:
        competencias_count = int(competencias_count)
    except Exception:
        competencias_count = 1
    competencias_count = max(1, min(10, competencias_count))
    return {
        "id": None,
        "competencia_items": ["" for _ in range(competencias_count)],
        "indicador_items": ["" for _ in range(competencias_count)],
        "competencias_count": competencias_count,
        "planeacion_semanas": ["" for _ in range(planeacion_count)],
        "planeacion_rangos": [{"desde": "", "hasta": ""} for _ in range(planeacion_count)],
        "registro_semanas": ["" for _ in range(planeacion_count)],
        "registro_rangos": [{"desde": "", "hasta": ""} for _ in range(planeacion_count)],
        "planeacion_count": planeacion_count,
        "rubrica": {"superior": "", "alto": "", "basico": "", "bajo": ""},
        "resultados_texto": "",
        "plan_apoyo_texto": "",
        "notas_control": "",
        "cambios": [],
    }


def _norm_semanas(value, count=4):
    try:
        count = int(count)
    except Exception:
        count = 4
    count = max(0, min(16, count))
    vals = [str(v or "") for v in value[:count]] if isinstance(value, list) else []
    while len(vals) < count:
        vals.append("")
    return vals


def _norm_rangos(value, count=4):
    try:
        count = int(count)
    except Exception:
        count = 4
    count = max(0, min(16, count))
    vals = value if isinstance(value, list) else []
    out = []
    for i in range(count):
        item = vals[i] if i < len(vals) and isinstance(vals[i], dict) else {}
        out.append({
            "desde": str(item.get("desde", "") or "").strip(),
            "hasta": str(item.get("hasta", "") or "").strip(),
        })
    return out


def estado_malla_periodo(grupo_materia, periodo, anio_lectivo):
    grado = (grupo_materia.grupo.grado or "").strip() or "Sin grado"
    malla = MallaEvaluacion.query.filter_by(
        colegio_id=grupo_materia.grupo.colegio_id,
        docente_id=grupo_materia.docente_id,
        materia_id=grupo_materia.materia_id,
        grado=grado,
        periodo_id=periodo.id,
        anio_lectivo=anio_lectivo,
        activo=True,
    ).first()
    if not malla:
        return {"cerrado": False, "fecha_cierre": "", "cerrado_por": None}
    detalles = MallaEvaluacionDetalle.query.filter_by(malla_id=malla.id).all()
    return _estado_malla_desde_detalles(detalles)


def periodo_bloqueado_por_estado(grupo_materia, periodo, anio_lectivo, periodos):
    """Congelado real: cerrado explícitamente o existe periodo posterior con contenido."""
    estado = estado_malla_periodo(grupo_materia, periodo, anio_lectivo)
    if estado.get("cerrado"):
        return True, "cerrado"
    contenido_por_periodo = {p.id: malla_tiene_contenido(grupo_materia, p, anio_lectivo) for p in periodos}
    posterior_con_contenido = any((otro.orden or 0) > (periodo.orden or 0) and contenido_por_periodo.get(otro.id) for otro in periodos)
    if posterior_con_contenido:
        return True, "posterior"
    return False, ""


def cerrar_malla_periodo(grupo_materia, periodo, anio_lectivo, usuario_id):
    """Marca la malla del periodo como cerrada (congelada). No cambia esquema BD."""
    malla = obtener_o_crear_malla(grupo_materia, periodo, anio_lectivo)
    detalles = MallaEvaluacionDetalle.query.filter_by(malla_id=malla.id).order_by(
        MallaEvaluacionDetalle.orden.asc(), MallaEvaluacionDetalle.id.asc()
    ).all()
    if not detalles:
        # crear una fila vacía para portar estado si no hay contenido aún
        det = MallaEvaluacionDetalle(malla_id=malla.id, orden=0)
        db.session.add(det)
        db.session.flush()
        detalles = [det]
    estado = {
        "cerrado": True,
        "fecha_cierre": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "cerrado_por": usuario_id,
    }
    for det in detalles:
        meta = _json_load(det.analisis_texto, {})
        meta["estado_malla"] = estado
        det.analisis_texto = _json_dump(meta)
    malla.fecha_actualizacion = datetime.utcnow()
    malla.activo = True
    return malla, estado


def guardar_malla(grupo_materia, periodo, anio_lectivo, filas_data, usuario_id, planeacion_count=4, control_cambios_doc=None, cerrar_periodo=False, competencias_count=1):
    try:
        planeacion_count = int(planeacion_count)
    except Exception:
        planeacion_count = 4
    planeacion_count = max(0, min(16, planeacion_count))
    try:
        competencias_count = int(competencias_count)
    except Exception:
        competencias_count = 1
    competencias_count = max(1, min(10, competencias_count))

    malla = obtener_o_crear_malla(grupo_materia, periodo, anio_lectivo)
    existentes = {d.id: d for d in MallaEvaluacionDetalle.query.filter_by(malla_id=malla.id).all()}
    vistos = set()
    orden = 0
    control_doc = []
    for item in (control_cambios_doc or []):
        if not isinstance(item, dict):
            continue
        row = {
            "fecha": str(item.get("fecha", "")).strip(),
            "cambios": str(item.get("cambios", "")).strip(),
            "responsables": str(item.get("responsables", "")).strip(),
            "revisaron": str(item.get("revisaron", "")).strip(),
            "aprobaron": str(item.get("aprobaron", "")).strip(),
        }
        if any(row.values()):
            control_doc.append(row)
    control_doc = control_doc[:30]

    estado_actual = _estado_malla_desde_detalles(list(existentes.values()))
    estado_malla = {
        "cerrado": bool(estado_actual.get("cerrado")),
        "fecha_cierre": estado_actual.get("fecha_cierre", "") or "",
        "cerrado_por": estado_actual.get("cerrado_por"),
    }
    if cerrar_periodo:
        estado_malla = {
            "cerrado": True,
            "fecha_cierre": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            "cerrado_por": usuario_id,
        }
    for row in filas_data:
        comp_items = _norm_items_list(row.get("competencia_items"), competencias_count)
        ind_items = _norm_items_list(row.get("indicador_items"), competencias_count)
        # compatibilidad legacy
        if not any(str(x).strip() for x in comp_items) and row.get("competencia_texto"):
            comp_items = _norm_items_list([row.get("competencia_texto")], competencias_count)
        if not any(str(x).strip() for x in ind_items) and row.get("indicador_texto"):
            ind_items = _norm_items_list([row.get("indicador_texto")], competencias_count)
        planeacion = _norm_semanas(row.get("planeacion_semanas"), planeacion_count)
        planeacion_rangos = _norm_rangos(row.get("planeacion_rangos"), planeacion_count)
        registro = _norm_semanas(row.get("registro_semanas"), planeacion_count)
        registro_rangos = _norm_rangos(row.get("registro_rangos"), planeacion_count)
        rubrica = {
            "superior": (row.get("rubrica_superior") or "").strip(),
            "alto": (row.get("rubrica_alto") or "").strip(),
            "basico": (row.get("rubrica_basico") or "").strip(),
            "bajo": (row.get("rubrica_bajo") or "").strip(),
        }
        resultados = (row.get("resultados_texto") or "").strip()
        plan_apoyo = (row.get("plan_apoyo_texto") or "").strip()
        notas = (row.get("notas_control") or "").strip()
        # skip fully empty rows
        rango_vals = [v for r in (planeacion_rangos + registro_rangos) for v in [r.get("desde",""), r.get("hasta","")]]
        if not any([resultados, plan_apoyo, notas] + comp_items + ind_items + planeacion + registro + rango_vals + list(rubrica.values())):
            continue

        det_id = row.get("id")
        det = existentes.get(int(det_id)) if det_id and str(det_id).isdigit() else None
        if not det:
            det = MallaEvaluacionDetalle(malla_id=malla.id, orden=orden)
            db.session.add(det)
        meta_prev = _json_load(det.analisis_texto, {})
        cambios = meta_prev.get("cambios", [])
        snapshot = {
            "competencia_items": comp_items,
            "indicador_items": ind_items,
            "competencias_count": competencias_count,
            "planeacion": planeacion,
            "planeacion_rangos": planeacion_rangos,
            "planeacion_count": planeacion_count,
            "registro_semanas": registro,
            "registro_rangos": registro_rangos,
            "rubrica": rubrica,
            "resultados_texto": resultados,
            "plan_apoyo_texto": plan_apoyo,
            "notas_control": notas,
        }
        # append change log entry when there is an actual change
        prev_snapshot = meta_prev.get("ultimo", {})
        if prev_snapshot != snapshot:
            cambios.append({
                "fecha": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                "usuario_id": usuario_id,
                "resumen": "Actualización de fila",
            })
            # keep compact
            cambios = cambios[-20:]

        det.orden = orden
        det.competencia_texto = _items_to_text(comp_items)
        det.indicador_texto = _items_to_text(ind_items)
        det.planeacion_texto = _json_dump({"semanas": planeacion, "rangos": planeacion_rangos, "count": planeacion_count})
        det.registro_texto = _json_dump({"semanas": registro, "rangos": registro_rangos, "count": planeacion_count})
        det.rubrica_texto = _json_dump(rubrica)
        det.resultados_texto = resultados
        det.plan_apoyo_texto = plan_apoyo
        det.analisis_texto = _json_dump({"notas_control": notas, "cambios": cambios, "ultimo": snapshot, "control_cambios_doc": control_doc, "estado_malla": estado_malla, "competencias_count": competencias_count})
        db.session.flush()
        vistos.add(det.id)
        orden += 1

    # remove rows no longer present in form
    for det_id, det in existentes.items():
        if det_id not in vistos:
            db.session.delete(det)

    # Si se pidió cerrar periodo y no quedó ninguna fila (todo vacío), crear una fila portadora de estado.
    if cerrar_periodo and not vistos:
        det = MallaEvaluacionDetalle(malla_id=malla.id, orden=0)
        det.competencia_texto = ""
        det.indicador_texto = ""
        det.planeacion_texto = _json_dump({"semanas": _norm_semanas([], planeacion_count), "rangos": _norm_rangos([], planeacion_count), "count": planeacion_count})
        det.registro_texto = _json_dump({"semanas": _norm_semanas([], planeacion_count), "rangos": _norm_rangos([], planeacion_count), "count": planeacion_count})
        det.rubrica_texto = _json_dump({"superior": "", "alto": "", "basico": "", "bajo": ""})
        det.resultados_texto = ""
        det.plan_apoyo_texto = ""
        det.analisis_texto = _json_dump({"notas_control": "", "cambios": [], "ultimo": {}, "control_cambios_doc": control_doc, "estado_malla": estado_malla})
        db.session.add(det)

    malla.fecha_actualizacion = datetime.utcnow()
    malla.activo = True
    return malla
