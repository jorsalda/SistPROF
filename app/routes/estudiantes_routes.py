# ==========================================================
# ESTUDIANTES ROUTES - SistPROF (CORREGIDO)
# ==========================================================

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, abort
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash
from sqlalchemy import or_
import secrets
from app.utils.permisos import requiere_permiso
from datetime import datetime

from app.extensions import db
from app.models.usuario import Usuario
from app.models.estudiante import Estudiante
from app.models.docente import Docente
from app.models.sede import Sede
from app.models.jornada import Jornada
from app.models.grupo import Grupo
from app.models.acudiente import Acudiente
from app.models.clase import Clase
from app.models.clase_estudiante import ClaseEstudiante
from app.models.grupo_materia import GrupoMateria
from app.models.examen import Examen, ProgramacionExamen
from app.models.resultado_examen import ResultadoExamen
from app.models.respuestas_examen_detalle import RespuestaExamenDetalle
from app.models.evaluacion_estudiante import EvaluacionEstudiante
from app.models.indicador_logro import IndicadorLogro
from app.models.CompetenciaEstudiante import CompetenciaEstudiante
from app.models.materia import Materia
from app.models.periodo_academico import PeriodoAcademico
from app.models.diagnostico_estudiante import DiagnosticoEstudiante
from app.models.nota_componente import NotaComponenteEstudiante
from app.models.novedad import Novedad
# ✅ CORRECCIÓN CRÍTICA: EL BLUEPRINT DEBE DEFINIRSE ANTES DE CUALQUIER RUTA
estudiante_bp = Blueprint(
    "estudiante",
    __name__,
    url_prefix="/estudiantes"
)


# ==========================================================
# DASHBOARD ESTUDIANTE
# ==========================================================
@estudiante_bp.route('/dashboard')
@login_required
def dashboard_estudiante():
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.resultado_examen import ResultadoExamen
    from app.models.diagnostico_estudiante import DiagnosticoEstudiante
    from datetime import datetime

    ultimos_resultados = ResultadoExamen.query.filter_by(
        estudiante_id=estudiante.id
    ).order_by(ResultadoExamen.fecha_finalizacion.desc()).limit(5).all()

    total_examenes = ResultadoExamen.query.filter_by(estudiante_id=estudiante.id).count()

    notas_validas = [r.nota_numerica for r in ultimos_resultados if r.nota_numerica is not None]
    promedio_general = round(sum(notas_validas) / len(notas_validas), 2) if notas_validas else '-'
    mejor_nota = max(notas_validas) if notas_validas else '-'

    # 👇 CONTAMOS LOS DIAGNÓSTICOS PARA MOSTRAR UN RESUMEN EN EL DASHBOARD
    total_diagnosticos = DiagnosticoEstudiante.query.filter_by(estudiante_id=estudiante.id).count()

    hoy = datetime.now()

    return render_template(
        'estudiantes/dashboard.html',
        estudiante=estudiante,
        total_examenes=total_examenes,
        promedio_general=promedio_general,
        mejor_nota=mejor_nota,
        ultimos_resultados=ultimos_resultados,
        total_diagnosticos=total_diagnosticos,  # 👈 ENVIAMOS EL CONTEO
        hoy=hoy
    )


# ==========================================================
# VER DETALLE DEL ESTUDIANTE (Solo para el estudiante logueado)
# ==========================================================
@estudiante_bp.route('/mi-detalle')
@login_required
def mi_detalle():
    """Vista de detalle exclusiva para el estudiante (ve su propia información)."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    asistencias_recientes = estudiante.asistencias[-10:] if hasattr(estudiante,
                                                                    "asistencias") and estudiante.asistencias else []
    novedades_recientes = estudiante.novedades[-10:] if hasattr(estudiante,
                                                                "novedades") and estudiante.novedades else []
    tiene_piar = estudiante.tiene_piar_activo()

    return render_template(
        "estudiantes/detalle.html",  # 👈 ESTO ES LO QUE DEBE APUNTAR A LA IMAGEN 2
        estudiante=estudiante,
        asistencias=asistencias_recientes,
        novedades=novedades_recientes,
        tiene_piar=tiene_piar
    )


@estudiante_bp.route('/mi-perfil')
@login_required
def mi_perfil():
    """Vista unificada del perfil del estudiante (datos, QR, asistencias, novedades)."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.diagnostico_estudiante import DiagnosticoEstudiante
    diagnosticos = DiagnosticoEstudiante.query.filter_by(estudiante_id=estudiante.id).all()

    # 👇 LÍNEAS DE DIAGNÓSTICO
    print(f"🔍 DIAGNÓSTICOS ENCONTRADOS: {len(diagnosticos)}")
    for d in diagnosticos:
        print(f"🔍 - {d.descripcion}")

    # Traemos asistencias y novedades para la vista unificada
    asistencias = estudiante.asistencias[-10:] if hasattr(estudiante, "asistencias") and estudiante.asistencias else []
    novedades = estudiante.novedades[-10:] if hasattr(estudiante, "novedades") and estudiante.novedades else []

    return render_template(
        'estudiantes/mi_perfil.html',
        estudiante=estudiante,
        diagnosticos=diagnosticos,
        asistencias=asistencias,
        novedades=novedades
    )


# ==========================================================
# MIS CALIFICACIONES POR COMPETENCIA E INDICADOR
# ==========================================================
@estudiante_bp.route('/mis-calificaciones')
@login_required
def mis_calificaciones():
    """Vista de calificaciones del estudiante con cálculo de definitiva 75/5/20 y datos completos."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    # Obtener solo el periodo activo del colegio
    periodo_activo = PeriodoAcademico.query.filter_by(
        colegio_id=estudiante.colegio_id,
        activo=True
    ).first()

    if not periodo_activo:
        flash('No hay un periodo académico activo.', 'warning')
        return render_template(
            'estudiantes/mis_calificaciones.html',
            estudiante=estudiante,
            calificaciones={}
        )

    # 1. Obtener TODAS las competencias del grupo del estudiante
    competencias = db.session.query(
        CompetenciaEstudiante, Materia
    ).join(
        Materia, CompetenciaEstudiante.materia_id == Materia.id
    ).filter(
        CompetenciaEstudiante.grupo_id == estudiante.grupo_id
    ).order_by(
        Materia.nombre,
        CompetenciaEstudiante.id
    ).all()

    # 2. Obtener las evaluaciones del estudiante para este periodo
    evaluaciones = EvaluacionEstudiante.query.filter_by(
        estudiante_id=estudiante.id,
        periodo_id=periodo_activo.id
    ).all()

    notas_por_indicador = {ev.indicador_id: ev for ev in evaluaciones}

    # 3. Obtener las notas de componentes (Auto y Examen) agrupadas por materia
    grupo_materias = GrupoMateria.query.filter_by(grupo_id=estudiante.grupo_id).all()
    gm_por_materia = {gm.materia_id: gm.id for gm in grupo_materias}

    notas_componentes = NotaComponenteEstudiante.query.filter(
        NotaComponenteEstudiante.estudiante_id == estudiante.id,
        NotaComponenteEstudiante.periodo_academico_id == periodo_activo.id
    ).all()

    componentes_por_materia = {}
    for nc in notas_componentes:
        mat_id = next((m_id for m_id, g_id in gm_por_materia.items() if g_id == nc.grupo_materia_id), None)
        if mat_id:
            if mat_id not in componentes_por_materia:
                componentes_por_materia[mat_id] = {}
            componentes_por_materia[mat_id][nc.tipo_componente] = float(nc.calificacion) if nc.calificacion else None

    # ESTRUCTURA LIMPIA
    calificaciones_por_periodo = {}

    for comp, mat in competencias:
        pn = periodo_activo.nombre
        mn = mat.nombre
        cc = comp.codigo
        cn = comp.nombre

        if pn not in calificaciones_por_periodo:
            calificaciones_por_periodo[pn] = {}

        if mn not in calificaciones_por_periodo[pn]:
            autoeval = componentes_por_materia.get(mat.id, {}).get('autoevaluacion')
            examen = componentes_por_materia.get(mat.id, {}).get('examen_final')

            calificaciones_por_periodo[pn][mn] = type('MateriaObj', (), {
                'materia_id': mat.id,
                'competencias': {},
                'definitiva': 0.0,
                'autoevaluacion': autoeval,
                'examen_final': examen
            })()

        if cc not in calificaciones_por_periodo[pn][mn].competencias:
            calificaciones_por_periodo[pn][mn].competencias[cc] = type('CompObj', (), {
                'nombre': cn,
                'porcentaje': float(comp.porcentaje) if comp.porcentaje else 0.0,
                'indicadores': [],
                'promedio': None,
                'nivel': '',
                'enunciado_nivel': '',
                'codigo_indicador': '' # ✅ NUEVO: Inicializar vacío
            })()

        # 4. Obtener los indicadores de esta competencia
        indicadores = IndicadorLogro.query.filter_by(
            competencia_materia_id=comp.id
        ).order_by(IndicadorLogro.orden).all()

        for ind in indicadores:
            ev = notas_por_indicador.get(ind.id)
            nota = float(ev.calificacion) if ev and ev.calificacion is not None else None

            calificaciones_por_periodo[pn][mn].competencias[cc].indicadores.append({
                'codigo': ind.codigo,
                'descripcion': ind.descripcion[:80] + '...' if len(ind.descripcion) > 80 else ind.descripcion,
                'nota': nota,
                'nivel_desempeño': ev.nivel_desempeño if ev else None,
                'observacion': ev.observacion if ev else None
            })

    # Calcular promedios, definitivas reales (75/5/20) y enunciados
    for periodo in calificaciones_por_periodo.values():
        for materia in periodo.values():
            aporte_competencias = 0.0

            for comp in materia.competencias.values():
                notas_validas = [i['nota'] for i in comp.indicadores if i['nota'] is not None]

                if notas_validas:
                    comp.promedio = max(notas_validas)
                    p = comp.promedio

                    # Asignar nivel cualitativo
                    if p >= 4.7:
                        comp.nivel = 'Superior'
                    elif p >= 4.0:
                        comp.nivel = 'Alto'
                    elif p >= 3.0:
                        comp.nivel = 'Básico'
                    else:
                        comp.nivel = 'Bajo'

                    # ✅ FIX: Buscar el indicador y guardar tanto la descripción como el código
                    enunciado_encontrado = ''
                    codigo_encontrado = ''
                    for ind_data in comp.indicadores:
                        if ind_data.get('nivel_desempeño') == comp.nivel and ind_data.get('descripcion'):
                            enunciado_encontrado = ind_data['descripcion']
                            codigo_encontrado = ind_data['codigo']
                            break

                    comp.enunciado_nivel = enunciado_encontrado
                    comp.codigo_indicador = codigo_encontrado

                    aporte_competencias += p * (comp.porcentaje / 100)
                else:
                    comp.promedio = None
                    comp.nivel = ''
                    comp.enunciado_nivel = ''
                    comp.codigo_indicador = ''

            # ✅ CÁLCULO FINAL DE DEFINITIVA (Fórmula 75 / 5 / 20)
            aporte_fijo = 0.0
            if materia.autoevaluacion is not None:
                aporte_fijo += materia.autoevaluacion * 0.05
            if materia.examen_final is not None:
                aporte_fijo += materia.examen_final * 0.20

            materia.definitiva = round(aporte_competencias + aporte_fijo, 2)

    return render_template(
        'estudiantes/mis_calificaciones.html',
        estudiante=estudiante,
        calificaciones=calificaciones_por_periodo
    )

# ==========================================================
# MI HORARIO
# ==========================================================
@estudiante_bp.route('/mi-horario')
@login_required
def mi_horario():
    """Vista del horario del grupo del estudiante."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    # Si no tiene grupo, no hay horario que mostrar
    if not estudiante.grupo_id:
        flash('No tienes un grupo académico asignado.', 'warning')
        return redirect(url_for('estudiante.dashboard_estudiante'))

    # Consultar clases del grupo del estudiante
    clases = db.session.query(Clase).join(
        GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
    ).filter(
        GrupoMateria.grupo_id == estudiante.grupo_id,
        Clase.colegio_id == estudiante.colegio_id,
        Clase.activo == True
    ).order_by(
        Clase.dia,
        Clase.hora_inicio
    ).all()

    # Agrupar por día
    dias_orden = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes']
    horario = {dia: [] for dia in dias_orden}

    for clase in clases:
        # clase.dia es un enum DiaSemana (ej. DiaSemana.LUNES)
        dia_valor = clase.dia.value if hasattr(clase.dia, 'value') else str(clase.dia)

        horario[dia_valor].append({
            'hora_inicio': clase.hora_inicio.strftime('%H:%M'),
            'hora_fin': clase.hora_fin.strftime('%H:%M'),
            'materia': clase.nombre_materia,
            'docente': clase.docente.nombre_completo if clase.docente else 'Sin asignar',
            'grupo': clase.nombre_grupo,
        })

    return render_template(
        'estudiantes/mi_horario.html',
        estudiante=estudiante,
        horario=horario
    )


# ==========================================================
# MI ASISTENCIA
# ==========================================================
@estudiante_bp.route('/mi-asistencia')
@login_required
def mi_asistencia():
    """Vista de asistencia del estudiante con consolidado y detalle."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.asistencia import Asistencia

    # Traer todas las asistencias del estudiante
    asistencias = Asistencia.query.filter_by(
        estudiante_id=estudiante.id
    ).order_by(Asistencia.fecha.desc()).all()

    # Consolidado
    total = len(asistencias)
    presentes = sum(1 for a in asistencias if a.estado == 'presente')
    tardes = sum(1 for a in asistencias if a.estado == 'tarde')
    ausentes = sum(1 for a in asistencias if a.estado == 'ausente')
    porcentaje = round((presentes / total) * 100, 1) if total > 0 else 0.0

    # Detalle: últimos 50
    detalle = asistencias[:50]

    return render_template(
        'estudiantes/mi_asistencia.html',
        estudiante=estudiante,
        total=total,
        presentes=presentes,
        tardes=tardes,
        ausentes=ausentes,
        porcentaje=porcentaje,
        detalle=detalle
    )


# ==========================================================
# MI OBSERVADOR
# ==========================================================
@estudiante_bp.route('/mi-observador', methods=['GET', 'POST'])
@login_required
def mi_observador():
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.novedad import Novedad
    from app.models.descargo_estudiante import DescargoEstudiante
    from app.extensions import db

    # --- Lógica POST (Guardar descargo) ---
    if request.method == 'POST':
        novedad_id = request.form.get('novedad_id', type=int)
        descripcion = request.form.get('descripcion', '').strip()
        compromisos_estudiante = request.form.get('compromisos_estudiante', '').strip()

        if novedad_id and descripcion and compromisos_estudiante:
            try:
                existe = DescargoEstudiante.query.filter_by(novedad_id=novedad_id).first()
                if existe:
                    flash('Ya has enviado un descargo para esta observación.', 'warning')
                else:
                    nuevo_descargo = DescargoEstudiante(
                        novedad_id=novedad_id,
                        estudiante_id=estudiante.id,
                        descripcion=descripcion,
                        compromisos_estudiante=compromisos_estudiante
                    )
                    db.session.add(nuevo_descargo)
                    db.session.commit()
                    flash('✅ Descargo y compromisos enviados correctamente.', 'success')
            except Exception as e:
                db.session.rollback()
                flash(f'Error al guardar el descargo: {str(e)}', 'danger')
        else:
            flash('Debes escribir tu versión y tus compromisos.', 'danger')

        # Redirigir a la misma novedad para que se actualice la vista
        return redirect(url_for('estudiante.mi_observador', novedad_id=novedad_id))

    # --- Lógica GET (Mostrar observaciones) ---

    # 1. Obtener todas las novedades del estudiante
    novedades_raw = Novedad.query.filter_by(
        estudiante_id=estudiante.id
    ).order_by(Novedad.fecha.desc(), Novedad.hora.desc()).all()

    # 2. Procesar las novedades para el panel derecho (lista)
    lista_novedades = []
    for nov in novedades_raw:
        # Lógica de parseo (la misma que tenías)
        informe = nov.informe
        situacion = informe
        version = ""
        acciones = ""
        articulo = ""
        cel = ""

        if "SITUACIÓN:" in informe:
            partes = informe.split("SITUACIÓN:")
            pre_situacion = partes[0]
            resto = partes[1]

            for linea in pre_situacion.split("\n"):
                if "CEL:" in linea: cel = linea.replace("CEL:", "").strip()
                if "ARTÍCULO MANUAL:" in linea: articulo = linea.replace("ARTÍCULO MANUAL:", "").strip()

            if "VERSIÓN DEL ESTUDIANTE:" in resto:
                sub_partes = resto.split("VERSIÓN DEL ESTUDIANTE:")
                situacion = sub_partes[0].strip()
                resto2 = sub_partes[1]

                if "ACCIONES PEDAGÓGICAS:" in resto2:
                    sub_partes2 = resto2.split("ACCIONES PEDAGÓGICAS:")
                    version = sub_partes2[0].strip()
                    acciones = sub_partes2[1].strip()
                else:
                    version = resto2.strip()
            else:
                situacion = resto.strip()

        lista_novedades.append({
            'obj': nov,
            'cel': cel,
            'articulo': articulo,
            'situacion': situacion,
            'version': version,
            'acciones': acciones
        })

    # 3. Determinar qué novedad mostrar en el formulario izquierdo
    novedad_id_seleccionada = request.args.get('novedad_id', type=int)
    novedad_actual = None

    if novedad_id_seleccionada:
        # Buscar la novedad seleccionada en la lista
        for item in lista_novedades:
            if item['obj'].id == novedad_id_seleccionada:
                novedad_actual = item
                break

    # Si no hay ninguna seleccionada, mostrar la primera (la más reciente)
    if not novedad_actual and lista_novedades:
        novedad_actual = lista_novedades[0]

    return render_template(
        'estudiantes/mi_observador.html',
        estudiante=estudiante,
        novedades=lista_novedades,
        novedad_actual=novedad_actual  # ✅ Enviamos solo una novedad para el formulario
    )

# ==========================================================
# MIS CITACIONES
# ==========================================================
@estudiante_bp.route('/mis-citaciones')
@login_required
def mis_citaciones():
    """Vista de citaciones del estudiante (solo lectura)."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.citacion_acudiente import CitacionAcudiente

    citaciones = CitacionAcudiente.query.filter_by(
        estudiante_id=estudiante.id
    ).order_by(
        CitacionAcudiente.fecha_citacion.desc().nullslast(),
        CitacionAcudiente.id.desc()
    ).all()

    return render_template(
        'estudiantes/mis_citaciones.html',
        estudiante=estudiante,
        citaciones=citaciones
    )


# ==========================================================
# MI PIAR
# ==========================================================
@estudiante_bp.route('/mi-piar')
@login_required
def mi_piar():
    """Vista del PIAR activo del estudiante."""
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    from app.models.piar import PIAR
    from app.extensions import db

    # 👇 USAMOS SQL DIRECTO PARA ASEGURAR QUE EL DATO LLEGUE
    piar_activo = db.session.execute(
        db.text("SELECT id FROM piar WHERE estudiante_id = :est_id AND activo = true LIMIT 1"),
        {"est_id": estudiante.id}
    ).scalar()

    piar_obj = None
    if piar_activo:
        piar_obj = PIAR.query.get(piar_activo)

    # 👇 PRINT DE DIAGNÓSTICO
    print(f"🔍 ESTUDIANTE: {estudiante.nombre} (ID: {estudiante.id})")
    print(f"🔍 PIAR OBJ: {piar_obj}")

    return render_template(
        'estudiantes/mi_piar.html',
        estudiante=estudiante,
        piar=piar_obj
    )


# =========================================================
# LISTAR ESTUDIANTES
# =========================================================
@estudiante_bp.route("/")
@login_required
@requiere_permiso('secretaria.ver_estudiantes')
def listar():
    search = request.args.get('search', '').strip()
    sede_id = request.args.get('sede_id', type=int)
    grado = request.args.get('grado', '').strip()
    grupo_id = request.args.get('grupo_id', type=int)

    consulta = Estudiante.query.filter_by(colegio_id=current_user.colegio_id, activo=True)
    if search: consulta = consulta.filter(
        or_(Estudiante.nombre.ilike(f"%{search}%"), Estudiante.apellido.ilike(f"%{search}%")))
    if sede_id: consulta = consulta.filter_by(sede_id=sede_id)
    if grado: consulta = consulta.filter_by(grado=grado)
    if grupo_id: consulta = consulta.filter_by(grupo_id=grupo_id)

    estudiantes = consulta.order_by(Estudiante.nombre).all()

    # 👇 CREAMOS UN DICCIONARIO PARA SABER QUIÉN TIENE DIAGNÓSTICOS
    from app.models.diagnostico_estudiante import DiagnosticoEstudiante
    ids_estudiantes = [e.id for e in estudiantes]
    ids_con_diagnostico = set()
    if ids_estudiantes:
        diagnosticos_existentes = DiagnosticoEstudiante.query.filter(
            DiagnosticoEstudiante.estudiante_id.in_(ids_estudiantes)
        ).all()
        ids_con_diagnostico = {d.estudiante_id for d in diagnosticos_existentes}

    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Sede.nombre).all()
    grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Grupo.grado,
                                                                                             Grupo.nombre).all()
    grados_unicos = db.session.query(Estudiante.grado).filter_by(colegio_id=current_user.colegio_id,
                                                                 activo=True).distinct().order_by(
        Estudiante.grado).all()
    grados_lista = [g[0] for g in grados_unicos if g[0]]

    layout = "secretaria/secretaria_base.html" if current_user.rol == 'secretaria' else "psicologo/psicologo_base.html" if current_user.rol == 'psicologo' else "coordinador/coordinador_base.html" if current_user.rol == 'coordinador' else "docentes/docente_base.html" if current_user.rol == 'docente' else "colegio/colegio_base.html"

    return render_template(
        "estudiantes/listado.html",
        estudiantes=estudiantes,
        sedes=sedes,
        grupos=grupos,
        grados_lista=grados_lista,
        current_sede_id=sede_id,
        current_grado=grado,
        current_grupo_id=grupo_id,
        layout=layout,
        ids_con_diagnostico=ids_con_diagnostico  # 👈 ENVIAMOS LOS IDs
    )


# =========================================================
# API: OBTENER JORNADAS POR SEDE
# =========================================================
@estudiante_bp.route("/api/jornadas/<int:sede_id>")
@login_required
def api_jornadas_por_sede(sede_id):
    jornadas = Jornada.query.filter_by(
        sede_id=sede_id,
        colegio_id=current_user.colegio_id,
        activo=True
    ).order_by(Jornada.nombre).all()

    return jsonify([{"id": j.id, "nombre": j.nombre} for j in jornadas])


# =========================================================
# NUEVO ESTUDIANTE
# =========================================================
@estudiante_bp.route("/nuevo", methods=["GET", "POST"])
@requiere_permiso('secretaria.crear_estudiantes')
@login_required
def nuevo():
    if request.method == "POST":
        # ✅ CAPTURA DE LOS 4 CAMPOS DE NOMBRE
        nombre = request.form.get("nombre", "").strip()
        segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
        apellido = request.form.get("apellido", "").strip()
        segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

        tipo_documento = request.form.get("tipo_documento", "").strip()
        documento = request.form.get("documento", "").strip()
        email = request.form.get("email", "").strip().lower()
        grupo_id = request.form.get("grupo_id", type=int)
        sede_id = request.form.get("sede_id", type=int)
        jornada_id = request.form.get("jornada_id", type=int)
        docente_id = request.form.get("docente_id", type=int)
        direccion = request.form.get("direccion", "").strip()
        telefono = request.form.get("telefono", "").strip()
        acudiente_principal_id = request.form.get("acudiente_principal_id", type=int)

        campos_requeridos = {
            "nombre": nombre, "apellido": apellido, "tipo_documento": tipo_documento,
            "documento": documento, "email": email, "direccion": direccion,
            "telefono": telefono, "grupo_id": grupo_id, "acudiente_principal_id": acudiente_principal_id
        }

        for campo, valor in campos_requeridos.items():
            if not valor:
                flash(f"El campo '{campo.replace('_', ' ').title()}' es requerido", "danger")
                return redirect(url_for("estudiante.nuevo"))

        if Usuario.query.filter_by(email=email).first():
            flash("El correo electrónico ya está registrado", "danger")
            return redirect(url_for("estudiante.nuevo"))

        if Estudiante.query.filter_by(documento=documento, colegio_id=current_user.colegio_id).first():
            flash("Ya existe un estudiante con ese documento", "danger")
            return redirect(url_for("estudiante.nuevo"))

        grupo_obj = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id).first()
        if not grupo_obj:
            flash("Grupo no válido", "danger")
            return redirect(url_for("estudiante.nuevo"))

        qr_token = f"EST-{current_user.colegio_id}-{secrets.token_hex(8).upper()}"

        # ✅ CREACIÓN DE USUARIO CON 4 CAMPOS
        usuario_estudiante = Usuario(
            nombre=nombre,
            segundo_nombre=segundo_nombre,
            apellido=apellido,
            segundo_apellido=segundo_apellido,
            email=email,
            password_hash=generate_password_hash(documento),
            rol='estudiante',
            colegio_id=current_user.colegio_id,
            sede_id=(sede_id if sede_id else grupo_obj.sede_id),
            is_active=True,
            is_approved=True
        )
        db.session.add(usuario_estudiante)
        db.session.flush()

        # ✅ CREACIÓN DE ESTUDIANTE CON 4 CAMPOS
        estudiante = Estudiante(
            nombre=nombre,
            segundo_nombre=segundo_nombre,
            apellido=apellido,
            segundo_apellido=segundo_apellido,
            tipo_documento=tipo_documento,
            documento=documento,
            email=email,
            usuario_id=usuario_estudiante.id,
            direccion=direccion,
            telefono=telefono,
            acudiente_principal_id=acudiente_principal_id,
            grupo_id=grupo_obj.id,
            colegio_id=current_user.colegio_id,
            sede_id=(sede_id if sede_id else grupo_obj.sede_id),
            jornada_id=(jornada_id if jornada_id else grupo_obj.jornada_id),
            docente_id=docente_id,
            qr_token=qr_token,
            activo=True
        )
        db.session.add(estudiante)

        clases_del_grupo = db.session.query(Clase).join(
            GrupoMateria, Clase.grupo_materia_id == GrupoMateria.id
        ).filter(
            GrupoMateria.grupo_id == grupo_obj.id,
            Clase.activo == True,
            GrupoMateria.activo == True
        ).all()

        clases_matriculadas = 0
        for clase in clases_del_grupo:
            if not ClaseEstudiante.query.filter_by(clase_id=clase.id, estudiante_id=estudiante.id).first():
                db.session.add(ClaseEstudiante(clase_id=clase.id, estudiante_id=estudiante.id))
                clases_matriculadas += 1

        db.session.commit()

        flash(
            f"Estudiante '{nombre} {apellido}' registrado. Matriculado en {clases_matriculadas} clases. "
            f"Usuario: {email} | Clave: {documento}",
            "success"
        )
        return redirect(url_for("estudiante.listar"))

    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    jornadas = Jornada.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Grupo.grado,
                                                                                             Grupo.nombre).all()
    acudientes = Acudiente.query.filter_by(colegio_id=current_user.colegio_id).order_by(Acudiente.nombre).all()

    return render_template(
        "estudiantes/formulario.html",
        estudiante=None,
        titulo="Nuevo Estudiante",
        sedes=sedes,
        jornadas=jornadas,
        docentes=docentes,
        grupos=grupos,
        acudientes=acudientes
    )


# =========================================================
# EDITAR ESTUDIANTE
# =========================================================
@estudiante_bp.route("/editar/<int:id>", methods=["GET", "POST"])
@requiere_permiso('secretaria.editar_estudiantes')
@login_required
def editar(id):
    estudiante = Estudiante.query.get_or_404(id)

    # Cargar datos para el formulario
    sedes = Sede.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    jornadas = Jornada.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    docentes = Docente.query.filter_by(colegio_id=current_user.colegio_id, activo=True).all()
    grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Grupo.grado,
                                                                                             Grupo.nombre).all()
    acudientes = Acudiente.query.filter_by(colegio_id=current_user.colegio_id).order_by(Acudiente.nombre).all()

    if request.method == "POST":
        try:
            # ✅ CAPTURA DE LOS 4 CAMPOS DE NOMBRE
            nombre = request.form.get("nombre", "").strip()
            segundo_nombre = request.form.get("segundo_nombre", "").strip() or None
            apellido = request.form.get("apellido", "").strip()
            segundo_apellido = request.form.get("segundo_apellido", "").strip() or None

            tipo_documento = request.form.get("tipo_documento", "").strip()
            documento = request.form.get("documento", "").strip()
            email = request.form.get("email", "").strip().lower()
            grupo_id = request.form.get("grupo_id", type=int)
            sede_id = request.form.get("sede_id", type=int)
            jornada_id = request.form.get("jornada_id", type=int)
            docente_id = request.form.get("docente_id", type=int) or None
            direccion = request.form.get("direccion", "").strip()
            telefono = request.form.get("telefono", "").strip()
            acudiente_principal_id = request.form.get("acudiente_principal_id", type=int)

            # Validaciones básicas
            if not nombre or not apellido or not documento or not email:
                flash("Nombre, Apellido, Documento y Email son obligatorios", "danger")
                return redirect(url_for("estudiante.editar", id=id))

            # Verificar duplicados (excluyendo al estudiante actual)
            if Usuario.query.filter(Usuario.email == email, Usuario.id != estudiante.usuario_id).first():
                flash("El correo electrónico ya está registrado por otro usuario", "danger")
                return redirect(url_for("estudiante.editar", id=id))

            if Estudiante.query.filter(Estudiante.documento == documento, Estudiante.id != id,
                                       Estudiante.colegio_id == current_user.colegio_id).first():
                flash("Ya existe otro estudiante con ese documento", "danger")
                return redirect(url_for("estudiante.editar", id=id))

            grupo_obj = Grupo.query.filter_by(id=grupo_id, colegio_id=current_user.colegio_id).first()
            if not grupo_obj:
                flash("Grupo no válido", "danger")
                return redirect(url_for("estudiante.editar", id=id))

            # ✅ ACTUALIZAR USUARIO CON 4 CAMPOS
            usuario = Usuario.query.get(estudiante.usuario_id)
            if usuario:
                usuario.nombre = nombre
                usuario.segundo_nombre = segundo_nombre
                usuario.apellido = apellido
                usuario.segundo_apellido = segundo_apellido
                usuario.email = email
                usuario.sede_id = (sede_id if sede_id else grupo_obj.sede_id)

            # ✅ ACTUALIZAR ESTUDIANTE CON 4 CAMPOS
            estudiante.nombre = nombre
            estudiante.segundo_nombre = segundo_nombre
            estudiante.apellido = apellido
            estudiante.segundo_apellido = segundo_apellido
            estudiante.tipo_documento = tipo_documento
            estudiante.documento = documento
            estudiante.email = email
            estudiante.direccion = direccion
            estudiante.telefono = telefono
            estudiante.acudiente_principal_id = acudiente_principal_id
            estudiante.grupo_id = grupo_obj.id
            estudiante.sede_id = (sede_id if sede_id else grupo_obj.sede_id)
            estudiante.jornada_id = (jornada_id if jornada_id else grupo_obj.jornada_id)
            estudiante.docente_id = docente_id

            db.session.commit()

            flash(f"Estudiante '{nombre} {apellido}' actualizado correctamente", "success")
            return redirect(url_for("estudiante.listar"))

        except Exception as e:
            db.session.rollback()
            print(f"ERROR AL EDITAR ESTUDIANTE: {str(e)}")
            flash(f"Error al actualizar estudiante: {str(e)}", "danger")
            return redirect(url_for("estudiante.editar", id=id))

    return render_template(
        "estudiantes/formulario.html",
        estudiante=estudiante,
        titulo="Editar Estudiante",
        sedes=sedes,
        jornadas=jornadas,
        docentes=docentes,
        grupos=grupos,
        acudientes=acudientes,
        edit_mode=True
    )

# =========================================================
# ELIMINAR ESTUDIANTE
# =========================================================
@estudiante_bp.route("/eliminar/<int:id>", methods=["POST"])
@requiere_permiso('secretaria.eliminar_estudiantes')
@login_required
def eliminar(id):
    estudiante = Estudiante.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    nombre = estudiante.nombre

    tiene_historial = (
            (hasattr(estudiante, "asistencias") and len(estudiante.asistencias) > 0) or
            (hasattr(estudiante, "novedades") and len(estudiante.novedades) > 0) or
            (hasattr(estudiante, "evaluaciones") and len(estudiante.evaluaciones) > 0)
    )

    if tiene_historial:
        estudiante.activo = False
        db.session.commit()
        flash(f"Estudiante '{nombre}' desactivado (tiene historial)", "warning")
    else:
        db.session.delete(estudiante)
        db.session.commit()
        flash(f"Estudiante '{nombre}' eliminado", "success")

    return redirect(url_for("estudiante.listar"))


# =========================================================
# VER DETALLE
# =========================================================
@estudiante_bp.route("/ver/<int:id>")
@requiere_permiso('secretaria.ver_estudiantes')
@login_required
def ver(id):
    estudiante = Estudiante.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()

    asistencias_recientes = estudiante.asistencias[-10:] if hasattr(estudiante,
                                                                    "asistencias") and estudiante.asistencias else []
    novedades_recientes = estudiante.novedades[-10:] if hasattr(estudiante,
                                                                "novedades") and estudiante.novedades else []
    tiene_piar = estudiante.tiene_piar_activo()

    return render_template(
        "estudiantes/detalle.html",
        estudiante=estudiante,
        asistencias=asistencias_recientes,
        novedades=novedades_recientes,
        tiene_piar=tiene_piar
    )


# =========================================================
# CAMBIAR ESTADO
# =========================================================
@estudiante_bp.route("/cambiar-estado/<int:id>", methods=["POST"])
@requiere_permiso('secretaria.editar_estudiantes')
@login_required
def cambiar_estado(id):
    estudiante = Estudiante.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    estudiante.activo = not estudiante.activo
    db.session.commit()

    estado = "activado" if estudiante.activo else "desactivado"
    return jsonify({"success": True, "message": f"Estudiante {estado}", "activo": estudiante.activo})


# =========================================================
# REGENERAR QR
# =========================================================
@estudiante_bp.route("/regenerar-qr/<int:id>", methods=["POST"])
@login_required
def regenerar_qr(id):
    estudiante = Estudiante.query.filter_by(id=id, colegio_id=current_user.colegio_id).first_or_404()
    nuevo_qr = estudiante.generar_qr_token()
    db.session.commit()
    return jsonify({"success": True, "qr_token": nuevo_qr, "message": "QR regenerado"})


# =========================================================
# BUSCAR POR QR
# =========================================================
@estudiante_bp.route("/buscar-qr/<token>")
@login_required
def buscar_por_qr(token):
    estudiante = Estudiante.query.filter_by(qr_token=token, colegio_id=current_user.colegio_id).first()
    if estudiante:
        return jsonify({
            "success": True,
            "estudiante": {
                "id": estudiante.id,
                "nombre": estudiante.nombre,
                "grupo": (estudiante.grupo_rel.nombre if estudiante.grupo_rel else "")
            }
        })
    return jsonify({"success": False, "message": "Estudiante no encontrado"}), 404


# =========================================================
# ASISTENCIA RÁPIDA
# =========================================================
@estudiante_bp.route("/asistencia-rapida", methods=["GET", "POST"])
@login_required
def asistencia_rapida():
    if request.method == "POST":
        qr_token = request.form.get("qr_token", "").strip()
        estado = request.form.get("estado", "presente")

        if not qr_token:
            flash("Token QR no válido", "danger")
            return redirect(url_for("estudiante.asistencia_rapida"))

        estudiante = Estudiante.query.filter_by(qr_token=qr_token, colegio_id=current_user.colegio_id).first()
        if not estudiante:
            flash("Estudiante no encontrado", "danger")
            return redirect(url_for("estudiante.asistencia_rapida"))

        try:
            from app.models.asistencia import Asistencia
            db.session.add(Asistencia(
                estudiante_id=estudiante.id,
                clase_id=None,
                fecha=datetime.now().date(),
                estado=estado,
                registrada_por=current_user.id
            ))
            db.session.commit()
            flash(f"Asistencia registrada: {estudiante.nombre}", "success")
        except ImportError:
            flash("Módulo de asistencias no configurado", "warning")

        return redirect(url_for("estudiante.asistencia_rapida"))

    return render_template("estudiantes/asistencia_rapida.html")


# =========================================================
# MOTOR INGENIOS
# =========================================================
@estudiante_bp.route("/ingenios")
@login_required
def ingenios():
    return render_template("estudiantes/ingenios.html")


# =========================================================
# MIS RESULTADOS
# =========================================================
@estudiante_bp.route('/mis-resultados')
@login_required
def mis_resultados():
    if current_user.rol != 'estudiante':
        flash('Acceso no autorizado', 'danger')
        return redirect(url_for('auth.login'))

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        flash('Perfil no encontrado', 'warning')
        return redirect(url_for('auth.logout'))

    resultados = db.session.query(
        ResultadoExamen,
        Examen.nombre.label('examen_nombre')
    ).join(Examen, ResultadoExamen.examen_id == Examen.id).filter(
        ResultadoExamen.estudiante_id == estudiante.id
    ).order_by(ResultadoExamen.fecha_finalizacion.desc()).all()
    return render_template('estudiantes/mis_resultado.html', estudiante=estudiante, resultados=resultados)


# =========================================================
# GESTIÓN DE ESTUDIANTES (ADMIN)
# =========================================================
@estudiante_bp.route("/gestion")
@login_required
def gestion_estudiantes():
    from app.services.estudiante_service import EstudianteService

    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '').strip()
    grado = request.args.get('grado', '').strip()
    grupo_id = request.args.get('grupo_id', type=int)

    resultado = EstudianteService.get_all_by_colegio(
        colegio_id=current_user.colegio_id,
        page=page, per_page=15,
        search=search if search else None,
        grado=grado if grado else None,
        grupo_id=grupo_id if grupo_id else None
    )

    estadisticas = EstudianteService.get_estadisticas(current_user.colegio_id)
    grupos = Grupo.query.filter_by(colegio_id=current_user.colegio_id, activo=True).order_by(Grupo.grado,
                                                                                             Grupo.nombre).all()

    grados_unicos = db.session.query(Estudiante.grado).filter_by(
        colegio_id=current_user.colegio_id, activo=True
    ).distinct().order_by(Estudiante.grado).all()
    grados_lista = [g[0] for g in grados_unicos if g[0]]

    return render_template(
        "estudiantes/dashboard_admin.html",
        estudiantes=resultado['estudiantes'],
        pagination=resultado,
        estadisticas=estadisticas,
        grupos=grupos,
        grados_lista=grados_lista,
        search=search,
        current_grado=grado,
        current_grupo_id=grupo_id
    )


# =========================================================
# APIs AUXILIARES
# =========================================================
@estudiante_bp.route("/api/grupos/<int:sede_id>")
@login_required
def api_grupos_por_sede(sede_id):
    jornada_id = request.args.get("jornada", type=int)
    consulta = Grupo.query.filter_by(sede_id=sede_id, colegio_id=current_user.colegio_id, activo=True)
    if jornada_id:
        consulta = consulta.filter_by(jornada_id=jornada_id)

    grupos = consulta.order_by(Grupo.grado, Grupo.nombre).all()
    return jsonify([{"id": g.id, "grado": g.grado, "nombre": g.nombre} for g in grupos])


@estudiante_bp.route("/api/acudientes")
@login_required
def api_acudientes():
    acudientes = Acudiente.query.filter_by(colegio_id=current_user.colegio_id).order_by(Acudiente.nombre).all()
    return jsonify([{
        'id': a.id, 'nombre': a.nombre, 'telefono': a.telefono,
        'email': a.email, 'parentesco': a.parentesco
    } for a in acudientes])


@estudiante_bp.route("/api/estadisticas")
@login_required
def api_estadisticas():
    from app.services.estudiante_service import EstudianteService
    return jsonify(EstudianteService.get_estadisticas(current_user.colegio_id))


@estudiante_bp.route('/api/mis-materias')
@login_required
def mis_materias():
    if current_user.rol != 'estudiante':
        return jsonify({'error': 'No autorizado'}), 403

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        return jsonify({'error': 'Estudiante no encontrado'}), 404

    materias = []
    if estudiante.grupo_id:
        grupo_materias = GrupoMateria.query.filter_by(grupo_id=estudiante.grupo_id, activo=True).all()
        materias_ids = [gm.materia_id for gm in grupo_materias if gm.materia_id]
        if materias_ids:
            materias = Materia.query.filter(Materia.id.in_(materias_ids)).all()

    return jsonify([{'id': m.id, 'nombre': m.nombre} for m in materias])


# =========================================================
# REGISTRO PÚBLICO
# =========================================================
@estudiante_bp.route("/registro-publico", methods=["GET", "POST"])
def registro_publico():
    COLEGIO_INDEPENDIENTE_ID = 46

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        apellido = request.form.get("apellido", "").strip()
        email = request.form.get("email", "").strip().lower()
        documento = request.form.get("documento", "").strip()
        telefono = request.form.get("telefono", "").strip()
        direccion = request.form.get("direccion", "").strip()

        if not all([nombre, apellido, email, documento]):
            flash("Los campos marcados con * son obligatorios", "danger")
            return redirect(url_for("estudiante.registro_publico"))

        if Usuario.query.filter_by(email=email).first():
            flash("El correo ya está registrado", "danger")
            return redirect(url_for("estudiante.registro_publico"))

        if Estudiante.query.filter_by(documento=documento, colegio_id=COLEGIO_INDEPENDIENTE_ID).first():
            flash("Ya existe un estudiante con ese documento", "danger")
            return redirect(url_for("estudiante.registro_publico"))

        password_inicial = documento
        try:
            usuario_estudiante = Usuario(
                nombre=f"{nombre} {apellido}",
                email=email,
                password_hash=generate_password_hash(password_inicial),
                rol='estudiante',
                colegio_id=COLEGIO_INDEPENDIENTE_ID,
                sede_id=None,
                is_active=True,
                is_approved=True
            )
            db.session.add(usuario_estudiante)
            db.session.flush()

            estudiante = Estudiante(
                nombre=nombre,
                apellido=apellido,
                documento=documento,
                email=email,
                usuario_id=usuario_estudiante.id,
                telefono=telefono,
                direccion=direccion,
                colegio_id=COLEGIO_INDEPENDIENTE_ID,
                sede_id=17,
                jornada_id=48,
                acudiente_principal_id=23,
                grupo_id=None,
                docente_id=None,
                qr_token=f"EST-IND-{secrets.token_hex(8).upper()}",
                activo=True
            )
            db.session.add(estudiante)
            db.session.commit()

            flash(
                f"¡Registro exitoso!<br>📧 Email: <strong>{email}</strong><br>"
                f"🔑 Contraseña: <strong>{password_inicial}</strong>",
                "success"
            )
            return redirect(url_for("auth.login"))

        except Exception as e:
            db.session.rollback()
            flash(f"Error al registrar: {str(e)}", "danger")
            return redirect(url_for("estudiante.registro_publico"))

    return render_template("estudiantes/registro_publico.html")


# =========================================================
# PRESENTAR EXAMEN (PUENTE PARA CLSESTUDIANTE)
# =========================================================
@estudiante_bp.route('/presentar-examen/<int:id>')
@login_required
def presentar_examen(id):
    if current_user.rol != 'estudiante':
        abort(403)

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        abort(403)

    examen = Examen.query.get_or_404(id)

    # Verificar si ya respondió
    ya_respondio = ResultadoExamen.query.filter_by(
        examen_id=id, estudiante_id=estudiante.id
    ).first()

    if ya_respondio:
        flash("Ya has presentado este examen.", "warning")
        return redirect(url_for('estudiante.mis_resultados'))

    # ✅ INYECCIÓN DE PREGUNTAS PARA EL TEMPLATE
    return render_template(
        'estudiantes/examen_estudiante.html',
        examen_id=id,
        preguntas_json=examen.contenido_json or []  # ← ESTO ES LO QUE FALTABA
    )


# =========================================================
# GUARDAR RESPUESTA (CALIFICACIÓN AUTOMÁTICA)
# =========================================================
@estudiante_bp.route('/guardar-respuesta/<int:id>', methods=["POST"])
@login_required
def guardar_respuesta(id):
    if current_user.rol != 'estudiante':
        abort(403)

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        abort(403)

    examen = Examen.query.get_or_404(id)

    if ResultadoExamen.query.filter_by(examen_id=id, estudiante_id=estudiante.id).first():
        flash("Ya has presentado este examen.", "warning")
        return redirect(url_for('estudiante.mis_resultados'))

    preguntas = examen.contenido_json or []
    if not preguntas:
        flash("Este examen no tiene preguntas.", "danger")
        return redirect(url_for('estudiante.examenes_disponibles'))

    respuestas_correctas = 0
    detalles = []

    for pregunta in preguntas:
        num = pregunta["numero"]
        respuesta_estudiante = request.form.get(f"pregunta_{num}") or ""
        es_correcta = respuesta_estudiante == pregunta.get("respuesta_correcta")

        if es_correcta:
            respuestas_correctas += 1

        detalles.append({
            "numero_pregunta": num,
            "texto_pregunta": pregunta.get("texto", ""),
            "respuesta_seleccionada": respuesta_estudiante,
            "respuesta_correcta": pregunta.get("respuesta_correcta", ""),
            "es_correcta": es_correcta,
            "indicador_logro_id": pregunta.get("indicador_logro_id")
        })

    total_preguntas = len(preguntas)
    porcentaje = (respuestas_correctas / total_preguntas) * 100
    nota_numerica = round((porcentaje / 100) * 5, 2)

    if porcentaje >= 90:
        literal = "S"
    elif porcentaje >= 80:
        literal = "A"
    elif porcentaje >= 70:
        literal = "B"
    elif porcentaje >= 60:
        literal = "b"
    else:
        literal = "I"

    resultado = ResultadoExamen(
        estudiante_id=estudiante.id,
        examen_id=id,
        materia_id=examen.materia_id,
        total_preguntas=total_preguntas,
        respuestas_correctas=respuestas_correctas,
        respuestas_incorrectas=(total_preguntas - respuestas_correctas),
        porcentaje=porcentaje,
        nota_numerica=nota_numerica,
        literal=literal,
        fecha_finalizacion=datetime.utcnow()
    )
    db.session.add(resultado)
    db.session.flush()

    for det in detalles:
        db.session.add(RespuestaExamenDetalle(resultado_examen_id=resultado.id, **det))

    # ==========================================================
    # EL PUENTE: Inyectar la nota en evaluaciones_estudiante
    # ==========================================================
    programacion = ProgramacionExamen.query.filter_by(
        examen_id=examen.id, grupo_id=estudiante.grupo_id, activo=True
    ).first()

    if programacion and programacion.competencia_materia_id:
        indicador = IndicadorLogro.query.filter_by(
            competencia_materia_id=programacion.competencia_materia_id
        ).order_by(IndicadorLogro.id).first()

        if indicador:
            from app.models.periodo_academico import PeriodoAcademico
            periodo_activo = PeriodoAcademico.query.filter_by(
                colegio_id=estudiante.colegio_id, activo=True
            ).first()

            periodo_id = periodo_activo.id if periodo_activo else None

            if periodo_id:
                ev = EvaluacionEstudiante.query.filter_by(
                    estudiante_id=estudiante.id,
                    indicador_id=indicador.id,
                    periodo_id=periodo_id
                ).first()

                if ev:
                    ev.calificacion = nota_numerica
                else:
                    db.session.add(EvaluacionEstudiante(
                        estudiante_id=estudiante.id,
                        indicador_id=indicador.id,
                        periodo_id=periodo_id,
                        calificacion=nota_numerica
                    ))

    db.session.commit()
    flash("Examen enviado, calificado y registrado en la planilla correctamente.", "success")
    return redirect(url_for('estudiante.mis_resultados'))


@estudiante_bp.route("/examenes-disponibles")
@login_required
def examenes_disponibles():
    if current_user.rol != 'estudiante':
        abort(403)

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante or not estudiante.grupo_id:
        flash("No tienes un grupo académico asignado.", "warning")
        return redirect(url_for('estudiante.dashboard'))

    ahora = datetime.now()

    examenes = Examen.query.join(ProgramacionExamen).filter(
        ProgramacionExamen.grupo_id == estudiante.grupo_id,
        ProgramacionExamen.activo == True,
        ProgramacionExamen.fecha_apertura <= ahora,
        ProgramacionExamen.fecha_cierre >= ahora,
        Examen.eliminado == False,
        Examen.contenido_json.isnot(None),
        Examen.activo == True
    ).order_by(ProgramacionExamen.fecha_apertura.desc()).all()

    resultados_previos = ResultadoExamen.query.filter_by(estudiante_id=estudiante.id).all()
    examenes_respondidos_ids = {r.examen_id for r in resultados_previos}

    return render_template(
        "estudiantes/examenes_disponibles.html",
        examenes=examenes,
        examenes_respondidos=examenes_respondidos_ids,
        resultados=resultados_previos
    )


@estudiante_bp.route('/mis-refuerzos')
@login_required
def mis_refuerzos():
    """Vista para que el estudiante vea los planes de refuerzo asignados y descargue sus archivos."""
    if current_user.rol != 'estudiante':
        abort(403)

    estudiante = Estudiante.query.filter_by(usuario_id=current_user.id).first()
    if not estudiante:
        abort(403)

    from app.models.examen import Examen
    from app.models.tipo_examen import TipoExamen
    import json

    # Buscar el tipo de examen "Refuerzo"
    tipo_refuerzo = TipoExamen.query.filter_by(nombre='Refuerzo').first()
    archivos_refuerzo = []

    if tipo_refuerzo:
        # Buscar todos los refuerzos que contengan el nombre del estudiante en el título
        refuerzos = Examen.query.filter(
            Examen.colegio_id == estudiante.colegio_id,
            Examen.tipo_examen_id == tipo_refuerzo.id,
            Examen.activo == True,
            Examen.titulo.like(f"%{estudiante.nombre}%")
        ).all()

        for r in refuerzos:
            if r.archivo_json:
                try:
                    rutas = json.loads(r.archivo_json)
                    for ruta in rutas:
                        nombre_arch = ruta.split('/')[-1]
                        archivos_refuerzo.append({
                            "id": r.id,
                            "ruta": ruta,
                            "nombre": nombre_arch,
                            "fecha_subida": r.fecha_creacion.strftime('%d/%m/%Y %H:%M') if r.fecha_creacion else 'Sin fecha',
                            "actividades": r.descripcion
                        })
                except:
                    pass

    return render_template(
        'estudiantes/mis_refuerzos.html',
        estudiante=estudiante,
        archivos_refuerzo=archivos_refuerzo
    )