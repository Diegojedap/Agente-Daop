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
│   ├── core_cliente.py          → Cliente HTTP de DAOP Core (cuentas, tenant, cuota de IA)
│   ├── super_panel.py           → Blueprint del superadmin
│   ├── admin_panel.py           → Blueprint del admin de empresa
│   └── chat_publico.py          → Blueprint del chat público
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

2. **Llenar `.env`:**
   ```
   OPENAI_API_KEY=sk-...
   FLASK_SECRET_KEY=algo-largo-y-aleatorio
   SUPERADMIN_EMAIL=tu@email.com         # opcional
   SUPERADMIN_PASSWORD=algo-fuerte       # opcional
   ```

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

## Tests

```
pip install -r requirements-dev.txt
pytest
```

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
- [ ] Despliegue: Render / Railway + Postgres
