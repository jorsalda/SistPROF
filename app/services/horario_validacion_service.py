"""Helpers compartidos para validación/reglas de Horario y Carga Académica.

Sin cambios de esquema BD. Todas las consultas usan identidad canónica de celda:
    grupo (vía GrupoMateria.grupo_id) + dia + hora_inicio, con Clase.activo == True.
"""

from datetime import datetime

from app.extensions import db
from app.models.clase import Clase, DiaSemana
from app.models.grupo_materia import GrupoMateria


LIMITE_HORAS_DOCENTE_SEMANAL = 22


def parse_hora(hora_str):
    if hasattr(hora_str, "hour"):
        return hora_str
    return datetime.strptime(str(hora_str), "%H:%M").time()


def normalizar_dia(dia):
    if isinstance(dia, DiaSemana):
        return dia
    return DiaSemana(str(dia).lower())


def clase_activa_grupo_celda(grupo_id, dia, hora_inicio, colegio_id=None):
    """Retorna la Clase activa canónica del grupo en la celda dia+hora_inicio.

    No usa colegio+dia+hora_inicio como identidad propia; filtra por grupo vía GrupoMateria.
    Si hay duplicados legacy activos, prioriza id más reciente (debe reportarse externamente).
    """
    dia_enum = normalizar_dia(dia)
    hora = parse_hora(hora_inicio)
    query = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        GrupoMateria.grupo_id == grupo_id,
        Clase.activo == True,
        Clase.dia == dia_enum,
        Clase.hora_inicio == hora,
    )
    if colegio_id is not None:
        query = query.filter(Clase.colegio_id == colegio_id)
    return query.order_by(Clase.id.desc()).first()


def clases_activas_grupo(grupo_id, colegio_id=None):
    query = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        GrupoMateria.grupo_id == grupo_id,
        Clase.activo == True,
    )
    if colegio_id is not None:
        query = query.filter(Clase.colegio_id == colegio_id)
    return query.all()


def contar_bloques_docente_activos(docente_id, colegio_id=None, excluir_clase_ids=None):
    """Cuenta bloques/clases activas del docente. Unidad v1: 1 Clase activa = 1 bloque."""
    query = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        GrupoMateria.docente_id == docente_id,
        Clase.activo == True,
    )
    if colegio_id is not None:
        query = query.filter(Clase.colegio_id == colegio_id)
    excluir = {int(i) for i in (excluir_clase_ids or []) if i}
    if excluir:
        query = query.filter(~Clase.id.in_(excluir))
    return query.count()


def calcular_horas_docente_en_plan(items_asignados, excluir_clase_ids=None):
    """Calcula carga por docente para un plan de guardado.

    items_asignados: iterable de dicts con claves docente_id, clase_previa_id (opcional).
    Retorna dict docente_id -> bloques_efectivos.
    """
    carga = {}
    for item in items_asignados:
        docente_id = item.get("docente_id")
        if not docente_id:
            continue
        docente_id = int(docente_id)
        if docente_id not in carga:
            carga[docente_id] = contar_bloques_docente_activos(
                docente_id,
                colegio_id=item.get("colegio_id"),
                excluir_clase_ids=excluir_clase_ids,
            )
        clase_previa_id = item.get("clase_previa_id")
        cuenta_previa = bool(clase_previa_id and int(clase_previa_id) in set(int(i) for i in (excluir_clase_ids or []) if i))
        # excluir_clase_ids se usa para no contar la celda propia que será reemplazada;
        # si la celda previa era del mismo docente, no sumar delta.
        misma_celda_mismo_docente = bool(item.get("clase_previa_mismo_docente"))
        if not misma_celda_mismo_docente:
            carga[docente_id] += 1
    return carga


def buscar_cruce_docente(colegio_id, docente_id, dia, hora_inicio, grupo_id_actual, excluir_clase_id=None, hora_fin=None):
    """Busca conflicto activo del docente.

    - Si hora_fin se provee: detecta solapamiento por intervalo [inicio, fin).
    - Siempre considera también igualdad exacta de franja (inicio/fin) porque existe
      constraint DB horario_unico(docente_id,dia,hora_inicio,hora_fin), que puede
      disparar aunque no haya solapamiento "clásico" en consultas laxas.
    """
    dia_enum = normalizar_dia(dia)
    hora = parse_hora(hora_inicio)
    fin = parse_hora(hora_fin) if hora_fin is not None else None
    base = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.dia == dia_enum,
        Clase.activo == True,
        GrupoMateria.docente_id == docente_id,
        GrupoMateria.grupo_id != grupo_id_actual,
    )
    if excluir_clase_id:
        base = base.filter(Clase.id != int(excluir_clase_id))

    if fin is not None:
        # solapamiento [inicio, fin) con clases activas de otros grupos
        solape = base.filter(Clase.hora_inicio < fin, Clase.hora_fin > hora).first()
        if solape:
            return solape
        # horario_unico en BD es (docente_id,dia,hora_inicio,hora_fin) sin filtrar activo.
        # Si existe cualquier fila con esa llave exacta, el INSERT fallaría: reportar conflicto claro.
        exacta_q = db.session.query(Clase).filter(
            Clase.docente_id == docente_id,
            Clase.dia == dia_enum,
            Clase.hora_inicio == hora,
            Clase.hora_fin == fin,
        )
        if excluir_clase_id:
            exacta_q = exacta_q.filter(Clase.id != int(excluir_clase_id))
        exacta = exacta_q.first()
        if exacta:
            return exacta
        return None

    # fallback v1 por hora_inicio
    return base.filter(Clase.hora_inicio == hora).first()


def validar_grupo_materia_para_celda(gm, grupo_id):
    """Valida que una GM pueda ser asignada en la grilla del grupo."""
    if not gm:
        return False, "La asignación no existe."
    if gm.grupo_id != grupo_id:
        return False, "La materia no pertenece al grupo."
    if not gm.activo:
        return False, "La materia no está activa en la carga académica del grupo."
    if not gm.docente_id:
        nombre = gm.materia.nombre if getattr(gm, "materia", None) else gm.id
        return False, f"La materia '{nombre}' no tiene docente asignado."
    docente = getattr(gm, "docente", None)
    if docente is not None and hasattr(docente, "activo") and not docente.activo:
        return False, f"El docente '{docente.nombre}' está inactivo."
    if int(gm.horas_semanales or 0) <= 0:
        nombre = gm.materia.nombre if getattr(gm, "materia", None) else gm.id
        return False, f"La materia '{nombre}' no tiene horas semanales válidas."
    return True, None


def resumen_horas_gm(grupo_id, colegio_id=None):
    """Retorna {gm_id: {'gm': gm, 'asignadas': n, 'pendientes': n}} para GMs activas válidas."""
    gms = GrupoMateria.query.filter_by(grupo_id=grupo_id, activo=True).all()
    clases = clases_activas_grupo(grupo_id, colegio_id=colegio_id)
    conteo = {}
    for c in clases:
        conteo[c.grupo_materia_id] = conteo.get(c.grupo_materia_id, 0) + 1
    resumen = {}
    for gm in gms:
        asignadas = conteo.get(gm.id, 0)
        objetivo = int(gm.horas_semanales or 0)
        resumen[gm.id] = {
            "gm": gm,
            "asignadas": asignadas,
            "objetivo": objetivo,
            "pendientes": max(objetivo - asignadas, 0),
            "exceso": max(asignadas - objetivo, 0),
        }
    return resumen


def cargas_docentes_colegio(colegio_id):
    """Retorna {docente_id: bloques_activos} para clases activas del colegio."""
    rows = db.session.query(Clase.docente_id, db.func.count(Clase.id)).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        Clase.docente_id.isnot(None),
    ).group_by(Clase.docente_id).all()
    return {int(doc_id): int(total or 0) for doc_id, total in rows}


def docentes_completos_ids(colegio_id, limite=LIMITE_HORAS_DOCENTE_SEMANAL):
    cargas = cargas_docentes_colegio(colegio_id)
    return {doc_id for doc_id, total in cargas.items() if total >= limite}


def contraste_horario_vs_carga(grupo, colegio_id):
    """Contrasta horario real del grupo vs. GrupoMateria (asignación académica)."""
    gms = GrupoMateria.query.filter_by(grupo_id=grupo.id, activo=True).all()
    clases = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo.id,
        GrupoMateria.activo == True,
    ).all()
    cargas_doc = cargas_docentes_colegio(colegio_id)
    por_gm = {}
    for c in clases:
        por_gm.setdefault(c.grupo_materia_id, []).append(c)

    materias = []
    docentes_map = {}
    faltantes_total = 0
    excesos_total = 0
    for gm in gms:
        objetivo = int(gm.horas_semanales or 0)
        clases_gm = por_gm.get(gm.id, [])
        ubicadas = len(clases_gm)
        faltan = max(objetivo - ubicadas, 0)
        exceso = max(ubicadas - objetivo, 0)
        faltantes_total += faltan
        excesos_total += exceso
        carga_doc = int(cargas_doc.get(gm.docente_id, 0)) if gm.docente_id else 0
        docente_nombre = gm.docente.nombre if gm.docente else 'Sin docente'
        docentes_map.setdefault(gm.docente_id, {
            'docente_id': gm.docente_id,
            'docente': docente_nombre,
            'carga_actual': carga_doc,
            'limite': LIMITE_HORAS_DOCENTE_SEMANAL,
            'completo': carga_doc >= LIMITE_HORAS_DOCENTE_SEMANAL,
            'pendientes_grupo': 0,
            'materias_pendientes': [],
        })
        if faltan > 0:
            docentes_map[gm.docente_id]['pendientes_grupo'] += faltan
            docentes_map[gm.docente_id]['materias_pendientes'].append(gm.materia.nombre if gm.materia else str(gm.materia_id))
        materias.append({
            'materia': gm.materia.nombre if gm.materia else str(gm.materia_id),
            'docente': docente_nombre,
            'docente_id': gm.docente_id,
            'horas_carga': objetivo,
            'horas_ubicadas': ubicadas,
            'faltan': faltan,
            'exceso': exceso,
            'carga_docente': carga_doc,
            'limite_docente': LIMITE_HORAS_DOCENTE_SEMANAL,
            'docente_completo': carga_doc >= LIMITE_HORAS_DOCENTE_SEMANAL,
        })

    clases_desfasadas = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo.id,
        GrupoMateria.activo == False,
    ).count()

    docentes_pendientes = [d for d in docentes_map.values() if d.get('pendientes_grupo', 0) > 0 or d.get('completo')]
    docentes_pendientes.sort(key=lambda x: (-int(x.get('pendientes_grupo', 0)), -int(x.get('carga_actual', 0)), (x.get('docente') or '')))
    return {
        'materias': materias,
        'horas_faltantes': [m for m in materias if m['faltan'] > 0],
        'horas_exceso': [m for m in materias if m['exceso'] > 0],
        'faltantes_total': faltantes_total,
        'excesos_total': excesos_total,
        'clases_desfasadas': clases_desfasadas,
        'docentes_pendientes': docentes_pendientes,
        'cargas_docentes': cargas_doc,
    }
