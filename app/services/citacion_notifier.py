from __future__ import annotations

from datetime import datetime
import base64
import os
from pathlib import Path

from flask import current_app, render_template

from app.extensions import db
from app.models.notification_log import NotificationLog
from app.services.notification_service import send_notification


def _fmt_dt(value):
    if not value:
        return "No definida"
    try:
        return value.strftime('%d/%m/%Y %H:%M')
    except Exception:
        return str(value)


def _email_acudiente(citacion, acudiente=None):
    acu = acudiente or getattr(citacion, 'acudiente', None)
    email = (getattr(acu, 'correo', None) or getattr(acu, 'email', None) or '').strip() if acu else ''
    return email or None


def _construir_html_citacion(*, citacion, colegio, estudiante, acudiente, payload: dict):
    nombre_est = payload.get('estudiante_nombre') or f"{getattr(estudiante,'apellido','')}, {getattr(estudiante,'nombre','')}".strip(', ')
    nombre_acu = payload.get('acudiente_nombre') or (
        f"{getattr(acudiente,'nombre','') or ''} {getattr(acudiente,'apellido','') or ''}".strip() if acudiente else 'Acudiente'
    )
    grado = payload.get('grado_nombre') or ''
    if not grado and getattr(estudiante, 'grupo_rel', None):
        grado = f"{estudiante.grupo_rel.grado}{estudiante.grupo_rel.nombre}".strip()
    fecha_cita = payload.get('fecha_cita') or _fmt_dt(getattr(citacion, 'fecha_citacion', None))
    descripcion = payload.get('descripcion') or (citacion.motivo or '')
    colegio_nombre = getattr(colegio, 'nombre', None) or 'Institución Educativa'

    return f"""
    <div style="font-family: Arial, sans-serif; max-width: 680px; margin: auto; color:#222;">
        <h2 style="color:#0d6efd; margin-bottom:8px;">📋 Citación Escolar</h2>
        <p>Estimado(a) <strong>{nombre_acu}</strong>,</p>
        <p>La institución <strong>{colegio_nombre}</strong> le informa que se ha registrado una citación.</p>
        <table style="width:100%; border-collapse:collapse; margin:16px 0;">
            <tr><td style="padding:6px 0; width:180px;"><strong>Estudiante:</strong></td><td style="padding:6px 0;">{nombre_est}</td></tr>
            <tr><td style="padding:6px 0;"><strong>Grado:</strong></td><td style="padding:6px 0;">{grado or 'No registrado'}</td></tr>
            <tr><td style="padding:6px 0;"><strong>Fecha/Hora de citación:</strong></td><td style="padding:6px 0;">{fecha_cita}</td></tr>
            <tr><td style="padding:6px 0;"><strong>Institución:</strong></td><td style="padding:6px 0;">{colegio_nombre}</td></tr>
        </table>
        <div style="margin:16px 0;">
            <p style="margin:0 0 6px 0;"><strong>Descripción / Motivo:</strong></p>
            <div style="white-space:pre-wrap; border:1px solid #e5e7eb; padding:12px; border-radius:6px; background:#fafafa;">{descripcion}</div>
        </div>
        <p style="margin-top:18px; color:#555; font-size:13px;">
            Por favor presentarse puntualmente o comunicarse con la institución para cualquier novedad.
        </p>
        <p style="color:#777; font-size:12px; margin-top:20px;">SistPROF - Gestión Escolar</p>
    </div>
    """


def _escudo_pdf_src(colegio):
    path = getattr(colegio, 'escudo_path', None) if colegio else None
    if not path:
        return None
    # URL pública (Supabase Storage) o ruta local legacy
    if str(path).startswith(("http://", "https://")):
        return path
    try:
        escudo_abs = os.path.join(current_app.static_folder, path)
        if os.path.exists(escudo_abs):
            return Path(escudo_abs).resolve().as_uri()
    except Exception:
        return None
    return None


def _generar_pdf_citacion_bytes(*, citacion, colegio, payload: dict):
    try:
        from weasyprint import HTML
        fecha_cita_raw = payload.get('fecha_cita_raw') or ''
        dia_citacion_fecha_raw = payload.get('dia_citacion_fecha_raw') or ''
        dia_citacion = payload.get('dia_citacion') or ''
        dia_citacion_fecha = ''
        dt = None
        for fmt, val in (('%Y-%m-%dT%H:%M', dia_citacion_fecha_raw), ('%Y-%m-%d', dia_citacion_fecha_raw), ('%Y-%m-%dT%H:%M', fecha_cita_raw)):
            if not val:
                continue
            try:
                dt = datetime.strptime(val, fmt)
                break
            except Exception:
                pass
        if dt:
            dias = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
            if not dia_citacion:
                dia_citacion = dias[dt.weekday()]
            dia_citacion_fecha = dt.strftime('%d/%m/%Y') if len(str(dia_citacion_fecha_raw)) == 10 else dt.strftime('%d/%m/%Y %H:%M')
        def _limpiar(v, n=120):
            t = ' '.join((v or '').replace('\r',' ').replace('\n',' ').split()).strip()
            if t.strip().lower() in {'nombre de quien cita', 'nombre quien cita', 'firma de quien cita'}:
                return ''
            return t[:n]

        quien_cita = _limpiar(payload.get('quien_cita_nombre'), 120)
        if not quien_cita:
            try:
                from app.routes.colegio_routes import _nombre_quien_cita
                quien_cita = _limpiar(_nombre_quien_cita(citacion), 120)
            except Exception:
                quien_cita = ''

        html_content = render_template(
            "pdf/citacion_pdf.html",
            colegio=colegio,
            codigo=payload.get('codigo') or 'GC-PC-F02',
            fecha_emision=payload.get('fecha_emision') or '',
            fecha_cita=payload.get('fecha_cita') or '',
            dia_citacion=dia_citacion,
            dia_citacion_fecha=dia_citacion_fecha,
            estudiante_nombre=_limpiar(payload.get('estudiante_nombre'), 180),
            grado_nombre=_limpiar(payload.get('grado_nombre'), 80),
            acudiente_nombre=_limpiar(payload.get('acudiente_nombre'), 180),
            descripcion=payload.get('descripcion') or '',
            firma_acudiente_nombre=_limpiar(payload.get('acudiente_nombre'), 180),
            firma_estudiante_nombre=_limpiar(payload.get('estudiante_nombre'), 180),
            firma_quien_cita_nombre=quien_cita,
            escudo_pdf_src=_escudo_pdf_src(colegio),
        )
        base_url = current_app.static_folder
        pdf = HTML(string=html_content, base_url=base_url).write_pdf()
        return pdf, None
    except Exception as e:
        return None, str(e)


def enviar_citacion_por_correo(*, citacion, colegio, estudiante, acudiente, payload: dict):
    """Envía correo de citación al acudiente. No lanza excepción al caller."""
    email = _email_acudiente(citacion, acudiente)
    asunto = f"Citación escolar - {getattr(estudiante,'nombre','')} {getattr(estudiante,'apellido','')}".strip()
    html = _construir_html_citacion(
        citacion=citacion,
        colegio=colegio,
        estudiante=estudiante,
        acudiente=acudiente,
        payload=payload or {},
    )

    if not email:
        # traza segura sin romper
        try:
            log = NotificationLog(
                tipo='citacion_acudiente',
                destinatario='SIN_CORREO',
                asunto=asunto,
                estado='omitido',
                citacion_id=getattr(citacion, 'id', None),
                payload_json={
                    'motivo': 'acudiente_sin_correo',
                    'acudiente_id': getattr(acudiente, 'id', None),
                    'estudiante_id': getattr(estudiante, 'id', None),
                },
                proveedor='resend',
                error_msg='Acudiente sin correo registrado',
                fecha_creacion=datetime.utcnow(),
                fecha_actualizacion=datetime.utcnow(),
            )
            db.session.add(log)
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {'success': False, 'skipped': True, 'error': 'Acudiente sin correo registrado', 'email': None}

    attachments = None
    pdf_bytes, pdf_error = _generar_pdf_citacion_bytes(citacion=citacion, colegio=colegio, payload=payload or {})
    if pdf_bytes:
        attachments = [{
            "filename": f"citacion_{getattr(citacion,'id','N')}.pdf",
            "content": list(pdf_bytes),  # resend SDK acepta lista de bytes
        }]
    # si falla PDF, se envía igual el correo con datos clave
    payload_json = {
        'citacion_id': getattr(citacion, 'id', None),
        'estudiante_id': getattr(estudiante, 'id', None),
        'acudiente_id': getattr(acudiente, 'id', None),
        'pdf_adjunto': bool(pdf_bytes),
        'pdf_error': pdf_error,
    }

    result = send_notification(
        tipo='citacion_acudiente',
        destinatario=email,
        asunto=asunto,
        html_content=html,
        citacion_id=getattr(citacion, 'id', None),
        payload_json=payload_json,
        attachments=attachments,
    )
    result['email'] = email
    result['pdf_error'] = pdf_error
    return result
