# Bot Provincias + Presentación — prototipo de prueba

Esta rama no sustituye producción. Mantiene fuera del repositorio tokens, IDs y enlaces. El bot de Presentación sigue en los grupos hasta que el bot unificado esté añadido como administrador y se pruebe allí.

## Flujo y filtro

- Pide país y solo el año. Si la persona cumple 18 este año, pregunta únicamente si ya los cumplió. A menores no les entrega destinos y se guarda el estado `minor_blocked`.
- España elige uno de los 17 territorios auditados; si está activado, recibe el territorial y las difusiones controladas que correspondan. No inventa 52 grupos.
- Los países hispanos requieren grupo propio más Hispanoamérica, pero todos están sembrados como `to_create` o `confirm` y **no se ofrecen**.
- Edad y temáticos están en la semilla pero desactivados hasta confirmación. BOYS marca presentación con foto.
- El bot crea para cada persona un enlace que exige solicitud de unión y caduca en 24 horas. Solo aprueba solicitudes cuyo destino está asignado a esa persona; las demás se rechazan y quedan registradas.
- Cambiar territorio expulsa y desbloquea el anterior. Cambiar edad expulsa y bloquea permanentemente el anterior. Ambas operaciones requieren permiso de restringir miembros y permanecen apagadas por defecto.
- `/stop` desactiva avisos. `/aviso` está limitado a administradores y además necesita `NOTIFICATIONS_ENABLED=true`; en el servicio de prueba debe permanecer en `false`.

## Configuración editable sin redeploy

`groups_config.json` es solo la semilla inicial. En el arranque inserta en PostgreSQL los destinos que no existan. La tabla `destinos` es la fuente operativa: permite editar un destino sin cambiar la lógica ni desplegar. Para habilitar un destino se deben completar en la base:

- `status=controlled`, `enabled=true` y `chat_id` real;
- `filter_mode`, `bot_admin_verified=true` y `can_manage_join_requests=true`;
- para territorio, país, Hispanoamérica y edad: `can_restrict_members=true`.

Si falta alguno, el bot no lo ofrece y el informe debe marcarlo como **sin filtro real**.

## Datos

PostgreSQL crea/usa `usuarios`, `destinos`, `solicitudes_union` y `envios_avisos`. `usuarios` guarda el ID de Telegram, país, territorio, año, rango, grupos asignados, estado, consentimiento de avisos y alta. La conexión admite `DATABASE_URL` o el nombre histórico de Railway `URL_DE_LA_BASE_DE_DATOS`; no crea un servicio de pago. Solo en el servicio aislado de pruebas se permite `TEST_SQLITE_PATH=/tmp/red-gay-test.sqlite3`: es efímera, no contiene datos reales y se descarta al redeploy; no sirve para producción.

## Despliegue de prueba

1. Crea un servicio aislado desde `codex/provincias-rebuild-prototype-20261218`, con un bot de pruebas distinto y una base/esquema de pruebas. No conectes el token de producción.
2. Variables: `BOT_TOKEN`, y una de `DATABASE_URL`/`URL_DE_LA_BASE_DE_DATOS` o (solo para esta prueba aislada) `TEST_SQLITE_PATH=/tmp/red-gay-test.sqlite3`, `GROUPS_CONFIG_PATH=groups_config.json`, `ADMIN_TELEGRAM_IDS`, `MEMBERSHIP_ACTIONS_ENABLED=false`, `NOTIFICATIONS_ENABLED=false`.
3. Usa grupos/cuentas de prueba para alta España, alta hispana, menor, cohorte 18, cambio territorial, cambio de edad y aprobación/rechazo de solicitud.
4. Solo después de que cada destino tenga permiso confirmado, activa las operaciones de membresía en el servicio de prueba. Producción requiere autorización explícita y una revisión separada.

### Reversión

Detén o elimina únicamente el servicio de **prueba**; producción no cambia. Para revertir código, despliega la revisión anterior de ese servicio. No revocar ni cambiar el token de producción desde la rama de prueba.

## Validación local

```text
python -m unittest discover -s tests -v
python -m py_compile bot.py config.py policy.py database.py membership.py
```

En este equipo falta un intérprete Python real, por lo que las pruebas de ejecución quedan pendientes hasta correrlas en Railway o en un entorno Python.
