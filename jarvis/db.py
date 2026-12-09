"""Modelos de base de datos para DAOP SaaS multi-tenant."""
import secrets
from datetime import datetime

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


class User(db.Model, UserMixin):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # "super" | "admin"
    tenant_id = db.Column(db.Integer, db.ForeignKey("tenants.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    tenant = db.relationship("Tenant", back_populates="admins", foreign_keys=[tenant_id])

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_super(self) -> bool:
        return self.role == "super"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Tenant(db.Model):
    __tablename__ = "tenants"

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(64), unique=True, nullable=False, index=True)
    nombre = db.Column(db.String(120), nullable=False)
    logo_path = db.Column(db.String(255), nullable=True)
    color_primario = db.Column(db.String(16), default="#38bdf8")
    color_secundario = db.Column(db.String(16), default="#0f172a")
    system_prompt = db.Column(
        db.Text,
        default=(
            "Eres el asistente virtual de esta empresa. Respondes en español, "
            "de forma concisa, servicial y profesional. Si no sabes algo, dilo claro."
        ),
    )
    knowledge_base = db.Column(db.Text, default="")
    bienvenida = db.Column(db.String(500), default="¡Hola! ¿En qué puedo ayudarte?")
    activo = db.Column(db.Boolean, default=True, nullable=False)

    # Modo integrado con DAOP Core: UUID del tenant de Core al que pertenece esta
    # empresa (sus administradores, plan, módulo y cuota de IA vienen de Core).
    core_tenant_id = db.Column(db.String(36), unique=True, nullable=True, index=True)

    # Tope de presupuesto: mensajes/día del chat público (reseteo por día UTC).
    # Si daily_msg_cap es NULL se usa el default de entorno (DAOP_DAILY_MSG_CAP).
    daily_msg_cap = db.Column(db.Integer, nullable=True)
    msg_count_today = db.Column(db.Integer, default=0, nullable=False)
    msg_count_date = db.Column(db.Date, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    admins = db.relationship(
        "User", back_populates="tenant", foreign_keys="User.tenant_id", cascade="all, delete-orphan"
    )
    conversations = db.relationship(
        "Conversation", back_populates="tenant", cascade="all, delete-orphan"
    )


class Conversation(db.Model):
    __tablename__ = "conversations"

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey("tenants.id"), nullable=False, index=True)
    session_token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    tenant = db.relationship("Tenant", back_populates="conversations")
    messages = db.relationship(
        "Message",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.id",
    )

    @staticmethod
    def nuevo_token() -> str:
        return secrets.token_urlsafe(24)


class Message(db.Model):
    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("conversations.id"), nullable=False, index=True
    )
    role = db.Column(db.String(16), nullable=False)  # user | assistant | tool
    content = db.Column(db.Text, default="")
    tool_call_id = db.Column(db.String(64), nullable=True)
    tool_calls_json = db.Column(db.Text, nullable=True)
    prompt_tokens = db.Column(db.Integer, nullable=True)
    completion_tokens = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    conversation = db.relationship("Conversation", back_populates="messages")


DEFAULT_DATABASE_URL = "sqlite:///jarvis.db"  # en instance/ (solo desarrollo)


def url_bd(valor: str | None) -> str:
    """URL de SQLAlchemy a partir de ``DATABASE_URL``.

    Render, Heroku y otros entregan ``postgres://…``, que SQLAlchemy 2 ya no acepta;
    ``postgresql://`` usaría psycopg2. Ambas se llevan al driver ``psycopg`` (v3).
    """
    url = (valor or "").strip() or DEFAULT_DATABASE_URL
    for prefijo in ("postgres://", "postgresql://"):
        if url.startswith(prefijo):
            return "postgresql+psycopg://" + url[len(prefijo):]
    return url


def opciones_engine(url: str) -> dict:
    """Pool para PostgreSQL: descarta conexiones muertas (reinicios, proxies que las
    cierran por inactividad) en vez de fallar en la primera consulta."""
    if url.startswith("postgresql"):
        return {"pool_pre_ping": True, "pool_recycle": 300}
    return {}


def migrar_schema():
    """Agrega a tablas existentes las columnas que los modelos ganaron después.

    Funciona en SQLite y PostgreSQL. Usar cada vez que se añada un campo a un modelo.
    Idempotente; las tablas que aún no existen se omiten (las crea ``db.create_all``)."""
    columnas_nuevas = {
        "messages": [
            ("prompt_tokens", "INTEGER"),
            ("completion_tokens", "INTEGER"),
        ],
        "tenants": [
            ("logo_path", "VARCHAR(255)"),  # ya existe, pero por si acaso
            ("daily_msg_cap", "INTEGER"),
            ("msg_count_today", "INTEGER DEFAULT 0"),
            ("msg_count_date", "DATE"),
            ("core_tenant_id", "VARCHAR(36)"),
        ],
    }
    inspector = inspect(db.engine)
    with db.engine.connect() as conn:
        for tabla, cols in columnas_nuevas.items():
            if not inspector.has_table(tabla):
                continue
            existentes = {c["name"] for c in inspector.get_columns(tabla)}
            for nombre, tipo in cols:
                if nombre not in existentes:
                    try:
                        conn.exec_driver_sql(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
                        conn.commit()
                    except Exception as e:
                        conn.rollback()  # en PostgreSQL un error aborta la transacción
                        print(f"[migrar_schema] no se pudo agregar {tabla}.{nombre}: {e}")
        if not inspector.has_table("tenants"):
            return
        # Vínculo con DAOP Core: un tenant de Core corresponde a una sola empresa
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_tenants_core_tenant_id "
            "ON tenants (core_tenant_id)"
        )
        conn.commit()
