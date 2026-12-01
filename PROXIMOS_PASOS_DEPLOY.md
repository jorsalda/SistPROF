# Próximos pasos — Deploy Supabase (SistPROF)

## 1. Estado actual del proyecto

- Conciliación manual completada al 100% para: `permiso.py`, `alerta.py`, `estudiante.py`, `examen.py`, `docente.py`.
- Código base limpio: eliminados archivos legacy (`*1.py`), duplicidades resueltas (`ProgramacionExamen`), bugs críticos arreglados (`estudiante.grupo`, `docente.documento`).
- Migración consolidada lista: `migrations/versions/cf5d6e0d3ec2_consolidacion_final_pre_deploy.py`, con `downgrade()` seguro y **sin `DROP COLUMN` ni `DELETE` destructivos**:
  - `permisos.activo` → `activo_deprecated` (rename reversible).
  - `examenes.fecha` → `fecha_deprecated` (rename reversible).
  - Docentes 38/39 → `activo=false`, `documento='ELIMINADO_38'`/`'ELIMINADO_39'`, `email='eliminado@temp.com'` (reversible).
  - Documentos duplicados → `DOC-{id}` (reversible a `NULL`).
- Merge de heads realizado: `migrations/versions/109b8e3b3e06_merge_heads_pre_deploy.py`. **Único head actual: `109b8e3b3e06`**.
- La BD local de desarrollo quedó en `83673c2f7a60` (cadena incremental). Si se quiere alinear el historial local sin re-aplicar cambios: `flask db stamp 109b8e3b3e06`.
- Bug conocido: `flask db upgrade/stamp` termina con `exit=1` por doble `app_context` en `migrations/env.py`; la operación sí se aplica y sella. El script de deploy ya lo detecta validando `alembic_version`.
- Columnas `*_deprecated` permanecen en BD y son ignoradas por los modelos; esperar drift de autogenerate por eso.

## 2. Artefactos generados y listos

- `deploy_seguro_supabase.sh` — script de deploy automático, validado con `bash -n`, permisos `chmod +x` aplicados.
  - Variables configurables al inicio (`SUPABASE_HOST`, `SUPABASE_DB`, `SUPABASE_USER`, `MIGRATION_CONSOLIDA`, `MERGE_HEAD`, `BACKUP_DIR`).
  - Pedir confirmación `y/N` y contraseña (sin hardcodear).
  - Backup con `pg_dump --no-owner --no-privileges -Fc` + verificación de tamaño y `pg_restore -l`.
  - `flask db upgrade cf5d6e0d3ec2` → `flask db stamp 109b8e3b3e06`.
  - Consultas post-deploy con colores y timestamps.
- Comandos de backup/restore para Supabase (incluidos en el script):
  ```bash
  pg_dump -h db.xxxxx.supabase.co -p 5432 -U postgres -d postgres -Fc \
    --no-owner --no-privileges -f backup_pre_deploy_$(date +%Y%m%d_%H%M%S).dump

  pg_restore -h db.xxxxx.supabase.co -p 5432 -U postgres -d postgres \
    --clean --if-exists --no-owner --no-privileges backup_pre_deploy_*.dump
  ```

## 3. Próximo paso inmediato (al reabrir)

- **NO volver a conciliar modelos ya validados.**
- Editar solo si hace falta `SUPABASE_HOST` en `deploy_seguro_supabase.sh`.
- Ejecutar en terminal local: `./deploy_seguro_supabase.sh`.
- Verificar la salida del script y las consultas post-deploy (`docentes.documento NULL = 0`, renombres presentes, `alembic_version = 109b8e3b3e06`).
- Si el deploy falla, restaurar con el `.dump` generado automáticamente en `./backups_deploy/`.

## 4. Reglas de trabajo establecidas

- Nunca ejecutar nada en Supabase sin backup previo verificado.
- Usar siempre revisiones explícitas de Alembic: `cf5d6e0d3ec2` para `upgrade`, `109b8e3b3e06` para `stamp`. No hacer `flask db upgrade` a secas mientras existan dos ramas en el historial.
- Mantener enfoque de "solo lectura y reporte" hasta aprobación explícita.
- Recortar cualquier autogenerate a las únicas tablas en trabajo; ignorar drift ajeno.
- No tocar lógica de negocio ni nombres de relaciones.

## 5. Contextos críticos recordatorios

- Usuario: Jorge. Prefiere instrucciones paso a paso, diagnóstico previo y cero adivinanzas. Reportar primero, proponer después, esperar aprobación.
- SistPROF es SaaS para colegios colombianos; la integridad de datos es prioridad absoluta.
- Flujo de trabajo: **Local → Git → Supabase**. Nunca deploy ciego.
- Conexión local: `postgresql://postgres:Je03Sh26@localhost:5432/SistPROF` (`DATABASE_URL` en `.env`).
- `PGPASSWORD='Je03Sh26' psql -h localhost -U postgres -d SistPROF` para verificaciones locales.
- Estado de datos local: 35 docentes, 0 documentos/email nulos, 0 duplicados; 14 estudiantes quedaron sin tutor por la decisión aprobada sobre ids 38/39 (en la consolidada final esos docentes se conservan inactivos).
