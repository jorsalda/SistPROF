from __future__ import annotations

from datetime import datetime

from flask import request

from app.extensions import db


def _get_ip() -> str | None:
    try:
        forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return forwarded or (request.remote_addr or None)
    except Exception:
        return None


def registrar_cambios_historial(
    *,
    tabla_origen: str,
    registro_id: int,
    usuario_id: int | None,
    cambios: list[dict],
    estudiante_id=None,
    materia_id=None,
    periodo_id=None,
    accion: str = "UPDATE",
) -> int:
    """Registra cambios por campo en historial_notas si la tabla existe.

    Usa SAVEPOINT por cambio para no romper la transacción principal si falla
    (ej. tabla historial_notas no existe en BD). No hace rollback de la sesión.
    """
    if not cambios:
        return 0

    try:
        from app.models.mallas_historial import HistorialNotas
    except Exception:
        return 0

    ip = _get_ip()
    ahora = datetime.utcnow()
    registrados = 0

    for cambio in cambios:
        campo = str(cambio.get("campo", "") or "campo")[:30]
        valor_anterior = cambio.get("antes")
        valor_nuevo = cambio.get("despues")
        if valor_anterior is not None and not isinstance(valor_anterior, str):
            valor_anterior = str(valor_anterior)
        if valor_nuevo is not None and not isinstance(valor_nuevo, str):
            valor_nuevo = str(valor_nuevo)

        try:
            nested = db.session.begin_nested()  # SAVEPOINT
            try:
                db.session.add(
                    HistorialNotas(
                        tabla_origen=str(tabla_origen),
                        registro_id=int(registro_id),
                        estudiante_id=estudiante_id,
                        materia_id=materia_id,
                        periodo_id=periodo_id,
                        campo=campo,
                        valor_anterior=valor_anterior,
                        valor_nuevo=valor_nuevo,
                        modificado_por=usuario_id,
                        ip_address=ip,
                        accion=str(accion or "UPDATE")[:10],
                        fecha_cambio=ahora,
                    )
                )
                db.session.flush()
                nested.commit()
                registrados += 1
            except Exception:
                # rollback SOLO del savepoint; no tocar la transacción principal
                try:
                    nested.rollback()
                except Exception:
                    pass
        except Exception:
            # no se pudo crear savepoint; no romper flujo principal
            continue

    return registrados
