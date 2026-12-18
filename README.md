# Red Gay España

Servicio independiente en Railway. Rama redgaybot-release. Dejar main, el bot anterior y Presentación intactos.

1. Un solo proceso Python 3.12 con python bot.py. Añadir volumen nuevo y exclusivo en /data. Definir RGE_SQLITE_PATH=/data/rge.sqlite3. No heredar variables de PostgreSQL, ni ficheros, ni usuarios de otros servicios.
2. Configurar BOT_TOKEN únicamente en Variables de este servicio. La identidad se valida al arrancar. Dejar NOTIFICATIONS_ENABLED y MEMBERSHIP_ACTIONS_ENABLED en false. El comando de difusión está desconectado.
3. La primera ejecución inicializa destinos desde groups_config.json sin sobrescribir cambios posteriores. La cobertura territorial contiene nombres de provincias o zonas y no identificadores de chat. El menú admite exclusivamente las coberturas auditadas. Los países sin grupo y los destinos pendientes no ofrecen enlaces.
4. Antes de activar la gestión, verificar permisos con el nuevo bot en un grupo aislado y confirmar la identidad del chat. En la tabla destinos del volumen propio se requieren chat_id, status controlled, enabled, filter_mode join_request, bot_admin_verified, can_manage_join_requests y para destinos con cambios can_restrict_members. No activar en grupos reales durante la validación. Solicitud de alta con caducidad de 24 horas. Comprobar asignación y registro de decisiones. Transiciones al completar el perfil. La migración anual automática sigue pendiente.
5. Validar sin credenciales con python -m unittest -v test_offline. Los dobles de prueba no conectan con Telegram. Antes de la apertura se necesita prueba real de permisos, acceso y cambios.

Para revertir, parar solo redgaybot en Railway. Preservar el volumen y volver a la revisión verificada del mismo servicio. Mantener el servicio apagado si no existe revisión anterior. No divulgar registros ni datos de usuarios.
