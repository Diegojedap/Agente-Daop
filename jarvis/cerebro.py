"""Cerebro de DAOP — GPT con tool use, multi-tenant.

Cada conversación está atada a un tenant (con su propio prompt y base de conocimiento)
y se persiste en la DB. Las herramientas del PC sólo se exponen si el tenant las habilita
(por ahora se exponen siempre — control fino vendrá después)."""
import json
import os
from datetime import datetime
from typing import List

from openai import OpenAI

from jarvis import acciones
from jarvis.db import Conversation, Message, Tenant, db

MODEL = "gpt-5-mini"
MAX_TOOL_TURNS = 6
MAX_HISTORIAL = 60  # mensajes que enviamos al modelo (no afecta lo guardado)

# Tope diario de mensajes por tenant en el chat público (protección de presupuesto).
# Se usa cuando el tenant no define su propio daily_msg_cap.
DAILY_MSG_CAP_DEFAULT = int(os.getenv("DAOP_DAILY_MSG_CAP", "200"))

# Precios USD por 1M tokens. Ajusta según tarifa real en https://openai.com/api/pricing/
# Defaults pensados para gpt-5-mini (revisar antes de facturar a clientes).
PRECIO_INPUT_USD_POR_1M = float(os.getenv("PRECIO_INPUT_USD_POR_1M", "0.25"))
PRECIO_OUTPUT_USD_POR_1M = float(os.getenv("PRECIO_OUTPUT_USD_POR_1M", "2.00"))


def calcular_costo_usd(prompt_tokens: int, completion_tokens: int) -> float:
    return (
        prompt_tokens * PRECIO_INPUT_USD_POR_1M / 1_000_000
        + completion_tokens * PRECIO_OUTPUT_USD_POR_1M / 1_000_000
    )


_client = None


def _get_client():
    global _client
    if _client is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError(
                "Falta OPENAI_API_KEY en .env. "
                "Consigue una en https://platform.openai.com/api-keys"
            )
        _client = OpenAI(api_key=api_key)
    return _client


def _tools_openai():
    return [
        {
            "type": "function",
            "function": {
                "name": h["name"],
                "description": h["description"],
                "parameters": h["input_schema"],
            },
        }
        for h in acciones.HERRAMIENTAS
    ]


def _system_prompt(tenant: Tenant) -> str:
    base = tenant.system_prompt or ""
    if tenant.knowledge_base:
        base += (
            "\n\n--- Información de la empresa (úsala como tu conocimiento principal) ---\n"
            + tenant.knowledge_base
        )
    return base


def cap_diario(tenant: Tenant) -> int:
    """Tope diario efectivo del tenant (su valor propio o el default de entorno)."""
    return tenant.daily_msg_cap if tenant.daily_msg_cap is not None else DAILY_MSG_CAP_DEFAULT


def dentro_de_presupuesto(tenant: Tenant) -> bool:
    """Verifica y consume el cupo diario de mensajes del tenant (reseteo por día UTC).

    Si hay cupo disponible incrementa el contador y devuelve True.
    Si ya se alcanzó el tope, NO incrementa y devuelve False (el llamador responde 429).
    """
    hoy = datetime.utcnow().date()
    if tenant.msg_count_date != hoy:
        tenant.msg_count_today = 0
        tenant.msg_count_date = hoy

    if (tenant.msg_count_today or 0) >= cap_diario(tenant):
        db.session.commit()  # persistir el reset de fecha si lo hubo
        return False

    tenant.msg_count_today = (tenant.msg_count_today or 0) + 1
    db.session.commit()
    return True


def obtener_o_crear_conversacion(tenant: Tenant, session_token: str | None) -> Conversation:
    """Recupera la conversación por token o crea una nueva para el tenant."""
    if session_token:
        conv = db.session.execute(
            db.select(Conversation).where(
                Conversation.session_token == session_token,
                Conversation.tenant_id == tenant.id,
            )
        ).scalar_one_or_none()
        if conv:
            return conv

    conv = Conversation(tenant_id=tenant.id, session_token=Conversation.nuevo_token())
    db.session.add(conv)
    db.session.commit()
    return conv


def reiniciar_conversacion(conv: Conversation):
    """Borra los mensajes pero conserva la conversación (mismo token)."""
    for m in conv.messages:
        db.session.delete(m)
    db.session.commit()


def _historial_para_modelo(conv: Conversation, system: str) -> List[dict]:
    """Construye la lista de messages para OpenAI a partir de los mensajes guardados."""
    msgs = [{"role": "system", "content": system}]
    for m in conv.messages[-MAX_HISTORIAL:]:
        if m.role == "assistant":
            entry = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls_json:
                try:
                    entry["tool_calls"] = json.loads(m.tool_calls_json)
                except json.JSONDecodeError:
                    pass
            msgs.append(entry)
        elif m.role == "tool":
            msgs.append(
                {"role": "tool", "tool_call_id": m.tool_call_id or "", "content": m.content or ""}
            )
        else:  # user
            msgs.append({"role": "user", "content": m.content or ""})
    return msgs


def responder(tenant: Tenant, conv: Conversation, texto_usuario: str) -> str:
    """Procesa un mensaje del usuario para un tenant y devuelve la respuesta."""
    client = _get_client()

    db.session.add(Message(conversation_id=conv.id, role="user", content=texto_usuario))
    db.session.commit()

    system = _system_prompt(tenant)
    respuesta_final = ""

    for _ in range(MAX_TOOL_TURNS):
        response = client.chat.completions.create(
            model=MODEL,
            messages=_historial_para_modelo(conv, system),
            tools=_tools_openai(),
        )
        msg = response.choices[0].message

        tool_calls_payload = None
        if msg.tool_calls:
            tool_calls_payload = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in msg.tool_calls
            ]

        usage = getattr(response, "usage", None)
        db.session.add(
            Message(
                conversation_id=conv.id,
                role="assistant",
                content=msg.content or "",
                tool_calls_json=json.dumps(tool_calls_payload) if tool_calls_payload else None,
                prompt_tokens=getattr(usage, "prompt_tokens", None) if usage else None,
                completion_tokens=getattr(usage, "completion_tokens", None) if usage else None,
            )
        )
        db.session.commit()

        if not msg.tool_calls:
            respuesta_final = (msg.content or "").strip()
            break

        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            salida = acciones.ejecutar(tc.function.name, args)
            db.session.add(
                Message(
                    conversation_id=conv.id,
                    role="tool",
                    content=salida,
                    tool_call_id=tc.id,
                )
            )
        db.session.commit()
    else:
        respuesta_final = "He alcanzado el límite de pasos. ¿Puedes reformular?"

    return respuesta_final or "Hecho."
