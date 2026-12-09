"""Chat público con branding por tenant — la cara que ven los clientes finales.

Con DAOP Core (``DAOP_CORE_URL``) la empresa debe estar vinculada a un tenant de Core
activo cuyo plan incluya el módulo del Agente; antes de cada llamada al modelo se
consulta la cuota de IA del plan y después se reporta el consumo real.
"""
import os

from flask import Blueprint, abort, current_app, jsonify, render_template, request

from jarvis import cerebro
from jarvis import core_cliente as core
from jarvis.db import Tenant, db

# Longitud máxima de un mensaje del visitante (protege presupuesto y contexto)
MAX_TEXTO = 2000

# Tokens que se piden a Core antes de responder (estimación de un turno completo)
TOKENS_ESTIMADOS = int(os.getenv("DAOP_CORE_TOKENS_ESTIMADOS", "3000"))

NO_DISPONIBLE = {
    "error": "error_interno",
    "respuesta": "El asistente no está disponible en este momento. "
                 "Intenta de nuevo en unos minutos.",
}


def _tenant_por_slug(slug: str) -> Tenant:
    t = db.session.execute(db.select(Tenant).where(Tenant.slug == slug)).scalar_one_or_none()
    if not t or not t.activo:
        abort(404)
    if core.integrado():
        try:
            disponible = core.tenant_disponible(t.core_tenant_id)
        except core.CoreNoDisponible:
            current_app.logger.error("DAOP Core no responde (chat de %s)", slug)
            abort(503)
        if not disponible:
            abort(404)
    return t


def crear_blueprint(limiter=None) -> Blueprint:
    bp = Blueprint("chat", __name__, url_prefix="/c")

    # Rate limiting por IP en el endpoint de chat (si se pasa un limiter).
    aplicar_limite = limiter.limit("20 per minute") if limiter else (lambda f: f)

    @bp.route("/<slug>")
    def chat(slug):
        t = _tenant_por_slug(slug)
        return render_template("chat/chat.html", tenant=t)

    @bp.route("/<slug>/api/instruccion", methods=["POST"])
    @aplicar_limite
    def instruccion(slug):
        t = _tenant_por_slug(slug)
        data = request.get_json() or {}
        texto = (data.get("texto") or "").strip()
        token = data.get("session") or None

        if not texto:
            return jsonify({"respuesta": "No escribiste nada."}), 400
        if len(texto) > MAX_TEXTO:
            return jsonify({
                "error": "mensaje_largo",
                "respuesta": f"El mensaje es demasiado largo (máximo {MAX_TEXTO} caracteres).",
            }), 400

        # Tope de presupuesto: se verifica ANTES de llamar a GPT para no quemar tokens.
        if not cerebro.dentro_de_presupuesto(t):
            return jsonify({
                "error": "limite_diario",
                "respuesta": "Este asistente alcanzó su límite de mensajes por hoy. "
                             "Vuelve a intentarlo mañana.",
            }), 429

        al_consumir = None
        if core.integrado():
            # Cuota mensual de IA del plan en Core (el tope diario queda como freno)
            try:
                permitido = core.hay_cuota(t.core_tenant_id, TOKENS_ESTIMADOS)
            except (core.CoreNoDisponible, core.ErrorCore):
                current_app.logger.error("No se pudo consultar la cuota en Core (%s)", slug)
                return jsonify(NO_DISPONIBLE), 503
            if not permitido:
                return jsonify({
                    "error": "cuota_agotada",
                    "respuesta": "Este asistente alcanzó su límite de uso del plan. "
                                 "Contacta a la empresa por otro medio.",
                }), 429

            def al_consumir(prompt_tokens: int, completion_tokens: int) -> None:
                core.registrar_consumo(
                    t.core_tenant_id, prompt_tokens, completion_tokens, cerebro.MODEL,
                    cerebro.calcular_costo_usd(prompt_tokens, completion_tokens),
                )

        conv = cerebro.obtener_o_crear_conversacion(t, token)

        try:
            respuesta = cerebro.responder(t, conv, texto, al_consumir=al_consumir)
        except Exception:
            # El detalle va al log del servidor; al visitante nunca se le muestran
            # excepciones (podrían revelar configuración, rutas o claves).
            current_app.logger.exception("Error respondiendo en el chat de %s", slug)
            return jsonify(NO_DISPONIBLE), 503

        return jsonify({"respuesta": respuesta, "session": conv.session_token})

    @bp.route("/<slug>/api/reiniciar", methods=["POST"])
    @aplicar_limite
    def reiniciar(slug):
        t = _tenant_por_slug(slug)
        data = request.get_json() or {}
        token = data.get("session")
        if token:
            conv = cerebro.obtener_o_crear_conversacion(t, token)
            cerebro.reiniciar_conversacion(conv)
        return jsonify({"status": "ok"})

    return bp
