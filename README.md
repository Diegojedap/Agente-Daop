# DAOP — SaaS multi-tenant de asistentes con IA

Plataforma white-label para vender asistentes virtuales con IA a empresas. Cada empresa
(tenant) tiene su propia marca, su propio prompt, su propia base de conocimiento y un
link público que comparte con sus clientes.

## Roles

- **Superadmin** (tú): crea empresas, gestiona estado, ve todas las cuentas.
- **Admin de empresa**: edita branding, prompt del bot, base de conocimiento; ve conversaciones.
- **Usuario final** (cliente de tu cliente): entra al chat por link público (`/c/<slug>`), sin login.

## Estructura

```
jarvis/
├── app.py                       → App factory, bootstrap
├── .env                         → Secretos (NO subir a Git)
├── requirements.txt
├── instance/
│   └── jarvis.db                → SQLite (autogenerada)
├── jarvis/
│   ├── herramientas.py          → Herramientas seguras para el modelo (hoy ninguna)
│   ├── cerebro.py               → GPT + tool use, multi-tenant, persistencia, tope diario
│   ├── db.py                    → Modelos SQLAlchemy
│   ├── auth.py                  → Login (local o DAOP Core) + decoradores de rol
│   ├── core_cliente.py          → Integración con DAOP Core vía SDK daop-core-client (cuentas, tenant, cuota de IA)
│   ├── panel_api.py             → Resumen agregado para el panel de dirección de Core
│   ├── super_panel.py           → Blueprint del superadmin
│   ├── admin_panel.py           → Blueprint del admin de empresa
│   └── chat_publico.py          → Blueprint del chat público
├── scripts/
│   └── migrar_a_postgres.py     → Copia única de datos SQLite → PostgreSQL
├── docker-compose.yml           → PostgreSQL para desarrollo local (puerto 5433)
├── templates/
│   ├── base.html, login.html
│   ├── super/                   → dashboard, tenant_form
│   ├── admin/                   → dashboard, branding, prompt, conversaciones
│   └── chat/                    → chat público con branding dinámico
└── static/
    └── style.css
```

## Cómo correr

1. **Instalar dependencias:**
   ```
   pip install -r requirements.txt
   ```
   Requiere `git`: el cliente de DAOP Core ([daop-core-client](https://github.com/Diegojedap/daop-sdk-python)) se instala desde su repositorio con una versión fija.

2. **Llenar `.env`:**
   ```
   OPENAI_API_KEY=sk-...
   FLASK_SECRET_KEY=algo-largo-y-aleatorio
   SUPERADMIN_EMAIL=tu@email.com         # opcional
   SUPERADMIN_PASSWORD=algo-fuerte       # opcional
   ```

   Base de datos: sin `DATABASE_URL` usa SQLite en `instance/jarvis.db` (solo desarrollo).
   Para PostgreSQL en local: `docker compose up -d` y
   `DATABASE_URL=postgresql://daop_agente:daop_agente_local@localhost:5433/daop_agente`.

3. **Bootstrap inicial** (crea DB + superadmin):
   ```
   python app.py --bootstrap
   ```
   Define `SUPERADMIN_EMAIL` y `SUPERADMIN_PASSWORD`. Solo con `FLASK_DEBUG=1` se admite la
   contraseña de desarrollo `daop1234`; en producción el bootstrap se niega a usarla.

4. **Arrancar:**
   ```
   python app.py
   ```

5. **Abrir** http://localhost:5000 → te lleva al login.

## Producción con Docker

```
docker build -t daop-agente .
docker run --rm --env-file .env daop-agente python app.py --bootstrap   # una vez
docker run -d --env-file .env -p 8000:8000 -v agente_logos:/app/static/uploads daop-agente
```

- Sirve con **gunicorn** (`WEB_CONCURRENCY` procesos, 2 por defecto). Con más de uno, pon el rate limit en Redis (`RATELIMIT_STORAGE_URI=redis://…`).
- `GET /health` responde 200 si la app y la base de datos están bien (503 si la BD no responde). Lo usan el `HEALTHCHECK` de la imagen y el proxy.
- Los logos se guardan en `static/uploads`: móntalo como volumen.
- El despliegue completo (Core + Agente + sitio + HTTPS + copias) está en el repositorio [daop-infra](https://github.com/Diegojedap/daop-infra).

## Tests

```
pip install -r requirements-dev.txt
pytest
```

Por defecto corren sobre SQLite. Contra PostgreSQL (dos BD vacías y desechables):

```
TEST_DATABASE_URL=postgresql://usuario:clave@localhost:5433/agente_test \
TEST_POSTGRES_URL=postgresql://usuario:clave@localhost:5433/agente_destino pytest
```

La CI (`.github/workflows/ci.yml`) corre la suite en los dos motores.

## Base de datos: PostgreSQL en producción

- `DATABASE_URL` admite el formato de Render/Heroku (`postgres://…`); se usa el driver `psycopg` 3 con
  `pool_pre_ping` (descarta conexiones cortadas). Fuera de desarrollo, SQLite genera una advertencia:
  no admite varios procesos ni copias de seguridad en caliente.
- Tablas nuevas: `python app.py --bootstrap` (o al arrancar). Columnas nuevas de un modelo: se añaden
  a `migrar_schema()` en `jarvis/db.py`, que funciona en SQLite y PostgreSQL. Para cambios mayores
  (renombrar, cambiar tipos) conviene adoptar Alembic.
- **Pasar una instalación existente de SQLite a PostgreSQL** (una vez, con la app detenida):

  ```
  python -m scripts.migrar_a_postgres --origen sqlite:///instance/jarvis.db \
      --destino postgresql://usuario:clave@host:5432/daop_agente
  ```

  Copia empresas, usuarios, conversaciones y mensajes conservando los IDs, ajusta las secuencias,
  compara los conteos y lo hace todo en una transacción (si falla, el destino queda vacío). Se niega
  si el destino ya tiene datos. Luego apunta `DATABASE_URL` al destino y guarda el `.db` como respaldo.
- Los logos siguen en disco (`static/uploads/logos`): en plataformas con disco efímero o varias
  réplicas hay que montar un volumen persistente o moverlos a almacenamiento de objetos.

## Integración con DAOP Core

Opcional: se activa con `DAOP_CORE_URL` (variables en `.env.example`). Requiere DAOP Core ≥ 1.4.0.

| Qué | Sin Core | Con Core |
|---|---|---|
| Login del panel | usuarios locales (`users`) | cuenta de Core: SUPER_ADMIN → superadmin; PROPIETARIO, SOCIO, ADMIN_EMPRESA, ADMIN_GENERAL → admin de su empresa |
| Administradores | los crea el superadmin | se invitan en Core (`POST /usuarios`) |
| Empresa del chat | `tenants.activo` | además: vinculada a un tenant de Core (`core_tenant_id`) activo cuyo plan incluye el módulo `DAOP_CORE_MODULO` |
| Presupuesto de IA | tope diario de mensajes | cuota mensual de tokens del plan (`/servicios/.../quotas/check` antes y `/consume` después de cada llamada al modelo); el tope diario queda como freno anti-abuso |
| Autorización de datos (Ley 1581) | — | si Core la marca pendiente, el panel pide aceptarla y la registra en Core |

Puesta en marcha:

1. En Core: crea el módulo (`POST /modulos` con `codigo: agente`), inclúyelo en los planes que lo vendan y añade `agente:<clave>` a `SERVICE_API_KEYS`.
2. En el Agente: `DAOP_CORE_URL` (https) y `DAOP_CORE_SERVICE_KEY=<clave>`.
3. Entra con un SUPER_ADMIN de Core y, en cada empresa, rellena **ID del tenant en DAOP Core**.

Detalles:

- La sesión guarda los tokens de Core (cookie firmada, `HttpOnly`) y se revalida contra Core cada `DAOP_CORE_REVALIDAR` s (60): usuario desactivado, empresa suspendida o autorización revocada cierran el acceso. El access caducado se renueva con el refresh rotativo; `Salir` revoca el refresh en Core.
- Si Core no responde, el chat devuelve `503` (no se llama al modelo sin poder controlar la cuota) y el panel pide volver a entrar.
- Un consumo que no se pudo reportar a Core queda en el log (`Consumo NO registrado`) para conciliarlo.
- Todo el login pasa por la IP del Agente: el límite de Core por IP (`RATE_LIMIT_LOGIN_IP`, 20/min) es compartido por todos los administradores. El Agente limita además por IP real (10/min).
- La clave de servicio vale para cualquier tenant: solo en el servidor, nunca en el navegador.
- Los visitantes del chat no son usuarios de Core: sus conversaciones siguen en la BD del Agente.

### Panel de dirección de Core

El panel `/panel` de Core (≥ 1.5.0) muestra la actividad del Agente. Core consulta `GET /api/panel/resumen?dias=7|30|90` con la cabecera `X-Panel-Key`:

1. Genera una clave aleatoria de al menos 32 caracteres.
2. En el Agente: `DAOP_PANEL_KEY=<clave>`.
3. En Core: `AGENTE_URL=<url del Agente>` y `AGENTE_PANEL_KEY=<la misma clave>`.

Devuelve solo conteos (conversaciones, mensajes de visitantes, tokens, costo, empresas activas y con actividad) y el top 5 de empresas por conversaciones; nunca mensajes ni sesiones. Sin `DAOP_PANEL_KEY` el endpoint responde `404`; con una clave incorrecta, `401`. Límite: 30 peticiones por minuto.

## Seguridad

- El chat `/c/<slug>` es **público** y el texto del visitante puede manipular al modelo
  (prompt injection). Solo se registran en `jarvis/herramientas.py` herramientas que se
  ejecutan en el servidor sobre datos del propio tenant: **nunca** comandos del sistema,
  archivos o URLs arbitrarias. Las acciones de escritorio de la versión inicial se retiraron.
- Errores del modelo: al visitante se le muestra un mensaje genérico; el detalle va al log.
- Login limitado a 10 intentos/minuto por IP; `next` solo acepta rutas internas.
- Rate limiting: con varios workers configura `RATELIMIT_STORAGE_URI` (Redis).
- Cookies de sesión `HttpOnly`, `SameSite=Lax` y `Secure` fuera de desarrollo.
- Privacidad (Ley 1581): el chat avisa que guarda los mensajes y enlaza `DAOP_POLITICA_URL`.

## Flujo típico de uso

1. Entra como superadmin → crea una empresa (ej: "Clínica Dental Sonrisa", slug `sonrisa`).
2. Configura su prompt, branding y base de conocimiento.
3. Crea un admin para esa empresa (su propio email + contraseña).
4. Comparte el link `https://tu-servidor/c/sonrisa` con la clínica.
5. Sus pacientes entran a ese link y conversan con el bot — branded como la clínica.
6. La clínica entra a `/admin` con sus credenciales y ve sus propias conversaciones.

## Próximos pasos

- [ ] Subir logo de cada empresa (upload de imagen)
- [ ] WhatsApp Business por tenant
- [x] Métricas: tokens consumidos, costo por tenant
- [x] Facturación / planes (vía DAOP Core)
- [ ] RAG real (embeddings) para bases de conocimiento grandes
- [ ] Tools por tenant (qué herramientas puede usar el bot de cada empresa)
- [ ] Despliegue: Render / Railway (PostgreSQL ya soportado)
