"""Panel del superadmin: gestión de tenants y de admins por tenant."""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional, Regexp

from jarvis import core_cliente as core
from jarvis.auth import super_required
from jarvis.cerebro import calcular_costo_usd
from jarvis.db import Conversation, Message, Tenant, User, db


# Los colores se insertan en el CSS del chat público: solo #RRGGBB
COLOR_HEX = Regexp(r"^#[0-9a-fA-F]{6}$", message="Usa un color #RRGGBB.")


def _slugify(texto: str) -> str:
    s = texto.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")[:64] or "empresa"


class TenantForm(FlaskForm):
    nombre = StringField("Nombre", validators=[DataRequired(), Length(max=120)])
    slug = StringField(
        "Slug (URL)",
        validators=[Optional(), Length(max=64), Regexp(r"^[a-z0-9-]+$", message="Solo minúsculas, números y guiones.")],
    )
    color_primario = StringField("Color primario (#hex)", default="#38bdf8", validators=[COLOR_HEX])
    color_secundario = StringField(
        "Color secundario (#hex)", default="#0f172a", validators=[COLOR_HEX]
    )
    bienvenida = StringField("Mensaje de bienvenida", validators=[Length(max=500)])
    system_prompt = TextAreaField("Prompt del bot", validators=[DataRequired()])
    knowledge_base = TextAreaField("Base de conocimiento")
    activo = BooleanField("Activo", default=True)
    core_tenant_id = StringField(
        "ID del tenant en DAOP Core",
        validators=[
            Optional(),
            Regexp(
                r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
                message="Debe ser el UUID del tenant en Core.",
            ),
        ],
    )


class AdminForm(FlaskForm):
    email = StringField(
        "Email del admin",
        validators=[DataRequired(), Regexp(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", message="Email inválido.")],
    )
    password = PasswordField(
        "Contraseña (mínimo 10 caracteres)", validators=[DataRequired(), Length(min=10, max=128)]
    )


def _core_id(form: "TenantForm") -> str | None:
    valor = (form.core_tenant_id.data or "").strip().lower()
    return valor or None


def _core_id_en_uso(core_id: str) -> bool:
    return db.session.execute(
        db.select(Tenant).where(Tenant.core_tenant_id == core_id)
    ).scalar_one_or_none() is not None


def crear_blueprint() -> Blueprint:
    bp = Blueprint("super", __name__, url_prefix="/super")

    @bp.route("/")
    @super_required
    def dashboard():
        tenants = db.session.execute(db.select(Tenant).order_by(Tenant.created_at.desc())).scalars().all()
        # Métricas por tenant (un solo query agrupado)
        filas = db.session.execute(
            db.select(
                Conversation.tenant_id,
                db.func.coalesce(db.func.sum(Message.prompt_tokens), 0),
                db.func.coalesce(db.func.sum(Message.completion_tokens), 0),
                db.func.count(db.distinct(Conversation.id)),
            )
            .select_from(Conversation)
            .join(Message, Message.conversation_id == Conversation.id, isouter=True)
            .group_by(Conversation.tenant_id)
        ).all()
        stats = {
            f[0]: {
                "prompt_tokens": int(f[1] or 0),
                "completion_tokens": int(f[2] or 0),
                "convs": int(f[3] or 0),
                "costo_usd": calcular_costo_usd(int(f[1] or 0), int(f[2] or 0)),
            }
            for f in filas
        }
        total_costo = sum(s["costo_usd"] for s in stats.values())
        return render_template(
            "super/dashboard.html", tenants=tenants, stats=stats, total_costo=total_costo
        )

    @bp.route("/tenants/nuevo", methods=["GET", "POST"])
    @super_required
    def tenant_nuevo():
        form = TenantForm()
        if form.validate_on_submit():
            slug = form.slug.data or _slugify(form.nombre.data)
            core_id = _core_id(form)
            if db.session.execute(db.select(Tenant).where(Tenant.slug == slug)).scalar_one_or_none():
                flash("Ese slug ya existe.", "error")
            elif core_id and _core_id_en_uso(core_id):
                flash("Ese tenant de Core ya está vinculado a otra empresa.", "error")
            else:
                t = Tenant(
                    slug=slug,
                    nombre=form.nombre.data,
                    color_primario=form.color_primario.data or "#38bdf8",
                    color_secundario=form.color_secundario.data or "#0f172a",
                    bienvenida=form.bienvenida.data or "¡Hola! ¿En qué puedo ayudarte?",
                    system_prompt=form.system_prompt.data,
                    knowledge_base=form.knowledge_base.data or "",
                    activo=form.activo.data,
                    core_tenant_id=core_id,
                )
                db.session.add(t)
                db.session.commit()
                flash(f"Empresa '{t.nombre}' creada.", "ok")
                return redirect(url_for("super.tenant_editar", tenant_id=t.id))
        return render_template("super/tenant_form.html", form=form, tenant=None)

    @bp.route("/tenants/<int:tenant_id>", methods=["GET", "POST"])
    @super_required
    def tenant_editar(tenant_id):
        t = db.get_or_404(Tenant, tenant_id)
        form = TenantForm(obj=t)
        admin_form = AdminForm()
        if form.validate_on_submit() and request.form.get("accion") == "guardar":
            if form.slug.data and form.slug.data != t.slug:
                if db.session.execute(db.select(Tenant).where(Tenant.slug == form.slug.data)).scalar_one_or_none():
                    flash("Ese slug ya existe.", "error")
                    return render_template("super/tenant_form.html", form=form, tenant=t, admin_form=admin_form)
                t.slug = form.slug.data
            t.nombre = form.nombre.data
            t.color_primario = form.color_primario.data
            t.color_secundario = form.color_secundario.data
            t.bienvenida = form.bienvenida.data
            t.system_prompt = form.system_prompt.data
            t.knowledge_base = form.knowledge_base.data
            core_id = _core_id(form)
            if core_id and core_id != t.core_tenant_id and _core_id_en_uso(core_id):
                flash("Ese tenant de Core ya está vinculado a otra empresa.", "error")
                return render_template("super/tenant_form.html", form=form, tenant=t, admin_form=admin_form)
            t.core_tenant_id = core_id
            t.activo = form.activo.data
            db.session.commit()
            flash("Cambios guardados.", "ok")
            return redirect(url_for("super.tenant_editar", tenant_id=t.id))
        return render_template("super/tenant_form.html", form=form, tenant=t, admin_form=admin_form)

    @bp.route("/tenants/<int:tenant_id>/admins", methods=["POST"])
    @super_required
    def crear_admin(tenant_id):
        t = db.get_or_404(Tenant, tenant_id)
        if core.integrado():
            # Las cuentas viven en DAOP Core: los admins se invitan allí
            flash("Con DAOP Core los administradores se gestionan en Core.", "error")
            return redirect(url_for("super.tenant_editar", tenant_id=t.id))
        form = AdminForm()
        if form.validate_on_submit():
            email = form.email.data.lower().strip()
            if db.session.execute(db.select(User).where(User.email == email)).scalar_one_or_none():
                flash("Ese email ya existe.", "error")
            else:
                u = User(email=email, role="admin", tenant_id=t.id)
                u.set_password(form.password.data)
                db.session.add(u)
                db.session.commit()
                flash(f"Admin {email} creado.", "ok")
        else:
            flash("Datos inválidos.", "error")
        return redirect(url_for("super.tenant_editar", tenant_id=t.id))

    @bp.route("/tenants/<int:tenant_id>/toggle", methods=["POST"])
    @super_required
    def toggle_tenant(tenant_id):
        t = db.get_or_404(Tenant, tenant_id)
        t.activo = not t.activo
        db.session.commit()
        flash(f"{'Activada' if t.activo else 'Suspendida'} la empresa '{t.nombre}'.", "ok")
        return redirect(url_for("super.dashboard"))

    return bp
