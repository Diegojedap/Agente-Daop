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
│   ├── acciones.py              → Herramientas (abrir apps, URLs, YouTube, etc.)
│   ├── cerebro.py               → GPT + tool use, multi-tenant, persistencia
│   ├── db.py                    → Modelos SQLAlchemy
│   ├── auth.py                  → Login + decoradores de rol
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
   Por defecto: `admin@daop.local` / `daop1234` (¡cámbialo!).

4. **Arrancar:**
   ```
   python app.py
   ```

5. **Abrir** http://localhost:5000 → te lleva al login.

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
- [ ] Métricas: tokens consumidos, costo por tenant
- [ ] Facturación / planes
- [ ] RAG real (embeddings) para bases de conocimiento grandes
- [ ] Tools por tenant (qué herramientas puede usar el bot de cada empresa)
- [ ] Despliegue: Render / Railway + Postgres
