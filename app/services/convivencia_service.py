from __future__ import annotations

from datetime import datetime, timedelta

from app.extensions import db
from app.models.alerta import Alerta
from app.models.citacion_acudiente import CitacionAcudiente
from app.models.configuracion_disciplinaria import ConfiguracionDisciplinaria
from app.models.configuracion_escalamiento import ConfiguracionEscalamiento
from app.models.coordinador import Coordinador
from app.models.estudiante import Estudiante
from app.models.estudiante_acudiente import EstudianteAcudiente
from app.models.novedad import Novedad, TipoGravedad, TipoNovedad
from app.models.usuario import Usuario


def _normalizar_estado(estado: str | None) -> str:
    return (estado or "PENDIENTE").strip().upper() or "PENDIENTE"


def _obtener_config_disciplina(colegio_id: int) -> ConfiguracionDisciplinaria:
    config = ConfiguracionDisciplinaria.query.filter_by(colegio_id=colegio_id).first()
    if not config:
        config = ConfiguracionDisciplinaria(
            colegio_id=colegio_id,
            dias_prescripcion=30,
            max_tipo1=3,
            max_tipo2=3,
            citar_conversion_tipo1_tipo2=False,
            citar_tipo2=False,
            citar_tipo3=False,
            max_llegadas_tarde=3,
            citar_llegada_tarde_umbral=False,
            citar_cada_llegada_tarde=False,
        )
        db.session.add(config)
        db.session.flush()
    return config


def _obtener_regla_escalamiento(colegio_id: int, tipo_origen: str) -> ConfiguracionEscalamiento | None:
    return ConfiguracionEscalamiento.query.filter_by(
        colegio_id=colegio_id,
        tipo_origen=tipo_origen,
    ).first()


def _fecha_novedad(novedad: Novedad):
    fecha = getattr(novedad, "fecha", None)
    if fecha is None:
        return datetime.utcnow().date()
    # soporta date o datetime
    return fecha.date() if hasattr(fecha, "date") and not isinstance(fecha, type(datetime.utcnow().date())) else fecha


def _contar_novedades_vigentes(estudiante_id: int, gravedad: TipoGravedad, fecha_ref, dias_prescripcion: int | None) -> int:
    q = Novedad.query.filter_by(estudiante_id=estudiante_id, gravedad=gravedad)
    # Excluir anuladas de conteos disciplinarios (si el campo existe en modelo/BD)
    if hasattr(Novedad, 'anulada'):
        q = q.filter(db.or_(Novedad.anulada.is_(False), Novedad.anulada.is_(None)))
    if dias_prescripcion and dias_prescripcion > 0:
        limite = fecha_ref - timedelta(days=int(dias_prescripcion))
        q = q.filter(Novedad.fecha >= limite)
    return q.count()


def _contar_llegadas_tarde_vigentes(estudiante_id: int, fecha_ref, dias_prescripcion: int | None) -> int:
    q = Novedad.query.filter_by(estudiante_id=estudiante_id, tipo_novedad=TipoNovedad.LLEGADA_TARDE)
    if hasattr(Novedad, 'anulada'):
        q = q.filter(db.or_(Novedad.anulada.is_(False), Novedad.anulada.is_(None)))
    if dias_prescripcion and dias_prescripcion > 0:
        limite = fecha_ref - timedelta(days=int(dias_prescripcion))
        q = q.filter(Novedad.fecha >= limite)
    return q.count()


def _resolver_acudiente_id(estudiante: Estudiante) -> int | None:
    if estudiante.acudiente_principal_id:
        return estudiante.acudiente_principal_id
    vinculo = EstudianteAcudiente.query.filter_by(estudiante_id=estudiante.id).order_by(EstudianteAcudiente.id.asc()).first()
    return vinculo.acudiente_id if vinculo else None


def _resolver_destinatarios_superior_inmediato(actor: Usuario, estudiante: Estudiante) -> list[tuple[int, str, int | None]]:
    """Retorna lista de (usuario_id, rol, sede_id) para la alerta."""
    rol_actor = (actor.rol or "").strip().lower()
    sede_id = estudiante.sede_id

    if rol_actor == "docente":
        # Coordinador(es) de la sede del estudiante (o sesión/colegio fallback por sede del estudiante)
        if not sede_id:
            return []
        coordinadores = Coordinador.query.filter_by(
            colegio_id=estudiante.colegio_id,
            sede_id=sede_id,
        ).all()
        return [(c.usuario_id, "coordinador", c.sede_id) for c in coordinadores if c.usuario_id]

    if rol_actor == "coordinador":
        admins = Usuario.query.filter_by(
            colegio_id=estudiante.colegio_id,
            rol="admin_colegio",
            is_active=True,
        ).all()
        # admin_colegio es por colegio (sin sede obligatoria)
        return [(u.id, "admin_colegio", None) for u in admins]

    # fallback seguro: ningún destinatario automático
    return []


def _existe_citacion_para_novedad(novedad_id: int, tipo_origen: str):
    """Retorna la citación existente (más reciente) para evitar duplicados por misma novedad/tipo.
    Importante: no usar supuestos de unicidad por estudiante+tipo_origen (pueden existir varias TIPO_3).
    """
    return CitacionAcudiente.query.filter_by(
        novedad_id=novedad_id,
        tipo_origen=tipo_origen,
    ).order_by(CitacionAcudiente.id.desc()).first()


def _existe_alerta_citacion(novedad_id: int, destinatario_usuario_id: int, tipo: str) -> bool:
    return db.session.query(Alerta.id).filter_by(
        novedad_id=novedad_id,
        destinatario_usuario_id=destinatario_usuario_id,
        tipo=tipo,
    ).first() is not None


def _crear_alerta_impresion_citacion(citacion: CitacionAcudiente, estudiante: Estudiante):
    """Crea alerta de impresión de citación (idempotente por citación pendiente)."""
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


def _crear_citacion_y_alerta_superior(
    *,
    estudiante: Estudiante,
    novedad: Novedad,
    actor: Usuario,
    tipo_origen: str,
    motivo: str,
) -> dict:
    resultado = {"citacion_creada": False, "alertas_creadas": 0, "motivo_no_citacion": None, "citacion_id": None}

    existente = _existe_citacion_para_novedad(novedad.id, tipo_origen)
    if existente:
        resultado["motivo_no_citacion"] = "duplicada"
        resultado["citacion_id"] = getattr(existente, "id", None)
        return resultado

    acudiente_id = _resolver_acudiente_id(estudiante)
    if not acudiente_id:
        resultado["motivo_no_citacion"] = "sin_acudiente"
        return resultado

    citacion = CitacionAcudiente(
        motivo=motivo,
        fecha_citacion=datetime.utcnow(),
        # BORRADOR: requiere revisión/edición antes de despachar/notificar.
        # Evita envío prematuro por el worker (que procesa PENDIENTE).
        estado="BORRADOR",
        estudiante_id=estudiante.id,
        acudiente_id=acudiente_id,
        novedad_id=novedad.id,
        tipo_origen=tipo_origen,
        registrado_por=actor.id,
    )
    db.session.add(citacion)
    db.session.flush()
    resultado["citacion_creada"] = True
    resultado["citacion_id"] = citacion.id

    # Alerta para cola de impresión (Secretaría/Admin/Coordinador) al generarse la citación.
    try:
        _crear_alerta_impresion_citacion(citacion, estudiante)
    except Exception:
        # No bloquear la creación de la citación por la alerta de impresión.
        pass

    destinatarios = _resolver_destinatarios_superior_inmediato(actor, estudiante)
    tipo_alerta = f"CITACION_{tipo_origen}"
    descripcion_alerta = (
        f"Citación generada ({tipo_origen}) para {estudiante.apellido}, {estudiante.nombre}. "
        f"Novedad #{novedad.id}. Motivo: {motivo[:180]}"
    )

    for usuario_id, rol_destino, sede_id in destinatarios:
        if _existe_alerta_citacion(novedad.id, usuario_id, tipo_alerta):
            continue
        db.session.add(Alerta(
            estudiante_id=estudiante.id,
            tipo=tipo_alerta,
            descripcion=descripcion_alerta,
            activa=True,
            atendida=False,
            destinatario_usuario_id=usuario_id,
            destinatario_rol=rol_destino,
            sede_id=sede_id,
            citacion_id=citacion.id,
            novedad_id=novedad.id,
        ))
        resultado["alertas_creadas"] += 1

    # Fallback: si no hay destinatarios resolubles, dejar alerta por rol/colegio-sede para no perder el evento
    if not destinatarios:
        rol_actor = (actor.rol or "").strip().lower()
        rol_destino = "coordinador" if rol_actor == "docente" else ("admin_colegio" if rol_actor == "coordinador" else None)
        if rol_destino:
            ya = db.session.query(Alerta.id).filter_by(
                novedad_id=novedad.id,
                tipo=tipo_alerta,
                destinatario_usuario_id=None,
                destinatario_rol=rol_destino,
            ).first()
            if not ya:
                db.session.add(Alerta(
                    estudiante_id=estudiante.id,
                    tipo=tipo_alerta,
                    descripcion=descripcion_alerta + " (sin destinatario específico resuelto)",
                    activa=True,
                    atendida=False,
                    destinatario_usuario_id=None,
                    destinatario_rol=rol_destino,
                    sede_id=estudiante.sede_id if rol_destino == "coordinador" else None,
                    citacion_id=citacion.id,
                    novedad_id=novedad.id,
                ))
                resultado["alertas_creadas"] += 1

    return resultado


def procesar_convivencia_por_novedad(*, novedad: Novedad, actor: Usuario) -> dict:
    """
    Evalúa config disciplinaria/escalamiento y genera citación+alerta al superior inmediato.
    Debe llamarse dentro de una transacción activa (antes o junto al commit del caller).
    Idempotente por (novedad_id, tipo_origen).
    """
    resumen = {"citaciones_creadas": 0, "alertas_creadas": 0, "eventos": [], "citacion_ids": []}
    estudiante = Estudiante.query.get(novedad.estudiante_id)
    if not estudiante:
        return resumen

    config = _obtener_config_disciplina(estudiante.colegio_id)
    fecha_ref = _fecha_novedad(novedad)
    gravedad = novedad.gravedad

    # Tipo 3: citación inmediata si está habilitado
    if gravedad == TipoGravedad.TIPO_3 and bool(getattr(config, "citar_tipo3", False)):
        r = _crear_citacion_y_alerta_superior(
            estudiante=estudiante,
            novedad=novedad,
            actor=actor,
            tipo_origen="TIPO_3",
            motivo=f"Citación automática por falta Tipo 3 (novedad #{novedad.id}).",
        )
        resumen["eventos"].append({"tipo_origen": "TIPO_3", **r})
        if r.get("citacion_id"):
            resumen["citacion_ids"].append(r["citacion_id"])
        resumen["citaciones_creadas"] += 1 if r.get("citacion_creada") else 0
        resumen["alertas_creadas"] += r.get("alertas_creadas", 0)

    # Tipo 2: citación directa si está habilitado
    if gravedad == TipoGravedad.TIPO_2 and bool(getattr(config, "citar_tipo2", False)):
        r = _crear_citacion_y_alerta_superior(
            estudiante=estudiante,
            novedad=novedad,
            actor=actor,
            tipo_origen="TIPO_2",
            motivo=f"Citación automática por registro de falta Tipo 2 (novedad #{novedad.id}).",
        )
        resumen["eventos"].append({"tipo_origen": "TIPO_2", **r})
        if r.get("citacion_id"):
            resumen["citacion_ids"].append(r["citacion_id"])
        resumen["citaciones_creadas"] += 1 if r.get("citacion_creada") else 0
        resumen["alertas_creadas"] += r.get("alertas_creadas", 0)

    # Tipo 1: evaluar conversión/acumulación hacia Tipo 2
    if gravedad == TipoGravedad.TIPO_1:
        regla = _obtener_regla_escalamiento(estudiante.colegio_id, "Tipo 1")
        umbral = None
        generar_por_regla = False
        destino = None
        if regla:
            umbral = regla.cantidad
            destino = (regla.tipo_destino or "").strip()
            generar_por_regla = bool(regla.generar_citacion) and destino.lower() == "tipo 2"
        if umbral is None:
            umbral = getattr(config, "max_tipo1", None) or 3

        total_tipo1 = _contar_novedades_vigentes(
            estudiante_id=estudiante.id,
            gravedad=TipoGravedad.TIPO_1,
            fecha_ref=fecha_ref,
            dias_prescripcion=getattr(config, "dias_prescripcion", 30),
        )
        debe_citar = bool(getattr(config, "citar_conversion_tipo1_tipo2", False)) or generar_por_regla
        if debe_citar and umbral and total_tipo1 > 0 and (total_tipo1 % int(umbral) == 0):
            r = _crear_citacion_y_alerta_superior(
                estudiante=estudiante,
                novedad=novedad,
                actor=actor,
                tipo_origen="TIPO_1_A_TIPO_2",
                motivo=(
                    f"Citación automática por acumulación de {total_tipo1} faltas Tipo 1 "
                    f"(umbral {umbral}, prescripción {getattr(config, 'dias_prescripcion', 30)} días). "
                    f"Novedad #{novedad.id}."
                ),
            )
            resumen["eventos"].append({"tipo_origen": "TIPO_1_A_TIPO_2", "total_tipo1": total_tipo1, "umbral": umbral, **r})
            if r.get("citacion_id"):
                resumen["citacion_ids"].append(r["citacion_id"])
            resumen["citaciones_creadas"] += 1 if r.get("citacion_creada") else 0
            resumen["alertas_creadas"] += r.get("alertas_creadas", 0)

    # Llegada tarde: aplica por tipo de novedad (independiente de la gravedad)
    if getattr(novedad, "tipo_novedad", None) == TipoNovedad.LLEGADA_TARDE:
        max_llegadas = getattr(config, "max_llegadas_tarde", None) or 3
        total_llegadas = _contar_llegadas_tarde_vigentes(
            estudiante_id=estudiante.id,
            fecha_ref=fecha_ref,
            dias_prescripcion=getattr(config, "dias_prescripcion", 30),
        )

        if bool(getattr(config, "citar_cada_llegada_tarde", False)):
            r = _crear_citacion_y_alerta_superior(
                estudiante=estudiante,
                novedad=novedad,
                actor=actor,
                tipo_origen="LLEGADA_TARDE",
                motivo=(
                    f"Citación automática por llegada tarde (novedad #{novedad.id}). "
                    f"Total llegadas tarde vigentes: {total_llegadas} "
                    f"(prescripción {getattr(config, 'dias_prescripcion', 30)} días)."
                ),
            )
            resumen["eventos"].append({"tipo_origen": "LLEGADA_TARDE", "total_llegadas": total_llegadas, **r})
            if r.get("citacion_id"):
                resumen["citacion_ids"].append(r["citacion_id"])
            resumen["citaciones_creadas"] += 1 if r.get("citacion_creada") else 0
            resumen["alertas_creadas"] += r.get("alertas_creadas", 0)
        elif bool(getattr(config, "citar_llegada_tarde_umbral", False)) and max_llegadas and total_llegadas > 0 and (total_llegadas % int(max_llegadas) == 0):
            r = _crear_citacion_y_alerta_superior(
                estudiante=estudiante,
                novedad=novedad,
                actor=actor,
                tipo_origen="LLEGADA_TARDE_UMBRAL",
                motivo=(
                    f"Citación automática por acumulación de {total_llegadas} llegadas tarde "
                    f"(umbral {max_llegadas}, prescripción {getattr(config, 'dias_prescripcion', 30)} días). "
                    f"Novedad #{novedad.id}."
                ),
            )
            resumen["eventos"].append({"tipo_origen": "LLEGADA_TARDE_UMBRAL", "total_llegadas": total_llegadas, "umbral": max_llegadas, **r})
            if r.get("citacion_id"):
                resumen["citacion_ids"].append(r["citacion_id"])
            resumen["citaciones_creadas"] += 1 if r.get("citacion_creada") else 0
            resumen["alertas_creadas"] += r.get("alertas_creadas", 0)

    return resumen
