# Plan observador

## Alcance y restricciones
- **Solo análisis/plan aplicado como documento**: no se modifican otros archivos ni la base de datos.
- **Sin modales** nuevos.
- **Sin cambios de esquema de BD ni migraciones** (salvo necesidad estrictamente justificada y consultada antes; este plan no los requiere).
- Metodología: **Elephant** (visión completa del flujo/arquitectura) + **Goldfish** (pasos pequeños, claros y verificables).

## Diagnóstico (Elephant)

### Flujo actual (existe y funciona en piezas)
- **Docente (completo):** `GET/POST /docente/observador` (`app/routes/docente_routes.py:1565`) registra `Novedad`, crea alerta `CONVIVENCIAL` (Tipo 3) y alerta `IMPRESION_OBSERVADOR` (Tipo 1/2/3) con `ID_NOVEDAD:`; lista historial/alertas; resuelve alerta propia (`POST /docente/alerta/<id>/resolver`). PDF: `GET /docente/observador/imprimir-pdf/<id>` (`:2400`, WeasyPrint, parsea `Novedad.informe`). UI: `app/templates/docentes/observador.html` (form + historial + modal de detalle existente + link PDF).
- **Coordinador (parcialmente replicado):** `GET/POST /coordinador/observador` (`app/routes/coordinador_routes.py:171`) reutiliza `docentes/observador.html` con `layout=coordinador/coordinador_base.html`, `observador_endpoint='coordinador.observador'`, `puede_resolver_alertas=False`. Registra igual que docente; filtra por `colegio_id` y `sede_actual_id` (sesión) en grupos/estudiantes/novedades/alertas. Menú: `app/templates/coordinador/coordinador_base.html` (Observador + Convivencia > Observaciones).
- **Secretaría/Admin impresión (cola):** `GET /colegio/alertas/impresion` + `POST /marcar-e-imprimir/<id>` + `POST /alerta/marcar-atendida/<id>` + `GET /colegio/observador/imprimir-pdf/<id>` (`app/routes/colegio_routes.py:3441-3565`). UI usada por endpoint: `app/templates/colegio/alertas_impresion.html` (extiende `layout`); existe también `app/templates/secretaria/alertas_impresion.html` (secretaría). Menú secretaría gated por permiso `secretaria.imprimir_observadores` (`app/utils/permisos_catalogo.py:117/403`, `templates/secretaria/secretaria_base.html`). Contador inyectado por `inject_alertas_count` (context processor en `colegio_routes.py`).
- **Admin “observador”:** placeholder `GET /colegio/observador` redirige (`colegio_routes.py:1449`). Convivencia real admin: `/colegio/convivencia` (`:1512`, historial + resolver alertas).
- **Estudiante:** `GET/POST /estudiante/mi-observador` (`app/routes/estudiantes_routes.py:433`) ve y responde descargo; plantilla `app/templates/estudiantes/mi_observador.html`.

### Brechas/riesgos (para replicar patrón admin → docente/coordinador)
- **Permisos/alcance inconsistentes:** docente observa todo el colegio activo (sin filtro por sede/grupos asignados); coordinador filtra por sede en sesión, pero el contador de alertas (`inject_alertas_count`) y la cola de impresión no filtran por sede para coordinador; el PDF valida colegio, no sede/relación docente.
- **UI de impresión duplicada:** `colegio/alertas_impresion.html` depende de `layout` no pasado por la ruta; secretaría usa otra plantilla/ruta (`secretaria.alertas_impresion`) mientras coordinador apunta a `colegio.alertas_impresion`.
- **Acoplamiento:** la plantilla del observador hardcodea el PDF a `docente.observador_pdf`; la resolución de alerta es solo docente; no hay permiso fino de “registrar/ver observador” (solo existe impresión para secretaría).
- **Sin esquema BD:** el modelo actual (`Novedad`, `Alerta`, `DescargoEstudiante`) soporta el flujo; no se requiere migración.

## Plan observador (5 pasos Goldfish)

### 1. Alinear contrato del módulo (base común)
- **Archivos:** `app/templates/docentes/observador.html`, `app/routes/docente_routes.py`, `app/routes/coordinador_routes.py`.
- **Acción:** hacer explícito el contrato de plantilla: `layout`, `observador_endpoint`, `puede_resolver_alertas` y endpoint PDF/imprimir (evitar hardcode cuando se reutilice).
- **Reglas:** sin modales; sin cambios de BD/migraciones.
- **Verificación:** docente y coordinador renderizan la misma pantalla sin romper acciones existentes.

### 2. Coordinador: registro equivalente y alcance claro
- **Archivos:** `app/routes/coordinador_routes.py` (`observador`), `app/templates/coordinador/coordinador_base.html`.
- **Acción:** confirmar y aplicar regla de alcance (coordinador registra/ve por `colegio_id` + `sede_actual_id` como hoy, o colegio completo) de forma consistente en listado, alertas e historial.
- **Reglas:** mantener creación de `Novedad` + `Alerta IMPRESION_OBSERVADOR` (Tipo 1/2/3) y `CONVIVENCIAL` (Tipo 3) con el mismo formato `ID_NOVEDAD:`; validar pertenencia del estudiante al colegio/sede; sin modales; sin BD.
- **Verificación:** coordinador registra observación y aparece en su historial filtrado correctamente.

### 3. Coordinador: impresión equivalente a secretaría
- **Archivos:** `app/routes/colegio_routes.py` (`alertas_impresion`, `marcar_e_imprimir`, `marcar_alerta_atendida`, `imprimir_observador_secretaria`, `inject_alertas_count`), `app/templates/colegio/alertas_impresion.html`, `app/templates/secretaria/alertas_impresion.html`, `app/templates/coordinador/coordinador_base.html`.
- **Acción:** reusar la cola compartida (ya autorizada para coordinador) y unificar la UI/ruta de entrada para evitar la plantilla duplicada/inconsistente; pasar `layout` correcto según rol.
- **Reglas:** definir alcance de cola/contador para coordinador (colegio vs sede seleccionada) y hacerlo consistente con su observador; mismas acciones que secretaría (imprimir PDF, marcar impresa/atendida).
- **Verificación:** coordinador ve pendientes, abre PDF, marca impresa/atendida igual que secretaría; contador baja.

### 4. Docentes: alcance y permisos (paridad controlada)
- **Archivos:** `app/routes/docente_routes.py` (`observador`, `resolver_alerta`, `observador_pdf`), y solo si se decide permiso fino `app/utils/permisos_catalogo.py`/decoradores.
- **Acción:** definir alcance docente (hoy: todo el colegio). Si se alinea con admin, limitar por asignación/sede/grupos del docente; validar que `estudiante_id` pertenezca al alcance antes de guardar/imprimir.
- **Reglas:** mantener flujo actual dentro del alcance; sin modales; sin cambios de esquema BD/migraciones. Si la regla requiere dato de asignación no disponible, **pausar y consultar antes de implementar**.
- **Verificación:** docente no puede registrar/imprimir fuera de su alcance; flujo actual sigue igual dentro del alcance.

### 5. Seguridad y consistencia transversal (mínimo necesario)
- **Archivos:** `app/routes/colegio_routes.py`, `app/routes/docente_routes.py`, `app/templates/colegio/convivencia.html`, `app/templates/colegio/alertas_impresion.html`.
- **Acción:** asegurar validación colegio/sede en PDF/acciones de alerta; mantener formato `ID_NOVEDAD:` como contrato único de impresión.
- **Reglas:** confirmar que admin/secretaría/coordinador comparten la misma semántica de “impresa/atendida” y enlaces PDF; no agregar migraciones.
- **Verificación manual:** crear (docente/coordinador) → aparece en cola → imprimir → marcar atendida → historial/convivencia coherente.
