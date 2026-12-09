"""Resumen agregado del Agente para el panel de dirección de DAOP Core.

``GET /api/panel/resumen?dias=7|30|90`` con la cabecera ``X-Panel-Key``. Core lo
consulta servidor a servidor (``AGENTE_URL`` + ``AGENTE_PANEL_KEY``) y lo pinta
en ``/panel``. Solo devuelve conteos y nombres de empresas: ningún mensaje,
sesión ni dato de visitantes.

Si ``DAOP_PANEL_KEY`` no está definida el endpoint no existe (404). La clave se
compara en tiempo constante y debe tener al menos 32 caracteres.
"""
import hmac
import os
from datetime import datetime, timedelta

from flask import Blueprint, abort, jsonify, request

from jarvis.cerebro import calcular_costo_usd
from jarvis.db import Conversation, Message, Tenant, db

RANGOS_DIAS = (7, 30, 90)
MIN_CLAVE = 32


def _clave() -> str:
    return os.getenv("DAOP_PANEL_KEY", "")


def validar_config(debug: bool) -> None:
    """Fuera de desarrollo no se arranca con una clave corta: protege datos del negocio."""
    clave = _clave()
    if clave and len(clave) < MIN_CLAVE and not debug:
        raise RuntimeError(f"DAOP_PANEL_KEY debe tener al menos {MIN_CLAVE} caracteres.")


def resumen(dias: int) -> dict:
    desde = datetime.utcnow() - timedelta(days=dias)
    conversaciones = db.session.execute(
        db.select(db.func.count(Conversation.id)).where(Conversation.created_at >= desde)
    ).scalar() or 0
    mensajes = db.session.execute(
        db.select(db.func.count(Message.id))
        .where(Message.role == "user", Message.created_at >= desde)
    ).scalar() or 0
    prompt, completion = db.session.execute(
        db.select(
            db.func.coalesce(db.func.sum(Message.prompt_tokens), 0),
            db.func.coalesce(db.func.sum(Message.completion_tokens), 0),
        ).where(Message.created_at >= desde)
    ).one()
    activas = db.session.execute(
        db.select(db.func.count(Tenant.id)).where(Tenant.activo.is_(True))
    ).scalar() or 0
    por_empresa = db.session.execute(
        db.select(Tenant.nombre, db.func.count(Conversation.id))
        .join(Conversation, Conversation.tenant_id == Tenant.id)
        .where(Conversation.created_at >= desde)
        .group_by(Tenant.id, Tenant.nombre)
        .order_by(db.func.count(Conversation.id).desc(), Tenant.nombre)
    ).all()
    return {
        "dias": dias,
        "conversaciones": int(conversaciones),
        "mensajes_visitantes": int(mensajes),
        "tokens": int(prompt) + int(completion),
        "costo_usd": round(calcular_costo_usd(int(prompt), int(completion)), 4),
        "empresas_activas": int(activas),
        "empresas_con_actividad": len(por_empresa),
        "top_empresas": [
            {"empresa": nombre, "conversaciones": int(n)} for nombre, n in por_empresa[:5]
        ],
    }


def crear_blueprint(limiter) -> Blueprint:
    bp = Blueprint("panel_api", __name__, url_prefix="/api/panel")

    @bp.route("/resumen")
    @limiter.limit("30 per minute")
    def ver_resumen():
        clave = _clave()
        if not clave:
            abort(404)
        enviada = request.headers.get("X-Panel-Key", "")
        if not hmac.compare_digest(enviada.encode(), clave.encode()):
            return jsonify({"error": "no_autorizado"}), 401
        try:
            dias = int(request.args.get("dias", "30"))
        except ValueError:
            dias = 0
        if dias not in RANGOS_DIAS:
            return jsonify({"error": "rango_no_valido", "rangos": list(RANGOS_DIAS)}), 422
        respuesta = jsonify(resumen(dias))
        respuesta.headers["Cache-Control"] = "no-store"
        return respuesta

    return bp
