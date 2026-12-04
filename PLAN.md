# PLAN.md — Carga Académica a Horario Dinámico (Fase Elefante / Goldfish)

**Estado:** PAUSADO (actualizado a hoy). **No se modifica código de app, no se toca BD, no se crean migraciones, no se usan modales.**  
**Reanudación:** continuar solo cuando el usuario diga **"plan"**. Por ahora se trabaja en otra cosa.

**Alcance:** repensar cómo, al definir/guardar la Carga Académica de un grupo (materia, docente, horas semanales), se define el horario del grupo de forma dinámica/automática, minimizando reprocesos manuales casilla por casilla, y permitiendo ajustes manuales posteriores.

**Prioridad de implementación:** resolver primero en **código/UI/servicios** con el esquema actual. Cambios de esquema/BD quedan como **último recurso extremo**, solo con evidencia de inviabilidad, diseño revisado, backup, rollback y autorización explícita.

## 0) Seguimiento (pausa operativa)

### Ya avanzado
- Avisos inline en el encabezado del bloque/nivel trabajado (Carga Académica), con estado visible y acción contextual de sincronización/contraste en el bloque correspondiente.
- Manejo seguro de conflictos de unicidad `<horario_unico>`: validación previa por llave exacta (`docente_id`, `dia`, `hora_inicio`, `hora_fin`, incluyendo filas inactivas), savepoint/rollback limpio por inserción y mensajes claros en UI (sin exponer SQLAlchemy/psycopg2).
- Base de lógica de carga/horarios: identidad canónica de celda por grupo (`GrupoMateria.grupo_id + dia + hora_inicio`, `Clase.activo=True`), validación de 22h/cruces, autosave de carga, auto-completado no destructivo y reporte base.

### Pendiente / pausado (retomar cuando el usuario diga "plan")
- Reajustar enfoque a contraste **horario del grupo (punto de partida)** vs. **Asignación Académica** (`GrupoMateria`), evitando reacomodos automáticos destructivos sobre lo organizado por el admin.
- Filtrar/ocultar en listas de asignación a docentes que ya completaron su horario (22h por clases activas globales), manteniendo visible la asignación ya seleccionada en su celda/fila.
- Refinar reportes finales en encabezados: faltantes/exceso/desfase reales y estado de docentes, con texto claro para coordinación.

---

## 1) Diagnóstico del estado actual

### 1.1 Carga Académica (fuente de intención)

- **Pantalla/rutas:** `GET /dashboard/carga-academica` → `gestion_carga_academica`; `POST /dashboard/carga-academica/guardar` → `guardar_carga_academica` en `app/routes/colegio_routes.py:2279-2545` (aprox.).
- **Datos base:** `_cargar_datos_carga_academica` arma grupos activos por filtros sede/jornada/grado, detecta nivel, obtiene materias del `PlanEstudios` activo por grado (`horas_semanales > 0`) y construye `horas_plan_dict`/`asignaciones_dict` desde `GrupoMateria` activo.
- **Guardado:** por cada `(grupo, materia)` válida en el plan del grado, lee `docente_<grupo>_<materia>` y `horas_<grupo>_<materia>`; crea/actualiza `GrupoMateria` activo o lo desactiva si se vacía.
- **Validaciones actuales:**
  - Horas por **grupo** vs plan del grado (usa `_grado_key`).
  - Máx 22h por docente **dentro del alcance guardado** (formulario/filtros activos), no contra carga/horario global existente.
  - Errores reportan grupo/sede/jornada; conserva filtros en redirect/render.
- **Modelo persistido:** `GrupoMateria` (`app/models/grupo_materia.py`) — `grupo_id, materia_id, docente_id, horas_semanales, activo`. Fuente natural de “qué debe dictarse en el grupo”.

### 1.2 Horario de Clases (fuente de ejecución)

- **Ruta:** `GET/POST /dashboard/grupos/<grupo_id>/horario` → `horario_grupo` en `app/routes/colegio_routes.py:1764-1909`.
- **GET arma grilla:** obtiene `JornadaBloque` tipo `clase` activos por `jornada.orden`; si no hay, genera fallback por hora de jornada o 07:00-18:00. Carga `GrupoMateria` activas del grupo como opciones. Carga `Clase` activas del grupo para `horarios_dict` y clases activas de otros grupos del colegio para `docentes_ocupados_global` (excluye grupo actual).
- **POST guarda:** construye `datos_formulario` desde selects `dia_hora -> grupo_materia_id`; valida 22h semanales por docente y cruces por `colegio+dia+hora_inicio` activo en otro grupo; luego crea/actualiza `Clase` por `colegio+dia+hora_inicio`. **No borra/desactiva slots vaciados**; no valida alcance a `GrupoMateria.horas_semanales` ni plan; no genera automáticamente.
- **Modelo persistido:** `Clase` (`app/models/clase.py`) — `hora_inicio, hora_fin, activo, dia, docente_id, colegio_id, grupo_materia_id`. Representa un bloque horario ocupado.

### 1.3 Por qué 11°1 (64) y 11°2 (65) aparecen vacíos

- **Evidencia BD local (solo lectura):** grupos 64 y 65 (colegio 45, sede 20, jornada 52 Mañana 06:30-12:30, activos) tienen **1** `GrupoMateria` activa cada uno:
  - G64: GM92 Matemáticas, docente 69, 4h, activo.
  - G65: GM91 Matemáticas, docente 70, 4h, activo.
  - Clases: 0 para ambos. Plan 11° tiene 8 materias/33h. G66 tiene 8 GM.
- **Causa exacta:** la grilla muestra opciones desde `GrupoMateria` activas del grupo; al haber solo 1 GM, solo aparece esa materia + `-- Vacío --`. No es bug del render/JS; es **carga académica incompleta/no persistida completamente**. La jornada 52 no tiene `JornadaBloque` tipo clase (0), por lo que el horario usa fallback por horas de jornada — funcional, pero menos preciso para generación automática.

### 1.4 Brechas actuales relevantes (hallazgos Goldfish)

- **Identidad de celda ambigua:** `existe_previa` se busca por `colegio_id + dia + hora_inicio` **sin grupo, sin `activo`, sin `hora_fin`** (`colegio_routes.py:1827-1833,1862-1868`). Puede colisionar con otro grupo o con registro inactivo. `Clase` no tiene restricción única visible en modelo/migración (`app/models/clase.py`, `migrations/versions/blqAclases_bloque_a_clases.py`). **Prerequisito de diseño:** toda lectura/escritura debe usar identidad canónica por grupo.
- **Vaciar celda no surte efecto:** el POST manual solo procesa selects no vacíos y crea/actualiza; no desactiva clases de celdas enviadas como vacío.
- **22h inconsistente:** Carga Académica cuenta horas del formulario guardado (alcance guardado), no carga global real. Horario manual cuenta filas `Clase` activas del docente (`count()`), no duración real ni suma robusta del POST. La unidad debe unificarse.
- **Horario huérfano ante cambios de carga:** al desactivar/reducir `GrupoMateria`, no se ajustan `Clase` activas asociadas. GET de horario carga clases activas del grupo sin filtrar `GrupoMateria.activo`.
- **Validaciones incompletas en manual:** no valida `GrupoMateria.horas_semanales`, no valida plan, no valida solapamiento por intervalo cuando `hora_fin` difiere.
- **Concurrencia:** no hay protección aplicativa/BD evidente contra guardados simultáneos que generen cruces o excedan 22h.

---

## 2) Objetivo de diseño

Al guardar/actualizar Carga Académica, el sistema debe **proponer o materializar** un horario de grupo coherente, automático y repetible, usando `GrupoMateria` como fuente de verdad, sin obligar al usuario a llenar casilla por casilla. El horario manual sigue siendo posible para ajustes finos.

**Principios:**
- **Sin reproceso manual innecesario:** generar solo lo faltante o regenerar de forma controlada.
- **Idempotencia controlada:** misma entrada + mismas restricciones + mismo orden determinista => mismo resultado; no duplicar clases.
- **Determinismo explicable:** orden total estable y reporte de motivos cuando no se pueda asignar.
- **No destructivo por defecto:** no borrar ajustes manuales sin acción explícita.
- **Separación de responsabilidades:** Carga Académica guarda intención; Horario calendariza con restricciones. Un fallo de auto-horario no invalida el guardado de carga ya confirmado.
- **Sin cambios de BD como primera opción:** usar tablas actuales (`GrupoMateria`, `Clase`, `JornadaBloque`, `Jornada`, `Grupo`).

---

## 3) Modelo de identidad, unidades y reglas de negocio

### 3.1 Identidad canónica de celda (regla obligatoria)

- **Celda horaria de grupo:** se identifica canónicamente por **`grupo_id + dia + hora_inicio`**, donde `grupo_id` se obtiene vía `Clase.grupo_materia -> GrupoMateria.grupo_id`.
- **Clase activa de celda:** solo se consideran `Clase.activo == True` y `GrupoMateria` perteneciente al grupo objetivo.
- **Prohibición:** queda prohibido resolver updates/inserciones de horario usando solo `colegio_id + dia + hora_inicio`. Esa consulta puede cruzar grupos o mezclar estados; hoy es bug/prerequisito a corregir antes o junto al auto-asignador.
- **Resolución de `existe_previa` (corrección requerida):** buscar la clase activa del **mismo grupo** en `dia + hora_inicio` (join a `GrupoMateria.grupo_id == grupo.id`, `Clase.activo==True`). Si se requiere compatibilidad defensiva, normalizar duplicados activos en la misma celda del grupo dentro de transacción controlada y reportar inconsistencia.
- **Conflictos externos (docente en otro grupo):** se detectan por `Clase.activo==True`, mismo `colegio_id`, mismo `dia`, solapamiento de franja (ver 3.2), mismo `docente_id`, y `GrupoMateria.grupo_id != grupo.id`. Nunca deben confundirse con la celda propia del grupo.
- **Cambio de grilla/jornada:** si existen clases activas en `hora_inicio` no presente en la grilla actual, se marcan como **fuera de grilla** en reporte; no se duplican automáticamente en otra franja.

### 3.2 Unidad de cómputo de horas y límite 22h

- **Unidad canónica v1:** 1 **slot/bloque de clase** = 1 unidad de carga académica/horaria. `GrupoMateria.horas_semanales` y el límite docente se contabilizan en **bloques/slots**, no en minutos reales.
- **Supuesto v1:** bloques de clase homogéneos (duración lectiva equivalente). Si la jornada tiene bloques de duración irregular, el sistema debe **advertir** y bloquear auto-asignación automática por defecto, o exigir confirmación explícita de política; no asumir conversión minutos→horas sin definición de producto.
- **Límite docente 22h (coherencia global):**
  - **Carga Académica:** la validación de 22h debe calcularse sobre la **carga efectiva global** del docente en el colegio (asignaciones activas resultantes), no solo sobre el formulario/alcance guardado. El alcance filtrado puede guardar, pero la regla dura no debe permitir exceder el máximo global efectivo.
  - **Horario manual/auto:** contar bloques/`Clase` activas globales del docente en el colegio + bloques nuevos del mismo guardado/plan, sin doble conteo de la celda propia que se actualiza. La verificación debe considerar todas las clases activas, incluyendo otros grupos/sedes/jornadas del mismo colegio.
  - **Unidad:** usar el mismo criterio de slot/bloque en ambos flujos. Evitar `count()` simplista si el mismo POST asigna múltiples bloques al mismo docente; acumular en memoria por docente durante validación.
- **Solapamiento por intervalo:** v1 mínimo: comparar `dia + hora_inicio` para bloques homogéneos. Mejora recomendada en código: si `hora_fin` difiere o hay grillas irregulares, evaluar solapamiento `[inicio, fin)`; no introducir dependencia de BD.
- **No asignar/contar como válidas:** `GrupoMateria` inactivas, GMs sin `docente_id`, docentes inactivos, o horas `<= 0`.

### 3.3 Reglas de negocio y restricciones duras

**Precondiciones de entrada:**
- `GrupoMateria` activas del grupo con `docente_id` válido, docente activo, y `horas_semanales > 0`.
- Grilla: `JornadaBloque` tipo `clase`, activos, ordenados por `orden`, luego `hora_inicio`, de la jornada del grupo.
- **Fallback sin `JornadaBloque`:** si no hay bloques tipo clase, generar grilla determinista por horas de jornada (`hora_inicio` a `hora_fin`, paso 1h) o fallback actual 07:00-18:00 solo si no hay jornada. Marcar contexto como `fallback=true`, mostrar advertencia visible en UI y en resumen de auto-asignación; la generación es posible pero debe reportar menor precisión.

**Restricciones duras (nunca violar):**
1. **Sede/jornada:** solo slots de la jornada/grilla vigente del grupo.
2. **No cruce de docente:** un docente no puede tener dos clases activas solapadas en el mismo colegio en el mismo día.
3. **No sobrecupo de grupo:** máximo una `Clase` activa por celda canónica del grupo.
4. **Límite por GM:** clases activas asignadas a una GM <= `GrupoMateria.horas_semanales`.
5. **Límite docente:** carga global efectiva <= 22 bloques/semana (o límite configurado por constante de negocio; hoy 22).
6. **Consistencia docente-materia:** `Clase.docente_id` debe coincidir con `GrupoMateria.docente_id` vigente.
7. **GM válida:** no crear/contar auto-asignación para GM inactiva, sin docente, docente inactivo o con horas inválidas.

**Cambios de carga académica (política):**
- **GM desactivada / horas reducidas / docente eliminado o cambiado:** no borrar silenciosamente clases en guardado de carga. Registrar inconsistencia y reportarla en UI/resumen (“horario requiere sincronización”).
- **Sincronización de horario con carga:** acción explícita separada (no modal; botón/confirmación inline o POST dedicado). Puede desactivar clases excedentes, clases de GM inactiva o clases cuyo docente ya no coincide, previa vista/resumen de impacto. En v1, preferir reporte + acción explícita; evitar borrado automático.
- **Cambio de docente en GM con clases existentes:** si el docente nuevo no genera cruce, la sincronización explícita puede actualizar `Clase.docente_id`; si genera cruce, no aplicar y reportar conflicto.

### 3.4 Distribución y bloques (reglas precisas)

**Definición de par doble (2h consecutivas):**
- Dos `JornadaBloque` de tipo `clase`, del mismo día, **adyacentes por `orden`** en la grilla efectiva.
- **Sin descanso intermedio:** no puede existir un bloque tipo `descanso/receso` entre ellos en la secuencia de jornada.
- **Contigüidad temporal:** preferente/esperada `bloque1.hora_fin == bloque2.hora_inicio`. Si hay hueco temporal anómalo, no tratar como doble salvo regla explícita; reportar dato de jornada inconsistente.
- **Disponibilidad:** ambas celdas libres para el grupo y sin cruce/solapamiento para el docente.

**Reglas de asignación:**
- **Máximo 1 bloque doble por materia por día.** No asignar dos pares dobles de la misma materia en el mismo día.
- **Objetivo semanal por materia:**
  - `horas_semanales >= 4`: intentar **exactamente 1 par doble semanal** como objetivo preferente; las horas restantes en **días distintos** al día del doble, preferiblemente en slots simples, evitando concentrar la materia en un mismo día.
  - `2 <= horas_semanales <= 3`: intentar **1 par doble preferente cuando sea factible**; si no hay par doble factible, asignar horas simples válidas. Para 3h, la hora restante debe ir en **día distinto** al doble; solo se permite en el mismo día si **no existe ninguna celda simple factible en otro día** cumpliendo restricciones duras, y debe quedar reportada como “excepción por factibilidad”.
  - `horas_semanales == 1`: 1 slot simple.
  - `horas_semanales > capacidad o patrón imposible`: asignar lo factible y reportar faltantes.
- **No forzar cruces:** la preferencia pedagógica nunca justifica violar restricciones duras. Primero factibilidad dura, luego regla de distribución, luego scoring de balance.
- **Distribución de simples:** separar misma materia en días distintos cuando haya alternativa factible; evitar repetir día para la misma materia salvo falta de capacidad.

**Orden determinista (obligatorio):**
- Días: Lun, Mar, Mié, Jue, Vie (orden fijo).
- Bloques: `orden ASC`, luego `hora_inicio ASC`, luego `hora_fin ASC`.
- GMs candidatas: mayor `horas_semanales` pendiente, mayor carga global del docente, menor cantidad de días disponibles, luego `materia.nombre`, `grupo_materia.id`.
- Candidatos de slot: primero dobles factibles (por score), luego simples; empate por día con menor carga del grupo, luego día más alejado del último asignado de la materia, luego orden natural de día/bloque.
- El desempate debe ser total y reproducible; no depender de orden de diccionario/consulta sin `order_by`.

### 3.5 Guardado manual vs. auto-asignación

**Guardado manual (`horario_grupo` POST):**
- Sigue siendo la fuente de ajuste fino.
- **Política de celdas vacías:** al guardar manualmente, una celda enviada como `-- Vacío --` debe interpretarse como “quitar asignación de esa celda para este grupo”. Implementación objetivo: desactivar/eliminar lógicamente la `Clase` activa canónica de ese grupo+día+hora_inicio. Esto evita horarios fantasma; debe implementarse con la identidad canónica de celda.
- Debe validar: identidad canónica de celda, cruce docente externo, límite 22h global por bloques, consistencia GM-docente, GM activa y perteneciente al grupo. Idealmente también advertir/validar exceso sobre `horas_semanales` de la GM.
- No debe modificar celdas de otros grupos.

**Auto-asignación:**
- **Modo `Completar faltantes` (default, no destructivo):** no mueve ni desactiva clases activas existentes del grupo; solo llena celdas vacías hasta cubrir `horas_semanales` por GM válida. Respeta asignaciones manuales previas.
- **Modo `Regenerar` (acción explícita, sin modal):** solo se ejecuta por acción clara del usuario (botón/checkbox confirmado inline con texto de impacto). En v1, **no regenerar destructivamente por adivinación**: si no hay marca confiable de origen/fijado, limitar regeneración a “limpiar celdas auto-generables” bajo regla conservadora o implementar primero una acción explícita de “Limpiar horario del grupo” + “Completar faltantes”. Cualquier borrado masivo debe mostrar resumen previo en pantalla.
- **Resultado:** toda ejecución devuelve resumen: creadas, mantenidas, omitidas, pendientes, conflictos, advertencias (fallback, fuera de grilla, GM inválida, 22h, cruce, sin capacidad).

### 3.6 Integración con Carga Académica

- Al guardar Carga Académica, el **guardado de `GrupoMateria` es la transacción principal**. Si el commit de carga es exitoso, la carga queda guardada aunque falle la auto-asignación de horario.
- **Auto-horario post-guardado:** ejecutar solo como paso separado, **post-commit**, en modo `Completar faltantes`. Debe ser invocado por acción explícita del usuario (p.ej. checkbox inline “Auto-completar horario faltante tras guardar”) o por acción separada en UI; no hacer rollback de carga por fallo de horario.
- **Aislamiento de fallos:** procesar por grupo; error en un grupo no debe deshacer carga ni impedir reporte de otros grupos. Capturar excepciones por grupo y devolver resumen.
- **Dependencias:** recalcular ocupación docente tras cada aplicación exitosa por grupo; no asumir que el estado en memoria sigue válido tras commit parcial externo.
- **Concurrencia:** antes de aplicar, revalidar cruces/22h contra estado actual. Usar transacción corta por grupo/plan. Si se detecta conflicto de concurrencia, no forzar escritura; reportar conflicto. Sin BD nueva, la garantía es aplicativa; documentar riesgo residual.

---

## 4) Diseño técnico propuesto (sin BD inicialmente)

### 4.1 Componentes

1. **Servicio puro de scheduling** (nuevo módulo, ej. `app/services/horario_auto_service.py`):
   - `construir_contexto(grupo_id)`: jornada, bloques clase, GMs activas válidas, clases activas del grupo, ocupación docente global, advertencias.
   - `planificar(grupo_id, modo='completar')`: devuelve plan `crear`, `mantener`, `desactivar` (solo si acción explícita), `conflictos`, `metricas`.
   - `aplicar(plan)`: aplica en transacción corta; revalida invariantes antes de commit.
2. **Integración en rutas:**
   - `guardar_carga_academica`: guarda carga; si se solicitó auto-completar, ejecuta scheduling post-commit por grupos afectados y agrega resumen.
   - `horario_grupo`: POST manual con identidad canónica y soporte de vaciado; acción separada “Auto-completar faltantes”; acción explícita separada para sincronización/regeneración segura.
3. **Validaciones compartidas:** extraer helper de identidad de celda, solapamiento, conteo 22h por bloques, consistencia GM/Clase.

### 4.2 Algoritmo (determinista, greedy con backtracking acotado)

- Construir grilla efectiva y mapa de ocupación por `grupo` y por `docente`.
- Normalizar GMs candidatas: activas, docente activo, horas>0, horas pendientes = `horas_semanales - clases_activas_validas_de_gm`.
- Ordenar GMs con orden determinista total.
- Generar candidatos dobles y simples según reglas 3.4.
- Scoring: factibilidad dura > regla pedagógica > balance diario > separación de días > orden natural.
- Asignar con greedy; backtracking acotado opcional (límite tiempo, p.ej. 2s/grupo, y límite de nodos). Al expirar, devolver mejor plan parcial + conflictos.
- Tras cada asignación en memoria, actualizar ocupación docente/grupo antes de evaluar siguiente candidato.

### 4.3 Invariantes post-aplicación

- No hay dos clases activas del mismo grupo en la misma celda canónica.
- No hay docente con cruce/solapamiento activo en el mismo colegio.
- Ninguna `Clase` activa excede `horas_semanales` de su GM activa válida.
- `Clase.docente_id == GrupoMateria.docente_id` para asignaciones válidas.
- Ninguna clase auto-generada apunta a GM inactiva, sin docente o docente inactivo.
- Segunda ejecución en modo `Completar faltantes`, sin cambios de entrada, produce **0 creaciones** y mismo reporte estable.

---

## 5) Casos borde

- **Grupo sin jornada/bloques:** fallback determinista + advertencia visible.
- **Bloques no contiguos / con descanso:** no formar bloque doble cruzando descanso ni hueco temporal anómalo.
- **Docente compartido entre sedes/jornadas:** cruce por tiempo real en mismo colegio, no por nombre de jornada.
- **Más horas requeridas que capacidad semanal:** asignar lo factible; reportar faltantes.
- **Docente en 22h:** no asignar; reportar.
- **GM sin docente / docente inactivo / horas 0:** ignorar en auto-asignación; reportar pendiente.
- **GM desactivada o horas reducidas:** no borrar silenciosamente; reportar inconsistencia y requerir sincronización explícita.
- **Cambio de docente en GM:** revalidar cruces; sincronización explícita solo si es factible.
- **Celdas vaciadas manualmente:** el guardado manual debe desactivar/quitar la clase canónica del grupo en esa celda.
- **Clases existentes inconsistentes:** duplicados activos en misma celda de grupo, o `existe_previa` legacy por colegio+hora; saneamiento lógico controlado/reportado.
- **Clases fuera de grilla:** reportar; no duplicar.
- **Múltiples grupos guardados a la vez:** procesar por grupo, recalculando ocupación tras cada aplicación.
- **Concurrencia:** revalidar antes de commit; si hay conflicto, no aplicar escritura conflictiva y reportar.
- **Datos legacy:** GMs inactivos/duplicados, clases con `hora_fin` distinta, clases apuntando a GM inactiva.

---

## 6) Criterios de verificación

1. **Unitarias (servicio):** descomposición 4h=>1 doble+2 simples; 5h=>1 doble+3 simples; 3h=>1 doble preferente+1 simple en otro día (o simple si no hay doble factible); 2h=>doble preferente o 2 simples; 1h=>simple. No dos dobles de la misma materia el mismo día. No doble cruzando descanso/hueco. Fallback a simples cuando no hay doble factible.
2. **Identidad de celda:** `existe_previa`/updates nunca cruzan grupos; solo afectan celda canónica del grupo con `Clase.activo=True`.
3. **22h/coherencia:** misma unidad de bloque en carga y horario; carga no aprueba excedente global efectivo; horario no doble-cuenta celda propia.
4. **Integración:** guardar carga no se revierte por fallo de auto-horario; auto-completar post-commit crea solo faltantes; segunda ejecución idempotente.
5. **Regresión manual:** horario permite ajustes, vaciar celda desactiva clase canónica, y no crea cruces.
6. **Casos reales locales:** G64/G65 con carga completa deben generar horario factible según bloques disponibles y ocupación docente.
7. **Observabilidad:** resumen con creadas, mantenidas, omitidas, pendientes, conflictos, advertencias (fallback, fuera de grilla, GM inválida, sin docente, cruce, 22h, sin capacidad, sin doble factible).
8. **Seguridad:** no tocar BD schema; no migraciones; no modales.

---

## 7) Cuándo tocar BD (último recurso extremo, con autorización explícita)

**Regla:** no tocar BD por defecto. Primero agotar solución en código/UI/validación aplicativa/transacciones cortas.

Solo considerar BD si la evidencia demuestra inviabilidad práctica con esquema actual:

- **Unicidad de celda activa por grupo:** hoy no hay `grupo_id` directo en `Clase`; la unicidad real depende de `GrupoMateria`. Alternativa sin BD: validación aplicativa + lock lógico + verificación pre/post commit. Si se requiere garantía fuerte, evaluar migración autorizada (p.ej. columna redundante `grupo_id` con constraint/index único parcial) — **solo con autorización explícita**.
- **Marca de origen/fijado para regeneración segura:** alternativa sin BD: no regenerar destructivo en v1; usar completar faltantes y acciones explícitas.
- **Límite de horas por grado/parametrización:** alternativa UI/configuración existente.
- **Auditoría de generación automática:** alternativa logs de app.

Cualquier cambio de BD debe ser: justificado, con evidencia, script/migración revisada, backup previo, ventana controlada, autorización explícita, y rollback definido.

---

## 8) Entregables de implementación (cuando se autorice código)

1. Corrección prerequisito: identidad canónica de celda en `horario_grupo` (incluyendo vaciado de celda y `existe_previa` por grupo).
2. Servicio `horario_auto_service.py` con tests unitarios de distribución/determinismo.
3. Integración opcional post-guardado en `guardar_carga_academica` (checkbox inline, post-commit, sin rollback de carga).
4. Acción “Auto-completar faltantes” y reporte en `horario_grupo` (sin modal).
5. Validaciones compartidas cruce/solapamiento/22h/unidad de bloque.
6. Documentación operativa y reporte de inconsistencias para admin.

**Riesgo principal:** calidad de datos de bloques/jornadas, ocupación docente existente, y ausencia de constraints de unicidad en BD; se mitiga con identidad canónica aplicativa, revalidación antes de commit, transacciones cortas y reportes claros.
