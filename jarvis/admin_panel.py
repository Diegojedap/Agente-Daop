"""Panel del admin de cada empresa."""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField
from wtforms import StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional, Regexp

from jarvis import uploads
from jarvis.auth import admin_required
from jarvis.cerebro import PRECIO_INPUT_USD_POR_1M, PRECIO_OUTPUT_USD_POR_1M, calcular_costo_usd
from jarvis.db import Conversation, Message, Tenant, db


# Los colores se insertan en el CSS del chat público: solo #RRGGBB
COLOR_HEX = Regexp(r"^#[0-9a-fA-F]{6}$", message="Usa un color #RRGGBB.")


class BrandingForm(FlaskForm):
    nombre = StringField("Nombre", validators=[DataRequired(), Length(max=120)])
    color_primario = StringField("Color primario", validators=[DataRequired(), COLOR_HEX])
    color_secundario = StringField("Color secundario", validators=[DataRequired(), COLOR_HEX])
    bienvenida = StringField("Mensaje de bienvenida", validators=[Length(max=500)])
    logo = FileField(
        "Logo (PNG, JPG, WEBP, GIF, máx 2MB)",
        validators=[FileAllowed(["png", "jpg", "jpeg", "webp", "gif"], "Solo imágenes.")],
    )
    quitar_logo = SubmitField("Quitar logo")


class PromptForm(FlaskForm):
    system_prompt = TextAreaField("Instrucciones del bot", validators=[DataRequired()])
    knowledge_base = TextAreaField("Base de conocimiento", validators=[Optional()])


def _mi_tenant() -> Tenant:
    if current_user.is_super:
        tenant_id = request.args.get("tenant", type=int)
        if tenant_id:
            return db.get_or_404(Tenant, tenant_id)
        abort(400, "El superadmin debe pasar ?tenant=ID")
    if not current_user.tenant_id:
        abort(403)
    return db.get_or_404(Tenant, current_user.tenant_id)


def _stats_tenant(tenant: Tenant) -> dict:
    """Tokens, costo y conversaciones para un tenant."""
    fila = db.session.execute(
        db.select(
            db.func.coalesce(db.func.sum(Message.prompt_tokens), 0),
            db.func.coalesce(db.func.sum(Message.completion_tokens), 0),
        )
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.tenant_id == tenant.id)
    ).one()
    prompt_tokens, completion_tokens = int(fila[0] or 0), int(fila[1] or 0)
    convs = db.session.execute(
        db.select(db.func.count()).select_from(Conversation).where(Conversation.tenant_id == tenant.id)
    ).scalar() or 0
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "costo_usd": calcular_costo_usd(prompt_tokens, completion_tokens),
        "conversaciones": convs,
    }


def _stats_diarios(tenant: Tenant, dias: int = 30):
    """Devuelve lista de (fecha, prompt_tokens, completion_tokens) de los últimos N días."""
    desde = datetime.utcnow() - timedelta(days=dias)
    filas = db.session.execute(
        db.select(
            db.func.date(Message.created_at).label("dia"),
            db.func.coalesce(db.func.sum(Message.prompt_tokens), 0),
            db.func.coalesce(db.func.sum(Message.completion_tokens), 0),
        )
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.tenant_id == tenant.id, Message.created_at >= desde)
        .group_by("dia")
        .order_by("dia")
    ).all()
    return [(str(f[0]), int(f[1] or 0), int(f[2] or 0)) for f in filas]


def crear_blueprint() -> Blueprint:
    bp = Blueprint("admin", __name__, url_prefix="/admin")

    @bp.route("/")
    @admin_required
    def dashboard():
        t = _mi_tenant()
        stats = _stats_tenant(t)
        return render_template("admin/dashboard.html", tenant=t, stats=stats)

    @bp.route("/branding", methods=["GET", "POST"])
    @admin_required
    def branding():
        t = _mi_tenant()
        form = BrandingForm(obj=t)
        if form.validate_on_submit():
            if form.quitar_logo.data:
                uploads.borrar_logo(t.id)
                t.logo_path = None
            else:
                if form.logo.data and form.logo.data.filename:
                    try:
                        t.logo_path = uploads.guardar_logo(form.logo.data, t.id)
                    except ValueError as e:
                        flash(str(e), "error")
                        return render_template("admin/branding.html", tenant=t, form=form)
                t.nombre = form.nombre.data
                t.color_primario = form.color_primario.data
                t.color_secundario = form.color_secundario.data
                t.bienvenida = form.bienvenida.data
            db.session.commit()
            flash("Branding actualizado.", "ok")
            return redirect(url_for("admin.branding"))
        return render_template("admin/branding.html", tenant=t, form=form)

    @bp.route("/prompt", methods=["GET", "POST"])
    @admin_required
    def prompt():
        t = _mi_tenant()
        form = PromptForm(obj=t)
        if form.validate_on_submit():
            t.system_prompt = form.system_prompt.data
            t.knowledge_base = form.knowledge_base.data or ""
            db.session.commit()
            flash("Prompt y conocimiento actualizados.", "ok")
            return redirect(url_for("admin.prompt"))
        return render_template("admin/prompt.html", tenant=t, form=form)

    @bp.route("/metricas")
    @admin_required
    def metricas():
        t = _mi_tenant()
        stats = _stats_tenant(t)
        diarios = _stats_diarios(t, dias=30)
        return render_template(
            "admin/metricas.html",
            tenant=t,
            stats=stats,
            diarios=diarios,
            precio_input=PRECIO_INPUT_USD_POR_1M,
            precio_output=PRECIO_OUTPUT_USD_POR_1M,
        )

    @bp.route("/conversaciones")
    @admin_required
    def conversaciones():
        t = _mi_tenant()
        convs = db.session.execute(
            db.select(Conversation)
            .where(Conversation.tenant_id == t.id)
            .order_by(Conversation.updated_at.desc())
            .limit(50)
        ).scalars().all()
        return render_template("admin/conversaciones.html", tenant=t, convs=convs)

    @bp.route("/conversaciones/<int:conv_id>")
    @admin_required
    def ver_conversacion(conv_id):
        t = _mi_tenant()
        conv = db.get_or_404(Conversation, conv_id)
        if conv.tenant_id != t.id:
            abort(404)
        return render_template("admin/conversacion_detalle.html", tenant=t, conv=conv)

    return bp
