# CLAUDE.md

Guía para trabajar en **Agente DAOP**, el producto del ecosistema DAOP: asistente de IA para pymes, multi-tenant y white-label. Cada empresa tiene su marca, su prompt, su base de conocimiento y un chat público `/c/<slug>`. Código, comentarios, commits y PR en español.

**Contexto del ecosistema** (productos, repos, precios, agentes autónomos, pendientes): [docs/ECOSISTEMA.md de DAOP-Core](https://github.com/Diegojedap/DAOP-Core/blob/main/docs/ECOSISTEMA.md). Léelo al empezar una sesión.

## Comandos (Windows + PowerShell)

```powershell
pip install -r requirements-dev.txt   # incluye daop-core-client desde Git (requiere git)
copy .env.example .env                # y rellena OPENAI_API_KEY, FLASK_SECRET_KEY…
python app.py --bootstrap             # crea tablas y el superadmin (SUPERADMIN_EMAIL/PASSWORD)
python app.py                         # http://localhost:5000
pytest                                # SQLite por defecto; PostgreSQL con TEST_DATABASE_URL y TEST_POSTGRES_URL
docker compose up -d                  # PostgreSQL local en el puerto 5433
```

## Arquitectura

- `app.py`: app factory de Flask y bootstrap. Blueprints en `jarvis/`:
  - `super_panel.py`: superadmin;
  - `admin_panel.py`: admin de empresa (branding, prompt, conocimiento, conversaciones);
  - `chat_publico.py`: chat sin login.
- `jarvis/cerebro.py`: llamada a OpenAI (tool use, persistencia, tope diario). `jarvis/herramientas.py`: herramientas del modelo (hoy ninguna).
- `jarvis/db.py`: modelos SQLAlchemy. Las columnas nuevas se añaden a `migrar_schema()`; no hay Alembic.
- **DAOP Core es opcional** y se activa con `DAOP_CORE_URL`. Solo se habla con Core a través del SDK `daop-core-client`, en `jarvis/core_cliente.py`. Nunca llames a Core a mano.
  - Con Core: login, empresas, módulo `agente` y cuota de IA vienen de Core.
  - El chat consulta la cuota antes de llamar al modelo y registra el consumo después.
  - Core caído → 503; el modelo no se llama sin poder controlar la cuota.
- `jarvis/panel_api.py`: resumen agregado para el panel de dirección de Core (`DAOP_PANEL_KEY`).
- Cuota agotada → 429 con un mensaje al visitante.

## Reglas

- `.env` nunca en Git. **El repositorio es público**: ningún secreto, dato real de clientes ni ejemplo con valores reales.
- `tenant_id` sale de la sesión o del slug validado, nunca del cuerpo de la petición.
- La landing (daop-web) promete WhatsApp, pero aún no está implementado: no afirmes que existe.
- No toques la rama `endurecimiento-piloto`.
- Git: rama → PR → el dueño decide la fusión. Mensajes multilínea con `git commit -F archivo`.
