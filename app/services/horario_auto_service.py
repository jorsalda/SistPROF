"""Auto-completado de horario (Paso 3 PLAN.md).

Modo: completar faltantes. Sin cambios de BD, sin modales.
- Post-commit respecto a guardado de Carga Académica.
- No bloquea guardado de carga: errores se reportan en resumen.
- Identidad canónica de celda: grupo (vía GrupoMateria.grupo_id) + dia + hora_inicio, Clase.activo=True.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.extensions import db
from app.models.clase import Clase, DiaSemana
from app.models.grupo import Grupo
from app.models.grupo_materia import GrupoMateria
from app.models.jornada_bloque import JornadaBloque
from app.services.horario_validacion_service import (
    LIMITE_HORAS_DOCENTE_SEMANAL,
    buscar_cruce_docente,
    clase_activa_grupo_celda,
    contar_bloques_docente_activos,
    validar_grupo_materia_para_celda,
)

DIAS_ORDEN = ["lunes", "martes", "miercoles", "jueves", "viernes"]


@dataclass
class ResultadoAutoHorario:
    grupo_id: int
    grupo_nombre: str
    creadas: int = 0
    omitidas: int = 0
    conflictos: list = field(default_factory=list)
    advertencias: list = field(default_factory=list)
    asignaciones: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "grupo_id": self.grupo_id,
            "grupo_nombre": self.grupo_nombre,
            "creadas": self.creadas,
            "omitidas": self.omitidas,
            "conflictos": self.conflictos,
            "advertencias": self.advertencias,
            "asignaciones": self.asignaciones,
            "meta": self.meta,
        }


def _construir_grilla(grupo):
    jornada = grupo.jornada
    bloques_clase = []
    if jornada:
        bloques_clase = JornadaBloque.query.filter_by(
            jornada_id=jornada.id, tipo="clase", activo=True
        ).order_by(JornadaBloque.orden, JornadaBloque.hora_inicio).all()

    grilla = []
    fallback = False
    if bloques_clase:
        for b in bloques_clase:
            grilla.append({
                "inicio": b.hora_inicio,
                "fin": b.hora_fin,
                "inicio_str": b.hora_inicio.strftime("%H:%M"),
                "fin_str": b.hora_fin.strftime("%H:%M"),
                "orden": b.orden,
            })
    elif jornada and jornada.hora_inicio and jornada.hora_fin:
        fallback = True
        hora_actual = datetime.combine(datetime.today(), jornada.hora_inicio)
        hora_final = datetime.combine(datetime.today(), jornada.hora_fin)
        orden = 1
        while hora_actual < hora_final:
            fin = hora_actual + timedelta(hours=1)
            grilla.append({
                "inicio": hora_actual.time(),
                "fin": fin.time(),
                "inicio_str": hora_actual.strftime("%H:%M"),
                "fin_str": fin.strftime("%H:%M"),
                "orden": orden,
            })
            hora_actual = fin
            orden += 1
    else:
        fallback = True
        for i, h in enumerate(range(7, 18), start=1):
            grilla.append({
                "inicio": datetime.strptime(f"{h:02d}:00", "%H:%M").time(),
                "fin": datetime.strptime(f"{h+1:02d}:00", "%H:%M").time(),
                "inicio_str": f"{h:02d}:00",
                "fin_str": f"{h+1:02d}:00",
                "orden": i,
            })
    return grilla, fallback


def _pares_dobles_consecutivos(grilla):
    """Pares adyacentes por orden, contiguos en tiempo (fin==inicio)."""
    pares = []
    for i in range(len(grilla) - 1):
        a, b = grilla[i], grilla[i + 1]
        contiguos = a["fin"] == b["inicio"]
        adyacentes_orden = (b["orden"] - a["orden"]) == 1
        if contiguos and adyacentes_orden:
            pares.append((i, i + 1))
    return pares


def _celda_ocupada_grupo(ocupadas_grupo, dia, inicio_str):
    return (dia, inicio_str) in ocupadas_grupo


def _docente_ocupado(ocupadas_docente, docente_id, dia, inicio_str):
    return (docente_id, dia, inicio_str) in ocupadas_docente


def _puede_asignar_slot(gm, dia, bloque, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id):
    inicio_str = bloque["inicio_str"]
    if _celda_ocupada_grupo(ocupadas_grupo, dia, inicio_str):
        return False, "celda_ocupada"
    if _docente_ocupado(ocupadas_docente, gm.docente_id, dia, inicio_str):
        return False, "cruce_docente"
    # Cruce externo real en BD/estado actual (incluye otros grupos no presentes en ocupadas_docente si se desea; ocupadas_docente ya debe contenerlos)
    if carga_docente.get(gm.docente_id, 0) >= LIMITE_HORAS_DOCENTE_SEMANAL:
        return False, "limite_22h"
    return True, None


def _reservar_slot(gm, dia, bloque, ocupadas_grupo, carga_docente, ocupadas_docente):
    inicio_str = bloque["inicio_str"]
    ocupadas_grupo.add((dia, inicio_str))
    ocupadas_docente.add((gm.docente_id, dia, inicio_str))
    carga_docente[gm.docente_id] = carga_docente.get(gm.docente_id, 0) + 1


def _liberar_slot(gm, dia, bloque, ocupadas_grupo, carga_docente, ocupadas_docente):
    inicio_str = bloque["inicio_str"]
    ocupadas_grupo.discard((dia, inicio_str))
    ocupadas_docente.discard((gm.docente_id, dia, inicio_str))
    carga_docente[gm.docente_id] = max(carga_docente.get(gm.docente_id, 0) - 1, 0)


def _ordenar_gms(gms_pendientes, carga_docente):
    # Determinista: más horas pendientes, mayor carga docente, nombre materia, gm.id
    return sorted(
        gms_pendientes,
        key=lambda x: (
            -int(x["pendientes"]),
            -int(carga_docente.get(x["gm"].docente_id, 0)),
            (x["gm"].materia.nombre or "").lower() if x["gm"].materia else "",
            int(x["gm"].id),
        ),
    )


def _candidatos_dobles(gm, grilla, pares, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id, dias_usados_materia, dia_doble_asignado):
    candidatos = []
    for dia in DIAS_ORDEN:
        if dia in dia_doble_asignado:
            continue
        for ia, ib in pares:
            ba, bb = grilla[ia], grilla[ib]
            ok_a, _ = _puede_asignar_slot(gm, dia, ba, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id)
            ok_b, _ = _puede_asignar_slot(gm, dia, bb, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id)
            if ok_a and ok_b:
                # scoring simple determinista: preferir día menos cargado y no usado por materia
                carga_dia = sum(1 for d, _h in ocupadas_grupo if d == dia)
                usado = 1 if dia in dias_usados_materia else 0
                candidatos.append({
                    "tipo": "doble",
                    "dia": dia,
                    "bloques": [ba, bb],
                    "score": (usado, carga_dia, DIAS_ORDEN.index(dia), ia),
                })
    candidatos.sort(key=lambda c: c["score"])
    return candidatos


def _candidatos_simples(gm, grilla, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id, dias_usados_materia, dia_doble_materia=None, evitar_dia_doble=True):
    candidatos = []
    for dia in DIAS_ORDEN:
        for idx, bloque in enumerate(grilla):
            ok, _ = _puede_asignar_slot(gm, dia, bloque, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id)
            if not ok:
                continue
            carga_dia = sum(1 for d, _h in ocupadas_grupo if d == dia)
            usado = 1 if dia in dias_usados_materia else 0
            penaliza_doble = 1 if (evitar_dia_doble and dia_doble_materia and dia == dia_doble_materia) else 0
            candidatos.append({
                "tipo": "simple",
                "dia": dia,
                "bloques": [bloque],
                "score": (penaliza_doble, usado, carga_dia, DIAS_ORDEN.index(dia), idx),
            })
    candidatos.sort(key=lambda c: c["score"])
    return candidatos


def _aplicar_candidato(gm, cand, ocupadas_grupo, carga_docente, ocupadas_docente):
    for bloque in cand["bloques"]:
        _reservar_slot(gm, cand["dia"], bloque, ocupadas_grupo, carga_docente, ocupadas_docente)


def _contar_asignadas_gm(grupo_id, gm_id, colegio_id):
    return db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo_id,
        GrupoMateria.activo == True,
        Clase.grupo_materia_id == gm_id,
    ).count()


def _construir_estado_plan(grupo, colegio_id, gms, grilla, clases_docentes_global):
    clases_activas = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo.id,
        GrupoMateria.activo == True,
    ).all()
    ocupadas_grupo = set()
    conteo_gm = {}
    dias_usados_por_gm = {}
    for c in clases_activas:
        dia = c.dia.value if hasattr(c.dia, "value") else str(c.dia)
        inicio_str = c.hora_inicio.strftime("%H:%M")
        ocupadas_grupo.add((dia, inicio_str))
        conteo_gm[c.grupo_materia_id] = conteo_gm.get(c.grupo_materia_id, 0) + 1
        dias_usados_por_gm.setdefault(c.grupo_materia_id, set()).add(dia)
    ocupadas_docente = set()
    carga_docente = {}
    for c in clases_docentes_global:
        dia = c.dia.value if hasattr(c.dia, "value") else str(c.dia)
        inicio_str = c.hora_inicio.strftime("%H:%M")
        if c.docente_id:
            ocupadas_docente.add((c.docente_id, dia, inicio_str))
            carga_docente[c.docente_id] = carga_docente.get(c.docente_id, 0) + 1
    pendientes = []
    for gm in gms:
        ok, err = validar_grupo_materia_para_celda(gm, grupo.id)
        if not ok:
            continue
        asignadas = conteo_gm.get(gm.id, 0)
        objetivo = int(gm.horas_semanales or 0)
        faltan = max(objetivo - asignadas, 0)
        if faltan <= 0:
            continue
        pendientes.append({
            "gm": gm,
            "objetivo": objetivo,
            "asignadas": asignadas,
            "pendientes": faltan,
            "dias_usados": set(dias_usados_por_gm.get(gm.id, set())),
            "dia_doble": set(),
        })
    pares = _pares_dobles_consecutivos(grilla)
    for p in pendientes:
        gm_id = p["gm"].id
        gm_clases = [c for c in clases_activas if c.grupo_materia_id == gm_id]
        por_dia = {}
        for c in gm_clases:
            dia = c.dia.value if hasattr(c.dia, "value") else str(c.dia)
            por_dia.setdefault(dia, set()).add(c.hora_inicio.strftime("%H:%M"))
        for dia, horas in por_dia.items():
            for ia, ib in pares:
                a, b = grilla[ia]["inicio_str"], grilla[ib]["inicio_str"]
                if a in horas and b in horas:
                    p["dia_doble"].add(dia)
    return pendientes, ocupadas_grupo, ocupadas_docente, carga_docente


def _planificar_faltantes(pendientes, grilla, pares, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id):
    creaciones = []
    pendientes = [dict(p, dias_usados=set(p["dias_usados"]), dia_doble=set(p["dia_doble"])) for p in pendientes]
    pendientes = _ordenar_gms(pendientes, carga_docente)
    for p in pendientes:
        gm = p["gm"]
        if p["pendientes"] < 2 or p["dia_doble"]:
            continue
        candidatos = _candidatos_dobles(gm, grilla, pares, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id, p["dias_usados"], p["dia_doble"])
        if not candidatos:
            continue
        cand = candidatos[0]
        _aplicar_candidato(gm, cand, ocupadas_grupo, carga_docente, ocupadas_docente)
        for bloque in cand["bloques"]:
            creaciones.append((gm, cand["dia"], bloque))
        p["pendientes"] -= 2
        p["dias_usados"].add(cand["dia"])
        p["dia_doble"].add(cand["dia"])
    pendientes = _ordenar_gms([p for p in pendientes if p["pendientes"] > 0], carga_docente)
    progreso = True
    while progreso:
        progreso = False
        pendientes = _ordenar_gms([p for p in pendientes if p["pendientes"] > 0], carga_docente)
        for p in pendientes:
            if p["pendientes"] <= 0:
                continue
            gm = p["gm"]
            dia_doble = next(iter(p["dia_doble"]), None)
            candidatos = _candidatos_simples(gm, grilla, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo_id, p["dias_usados"], dia_doble_materia=dia_doble, evitar_dia_doble=True)
            candidatos_fuera_doble = [c for c in candidatos if not (dia_doble and c["dia"] == dia_doble)]
            elegido = candidatos_fuera_doble[0] if candidatos_fuera_doble else (candidatos[0] if candidatos else None)
            if not elegido:
                continue
            _aplicar_candidato(gm, elegido, ocupadas_grupo, carga_docente, ocupadas_docente)
            for bloque in elegido["bloques"]:
                creaciones.append((gm, elegido["dia"], bloque))
            p["pendientes"] -= 1
            p["dias_usados"].add(elegido["dia"])
            progreso = True
            break
    return creaciones


def _aplicar_creaciones_seguro(grupo, colegio_id, creaciones, resultado):
    creadas_ahora = []
    for gm, dia, bloque in creaciones:
        try:
            existente = clase_activa_grupo_celda(grupo.id, dia, bloque["inicio"], colegio_id=colegio_id)
            if existente:
                resultado.omitidas += 1
                continue
            cruce = buscar_cruce_docente(colegio_id, gm.docente_id, dia, bloque["inicio"], grupo.id, hora_fin=bloque["fin"])
            if cruce:
                g_cruce = cruce.grupo_materia.grupo if cruce.grupo_materia and cruce.grupo_materia.grupo else None
                donde = f"{g_cruce.grado}{g_cruce.nombre}" if g_cruce else "otro grupo"
                resultado.conflictos.append(f"{gm.materia.nombre} {dia} {bloque['inicio_str']}-{bloque['fin_str']}: cruce de horario con {donde}.")
                continue
            carga_actual = contar_bloques_docente_activos(gm.docente_id, colegio_id=colegio_id)
            if carga_actual >= LIMITE_HORAS_DOCENTE_SEMANAL:
                resultado.conflictos.append(f"{gm.materia.nombre} {dia} {bloque['inicio_str']}-{bloque['fin_str']}: docente en límite 22h.")
                continue
            with db.session.begin_nested():
                obj = Clase(
                    colegio_id=colegio_id,
                    grupo_materia_id=gm.id,
                    docente_id=gm.docente_id,
                    dia=DiaSemana(dia),
                    hora_inicio=bloque["inicio"],
                    hora_fin=bloque["fin"],
                    activo=True,
                )
                db.session.add(obj)
                db.session.flush()
                creadas_ahora.append(obj.id)
            resultado.creadas += 1
            resultado.asignaciones.append(f"{gm.materia.nombre} {dia} {bloque['inicio_str']}-{bloque['fin_str']}")
        except Exception as e:
            db.session.rollback()
            msg = str(getattr(e, "orig", e))
            if "horario_unico" in msg or "UniqueViolation" in msg or "llave duplicada" in msg:
                resultado.conflictos.append(f"{gm.materia.nombre} {dia} {bloque['inicio_str']}-{bloque['fin_str']}: el docente ya tiene un horario ocupado en esa franja.")
            else:
                resultado.conflictos.append(f"{gm.materia.nombre} {dia} {bloque['inicio_str']}-{bloque['fin_str']}: no se pudo asignar por conflicto de horario.")
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        resultado.conflictos.append("No se pudo confirmar el auto-completado del grupo por un conflicto de horario.")
        creadas_ahora = []
    return creadas_ahora


def _calcular_reporte_grupo(grupo, colegio_id, gms, clases_huerfanas_count=0):
    pendientes_info = []
    docentes_info_map = {}
    faltantes_total = 0
    grilla, _ = _construir_grilla(grupo)
    celdas_validas = {(d, b['inicio_str']) for d in DIAS_ORDEN for b in grilla}

    clases_grupo_activas = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo.id,
        GrupoMateria.activo == True,
    ).all()

    # Ocupación docente global real (todas las clases activas del colegio)
    clases_docentes_global = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(Clase.colegio_id == colegio_id, Clase.activo == True).all()
    carga_doc_global = {}
    ocupacion_doc_global = {}
    for c in clases_docentes_global:
        if not c.docente_id:
            continue
        dia = c.dia.value if hasattr(c.dia, 'value') else str(c.dia)
        h = c.hora_inicio.strftime('%H:%M')
        carga_doc_global[c.docente_id] = carga_doc_global.get(c.docente_id, 0) + 1
        ocupacion_doc_global.setdefault(c.docente_id, set()).add((dia, h))

    for gm in gms:
        ok, _ = validar_grupo_materia_para_celda(gm, grupo.id)
        if not ok:
            continue
        objetivo = int(gm.horas_semanales or 0)
        clases_gm = [c for c in clases_grupo_activas if c.grupo_materia_id == gm.id]
        asignadas = len(clases_gm)
        faltan = max(objetivo - asignadas, 0)
        carga_doc = carga_doc_global.get(gm.docente_id, 0)
        doc_nombre = gm.docente.nombre if gm.docente else 'Sin docente'
        d = docentes_info_map.setdefault(gm.docente_id, {
            'docente_id': gm.docente_id,
            'docente': doc_nombre,
            'carga_actual': carga_doc,
            'limite': LIMITE_HORAS_DOCENTE_SEMANAL,
            'horas_pendientes_grupo': 0,
            'materias_pendientes': [],
            'causa': None,
        })
        d['carga_actual'] = carga_doc

        if faltan > 0:
            faltantes_total += faltan
            ocupadas_doc = ocupacion_doc_global.get(gm.docente_id, set())
            # celdas del grupo no ocupadas por clases activas válidas del grupo
            celdas_grupo_ocupadas = {(c.dia.value if hasattr(c.dia, 'value') else str(c.dia), c.hora_inicio.strftime('%H:%M')) for c in clases_grupo_activas}
            libres = [cel for cel in celdas_validas if cel not in celdas_grupo_ocupadas]
            libres_sin_cruce = [cel for cel in libres if cel not in ocupadas_doc]
            if carga_doc >= LIMITE_HORAS_DOCENTE_SEMANAL:
                causa = 'tope 22h del docente'
            elif not libres_sin_cruce and libres:
                causa = 'cruce de horario del docente'
            elif not libres:
                causa = 'sin celdas disponibles en el grupo'
            else:
                causa = 'sin slot factible'
            pendientes_info.append({
                'materia': gm.materia.nombre if gm.materia else str(gm.materia_id),
                'docente': doc_nombre,
                'docente_id': gm.docente_id,
                'horas_carga': objetivo,
                'horas_ubicadas': asignadas,
                'faltan': faltan,
                'carga_docente': carga_doc,
                'limite_docente': LIMITE_HORAS_DOCENTE_SEMANAL,
                'causa': causa,
            })
            d['horas_pendientes_grupo'] += faltan
            d['materias_pendientes'].append(gm.materia.nombre if gm.materia else str(gm.materia_id))
            if d['causa'] != 'tope 22h del docente':
                d['causa'] = causa if d['causa'] is None or causa == 'tope 22h del docente' else d['causa']
            if causa == 'tope 22h del docente':
                d['causa'] = causa

    docentes_pendientes = [v for v in docentes_info_map.values() if v['horas_pendientes_grupo'] > 0]
    docentes_pendientes.sort(key=lambda x: (-x['horas_pendientes_grupo'], -x['carga_actual'], x['docente'] or ''))
    return {
        'faltantes_total': faltantes_total,
        'horas_faltantes': pendientes_info,
        'docentes_pendientes': docentes_pendientes,
        'clases_huerfanas': clases_huerfanas_count,
    }


def _dedupe(seq):
    seen=set(); out=[]
    for x in seq:
        if x not in seen:
            seen.add(x); out.append(x)
    return out


def auto_completar_horario_grupo(grupo_id, colegio_id, modo="completar", permitir_reacomodo=False):
    """Completa faltantes; opcionalmente reacomoda bloques existentes del grupo (acción explícita).

    - No destructivo por defecto: no mueve clases existentes.
    - permitir_reacomodo=True (Redistribuir/sincronizar): reevalúa clases activas de GMs activas del grupo,
      solo aplica si mejora faltantes_total; si no mejora o hay error, rollback limpio.
    """
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=colegio_id).first()
    if not grupo:
        return ResultadoAutoHorario(grupo_id=grupo_id, grupo_nombre=str(grupo_id), conflictos=["Grupo no encontrado."])

    resultado = ResultadoAutoHorario(grupo_id=grupo.id, grupo_nombre=f"{grupo.grado}{grupo.nombre}")
    if modo != "completar":
        resultado.conflictos.append("Modo no soportado; solo 'completar'.")
        return resultado

    grilla, fallback = _construir_grilla(grupo)
    if fallback:
        resultado.advertencias.append("Jornada sin bloques de clase configurados; se usó grilla fallback determinista.")
    if not grilla:
        resultado.conflictos.append("No hay grilla horaria disponible.")
        return resultado
    pares = _pares_dobles_consecutivos(grilla)
    gms = GrupoMateria.query.filter_by(grupo_id=grupo.id, activo=True).all()

    clases_huerfanas = db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
        Clase.colegio_id == colegio_id, Clase.activo == True, GrupoMateria.grupo_id == grupo.id, GrupoMateria.activo == False
    ).count()
    if clases_huerfanas:
        resultado.advertencias.append(f"{clases_huerfanas} clase(s) activa(s) pertenecen a asignaciones inactivas y ocupan cupo/celdas. Use 'Redistribuir/sincronizar ahora'.")
        resultado.meta['clases_huerfanas'] = clases_huerfanas

    # Paso 1: completar faltantes sin mover nada existente
    clases_docentes_global = db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
        Clase.colegio_id == colegio_id, Clase.activo == True
    ).all()
    pendientes, ocupadas_grupo, ocupadas_docente, carga_docente = _construir_estado_plan(grupo, colegio_id, gms, grilla, clases_docentes_global)
    creaciones = _planificar_faltantes(pendientes, grilla, pares, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo.id)
    _aplicar_creaciones_seguro(grupo, colegio_id, creaciones, resultado)

    # Paso 2: reacomodo iterativo solo en acción explícita (Redistribuir/sincronizar).
    if permitir_reacomodo:
        for _ in range(2):
            reporte_tmp = _calcular_reporte_grupo(grupo, colegio_id, gms, clases_huerfanas)
            if reporte_tmp['faltantes_total'] <= 0:
                break
            auto_clases = db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
                Clase.colegio_id == colegio_id, Clase.activo == True, GrupoMateria.grupo_id == grupo.id, GrupoMateria.activo == True
            ).order_by(Clase.id.asc()).all()
            if not auto_clases:
                break
            snapshot_ids = [c.id for c in auto_clases]
            try:
                with db.session.begin_nested():
                    for c in auto_clases:
                        c.activo = False
                    db.session.flush()
                    clases_docentes_global = db.session.query(Clase).join(GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id).filter(
                        Clase.colegio_id == colegio_id, Clase.activo == True
                    ).all()
                    pendientes, ocupadas_grupo, ocupadas_docente, carga_docente = _construir_estado_plan(grupo, colegio_id, gms, grilla, clases_docentes_global)
                    plan = _planificar_faltantes(pendientes, grilla, pares, ocupadas_grupo, carga_docente, ocupadas_docente, colegio_id, grupo.id)
                    for gm, dia, bloque in plan:
                        existente = clase_activa_grupo_celda(grupo.id, dia, bloque["inicio"], colegio_id=colegio_id)
                        if existente:
                            continue
                        cruce = buscar_cruce_docente(colegio_id, gm.docente_id, dia, bloque["inicio"], grupo.id, hora_fin=bloque["fin"])
                        if cruce or contar_bloques_docente_activos(gm.docente_id, colegio_id=colegio_id) >= LIMITE_HORAS_DOCENTE_SEMANAL:
                            continue
                        db.session.add(Clase(colegio_id=colegio_id, grupo_materia_id=gm.id, docente_id=gm.docente_id,
                                             dia=DiaSemana(dia), hora_inicio=bloque["inicio"], hora_fin=bloque["fin"], activo=True))
                        db.session.flush()
                    reporte_nuevo = _calcular_reporte_grupo(grupo, colegio_id, gms, clases_huerfanas)
                    if reporte_nuevo['faltantes_total'] >= reporte_tmp['faltantes_total']:
                        raise RuntimeError('no mejora')
                db.session.commit()
            except RuntimeError:
                db.session.rollback()  # rollback savepoint already by context? ensure clean
                # restore original active state only if savepoint didn't fully rollback session objects
                try:
                    db.session.query(Clase).filter(Clase.id.in_(snapshot_ids)).update({Clase.activo: True}, synchronize_session=False)
                    db.session.commit()
                except Exception:
                    db.session.rollback()
            except Exception:
                db.session.rollback()
                try:
                    db.session.query(Clase).filter(Clase.id.in_(snapshot_ids)).update({Clase.activo: True}, synchronize_session=False)
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                break

    reporte = _calcular_reporte_grupo(grupo, colegio_id, gms, clases_huerfanas)
    resultado.meta['horas_faltantes'] = reporte['horas_faltantes']
    resultado.meta['docentes_pendientes'] = reporte['docentes_pendientes']
    resultado.meta['faltantes_total'] = reporte['faltantes_total']
    resultado.meta['clases_huerfanas'] = clases_huerfanas
    # conflictos limpios basados en reporte
    resultado.conflictos = [
        f"{p['materia']}: faltan {p['faltan']}h ({p['causa']}, {p['docente']} {p['carga_docente']}/{p['limite_docente']}h)"
        for p in reporte['horas_faltantes']
    ]
    resultado.advertencias = [a for a in resultado.advertencias if 'se intentarán horas simples' not in a]
    resultado.advertencias = _dedupe(resultado.advertencias)
    resultado.conflictos = _dedupe(resultado.conflictos)
    return resultado


def auto_completar_horarios_grupos(grupo_ids, colegio_id, modo="completar"):
    resultados = []
    for gid in grupo_ids:
        try:
            resultados.append(auto_completar_horario_grupo(gid, colegio_id, modo=modo))
        except Exception as e:
            db.session.rollback()
            resultados.append(ResultadoAutoHorario(grupo_id=gid, grupo_nombre=str(gid), conflictos=[f"Error inesperado: {str(e)}"]))
    return resultados


def limpiar_clases_huerfanas_grupo(grupo_id, colegio_id):
    """Desactiva clases activas cuyo GrupoMateria está inactivo en el grupo. No toca clases válidas."""
    clases = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        Clase.colegio_id == colegio_id,
        Clase.activo == True,
        GrupoMateria.grupo_id == grupo_id,
        GrupoMateria.activo == False,
    ).all()
    ids = []
    for c in clases:
        c.activo = False
        ids.append(c.id)
    if ids:
        db.session.commit()
    return len(ids), ids


def redistribuir_horario_grupo(grupo_id, colegio_id):
    """Acción directa: libera clases de GMs inactivas y reporta contraste real (sin reacomodo destructivo)."""
    grupo = Grupo.query.filter_by(id=grupo_id, colegio_id=colegio_id).first()
    if not grupo:
        return {'ok': False, 'error': 'Grupo no encontrado.'}
    liberadas, _ids = limpiar_clases_huerfanas_grupo(grupo_id, colegio_id)
    # No reacomodar bloques existentes: respetar distribución del administrador.
    from app.services.horario_validacion_service import contraste_horario_vs_carga
    contraste = contraste_horario_vs_carga(grupo, colegio_id)
    return {
        'ok': True,
        'grupo_id': grupo.id,
        'grupo_nombre': f"{grupo.grado}{grupo.nombre}",
        'creadas': 0,
        'liberadas_huerfanas': liberadas,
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
