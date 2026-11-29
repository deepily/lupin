"""
SQLAlchemy ORM models for the PostgreSQL authentication database.

Maps to the PostgreSQL schema defined in src/scripts/sql/schema.sql.
Uses SQLAlchemy 2.0 declarative syntax with proper relationships and indexes.

Database: lupin_auth
"""

from sqlalchemy import (
    Column,
    String,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    BigInteger,
    Text,
    Index,
    CheckConstraint,
    UniqueConstraint,
    func,
    text
)
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import UUID, JSONB, INET
from pgvector.sqlalchemy import Vector
from sqlalchemy.orm import DeclarativeBase, relationship, Mapped, mapped_column
from datetime import datetime
from typing import Optional, List
import uuid


class Base( DeclarativeBase ):
    """Base class for all ORM models."""
    pass


class User( Base ):
    """
    User account model.

    Requires:
        - email: Valid unique email address
        - password_hash: Hashed password (never store plaintext)

    Ensures:
        - id is automatically generated UUID
        - created_at defaults to current timestamp
        - roles defaults to ["user"]
        - relationships cascade delete to tokens and keys
    """
    __tablename__ = "users"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # User Credentials
    email: Mapped[str] = mapped_column(
        String( 255 ),
        unique=True,
        nullable=False,
        index=True
    )
    password_hash: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False
    )

    # Account Status
    email_verified: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        index=True
    )
    is_protected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false"
    )

    # User Metadata
    roles: Mapped[dict] = mapped_column(
        JSONB,
        default=["user"],
        server_default='["user"]'
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )

    # Relationships (cascade delete to dependent records)
    refresh_tokens: Mapped[List["RefreshToken"]] = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    api_keys: Mapped[List["ApiKey"]] = relationship(
        "ApiKey",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    email_verification_tokens: Mapped[List["EmailVerificationToken"]] = relationship(
        "EmailVerificationToken",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    password_reset_tokens: Mapped[List["PasswordResetToken"]] = relationship(
        "PasswordResetToken",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    notifications: Mapped[List["Notification"]] = relationship(
        "Notification",
        back_populates="recipient",
        cascade="all, delete-orphan"
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_users_email', 'email' ),
        Index( 'idx_users_is_active', 'is_active' ),
        Index( 'idx_users_roles', 'roles', postgresql_using='gin' ),
    )

    def __repr__( self ) -> str:
        return f"<User(id={self.id}, email='{self.email}', active={self.is_active})>"


class RefreshToken( Base ):
    """
    Refresh token model for JWT authentication.

    Requires:
        - user_id: Valid user UUID
        - token_hash: SHA-256 hash of refresh token
        - expires_at: Token expiration timestamp

    Ensures:
        - jti (JWT ID) is automatically generated UUID
        - created_at defaults to current timestamp
        - revoked defaults to False
        - cascades delete when user is deleted
    """
    __tablename__ = "refresh_tokens"

    # Primary Key (JWT ID)
    jti: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Foreign Key to User
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "users.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )

    # Token Data
    token_hash: Mapped[str] = mapped_column(
        String( 64 ),
        nullable=False,
        index=True
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        index=True
    )
    revoked: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )

    # Metadata
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    user_agent: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    ip_address: Mapped[Optional[str]] = mapped_column(
        INET,
        nullable=True
    )

    # Relationship to User
    user: Mapped["User"] = relationship(
        "User",
        back_populates="refresh_tokens"
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_refresh_tokens_user_id', 'user_id' ),
        Index( 'idx_refresh_tokens_expires_at', 'expires_at' ),
        Index( 'idx_refresh_tokens_token_hash', 'token_hash' ),
        Index(
            'idx_refresh_tokens_revoked',
            'revoked',
            postgresql_where=(Column( 'revoked' ) == False)
        ),
    )

    def __repr__( self ) -> str:
        return f"<RefreshToken(jti={self.jti}, user_id={self.user_id}, revoked={self.revoked})>"


class ApiKey( Base ):
    """
    API key model for service account authentication.

    Requires:
        - user_id: Valid user UUID
        - key_hash: bcrypt hash of the API key (cost 12), not a SHA-256 digest.
          It is written by src/scripts/create_service_account_postgres.py via
          bcrypt.hashpw(..., gensalt(rounds=12)) and verified by bcrypt.checkpw
          in middleware/api_key_auth.py. A bcrypt hash is 60 characters. The column is
          String(64), which also fits a SHA-256 hex digest, so the width says nothing
          about the algorithm.

    Ensures:
        - id is automatically generated UUID
        - created_at defaults to current timestamp
        - is_active defaults to True
        - cascades delete when user is deleted
    """
    __tablename__ = "api_keys"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Foreign Key to User
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "users.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )

    # Key Data
    key_hash: Mapped[str] = mapped_column(
        String( 64 ),
        nullable=False,
        index=True
    )
    description: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        index=True
    )

    # Metadata
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )

    # Relationship to User
    user: Mapped["User"] = relationship(
        "User",
        back_populates="api_keys"
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_api_keys_key_hash', 'key_hash' ),
        Index( 'idx_api_keys_user_id', 'user_id' ),
        Index( 'idx_api_keys_is_active', 'is_active' ),
    )

    def __repr__( self ) -> str:
        return f"<ApiKey(id={self.id}, user_id={self.user_id}, active={self.is_active})>"


class EmailVerificationToken( Base ):
    """
    Email verification token model.

    Requires:
        - token: Unique verification token string
        - user_id: Valid user UUID
        - expires_at: Token expiration timestamp

    Ensures:
        - created_at defaults to current timestamp
        - used defaults to False
        - cascades delete when user is deleted
    """
    __tablename__ = "email_verification_tokens"

    # Primary Key
    token: Mapped[str] = mapped_column(
        String( 255 ),
        primary_key=True
    )

    # Foreign Key to User
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "users.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )

    # Token Data
    expires_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False
    )
    used: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )

    # Relationship to User
    user: Mapped["User"] = relationship(
        "User",
        back_populates="email_verification_tokens"
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_email_verification_user_id', 'user_id' ),
    )

    def __repr__( self ) -> str:
        return f"<EmailVerificationToken(token={self.token[:8]}..., user_id={self.user_id}, used={self.used})>"


class PasswordResetToken( Base ):
    """
    Password reset token model.

    Requires:
        - token: Unique reset token string
        - user_id: Valid user UUID
        - expires_at: Token expiration timestamp

    Ensures:
        - created_at defaults to current timestamp
        - used defaults to False
        - cascades delete when user is deleted
    """
    __tablename__ = "password_reset_tokens"

    # Primary Key
    token: Mapped[str] = mapped_column(
        String( 255 ),
        primary_key=True
    )

    # Foreign Key to User
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "users.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )

    # Token Data
    expires_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False
    )
    used: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )

    # Relationship to User
    user: Mapped["User"] = relationship(
        "User",
        back_populates="password_reset_tokens"
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_password_reset_user_id', 'user_id' ),
    )

    def __repr__( self ) -> str:
        return f"<PasswordResetToken(token={self.token[:8]}..., user_id={self.user_id}, used={self.used})>"


class FailedLoginAttempt( Base ):
    """
    Failed login attempt model for security monitoring.

    Requires:
        - email: Email address used in login attempt
        - ip_address: IP address of login attempt

    Ensures:
        - id is automatically generated BIGSERIAL
        - attempt_time defaults to current timestamp
        - no foreign key (tracks attempts for non-existent users too)
    """
    __tablename__ = "failed_login_attempts"

    # Primary Key (BIGSERIAL auto-increment)
    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True
    )

    # Attempt Data
    email: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )
    ip_address: Mapped[str] = mapped_column(
        INET,
        nullable=False
    )
    attempt_time: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
        index=True
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_failed_login_email', 'email' ),
        Index( 'idx_failed_login_attempt_time', 'attempt_time' ),
    )

    def __repr__( self ) -> str:
        return f"<FailedLoginAttempt(id={self.id}, email='{self.email}', ip={self.ip_address})>"


class Notification( Base ):
    """
    Notification model for sender-aware notification system.

    Requires:
        - sender_id: Sender identifier (e.g., claude.code@lupin.deepily.ai)
        - recipient_id: Valid user UUID
        - message: Notification message text

    Ensures:
        - id is automatically generated UUID
        - created_at defaults to current timestamp
        - state defaults to 'created'
        - cascades delete when recipient user is deleted
    """
    __tablename__ = "notifications"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Routing - sender_id is the key field for multi-project grouping
    sender_id: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "users.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )
    job_id: Mapped[Optional[str]] = mapped_column(
        String( 256 ),
        nullable=True,
        index=True
    )  # Agentic job ID for routing - compound IDs: SHA256(64) + '::' + UUID(36) = 102+ chars
    progress_group_id: Mapped[Optional[str]] = mapped_column(
        String( 24 ),
        nullable=True,
        index=True
    )  # Progress group ID for in-place DOM updates (format: pg-{hex} or pr-{hex}-{batch})

    # Content
    title: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )
    abstract: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    type: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    priority: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False
    )

    # Communication direction + DM provenance/threading (first-class columns).
    # `direction` is orthogonal to `type` (event-category): it names who sent the
    # message to whom. Wire JSON keys map 1:1 to these column names (external
    # representation IS the internal representation — no payload blob, no overload).
    # Populated for DMs/voice; `direction` defaults to the dominant AI→user case.
    # See: src/rnd/v0.1.8/2026.06.13-cosa-voice-token-reduction/02-notification-native-aixai-design.md
    direction: Mapped[str] = mapped_column(
        String( 20 ),
        nullable=False,
        default="ai_to_human",
        server_default="ai_to_human",
        index=True
    )
    sender_persona: Mapped[Optional[str]] = mapped_column(
        String( 64 ),
        nullable=True
    )
    sender_icon: Mapped[Optional[str]] = mapped_column(
        String( 16 ),
        nullable=True
    )
    reply_to: Mapped[Optional[str]] = mapped_column(
        String( 64 ),
        nullable=True
    )
    thread_id: Mapped[Optional[str]] = mapped_column(
        String( 64 ),
        nullable=True,
        index=True
    )

    # Structured side-channel carried alongside the human-readable message — the
    # same dict the in-memory push sends as `payload=`. Its first consumer is the
    # broadcast ack (type='commons_broadcast_ack'), whose whole identity — which
    # broadcast, which seat — lives here and nowhere else; without it an ack is a
    # bodiless row that cannot be attributed to anything. Row 4f320c27, migration
    # 9184990becdf. NULL for every row written before that revision.
    payload: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    delivered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    responded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    # The late-answer handback mark. Simultaneously the "owed" flag and the
    # don't-deliver-twice guard: a row is owed a handback iff it was an answered
    # ask that has not yet been confirmed-received. RECEIPT-gated — set only by
    # the three setters in the §4.3 contract (a woken SSE waiter, the §4.4 pull
    # ack, or a §4.5 re-attach land), NEVER by a send signal or an emit attempt.
    # See the design note "2026.08.01-late-answer-handback" (deleted in commit 8420e8b0a) §4.1.
    answer_delivered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )

    # Response handling
    response_requested: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )
    response_type: Mapped[Optional[str]] = mapped_column(
        String( 50 ),
        nullable=True
    )
    response_value: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    response_default: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    response_options: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    timeout_seconds: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        nullable=True
    )

    # State machine (created, queued, delivered, responded, expired, error)
    state: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        default="created",
        server_default="created",
        index=True
    )

    # Soft delete / archive flag for hiding notifications without deletion
    is_hidden: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        index=True
    )

    # Relationship to User
    recipient: Mapped["User"] = relationship(
        "User",
        back_populates="notifications"
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_notifications_sender_id', 'sender_id' ),
        Index( 'idx_notifications_recipient_id', 'recipient_id' ),
        Index( 'idx_notifications_state', 'state' ),
        Index( 'idx_notifications_created_at', 'created_at' ),
        Index( 'idx_notifications_sender_recipient', 'sender_id', 'recipient_id' ),
        # Partial index over the answer-owed set — the one reader is §4.4's
        # get_answers_owed_for_persona query. Declared here as the schema of
        # record so `alembic autogenerate` does not report phantom drift
        # (schema_drift.py checks columns only, never indexes); built
        # CONCURRENTLY in the migration so the forever-kept table is never
        # write-locked. The three predicate terms are character-identical to
        # the migration and the repo query — see the plan §4.1 / §4.4.
        Index(
            'idx_notifications_answer_owed',
            'sender_persona', 'responded_at',
            postgresql_where=text( "response_requested AND responded_at IS NOT NULL AND answer_delivered_at IS NULL" ),
        ),
        # Partial index over the broadcast-ack rows — the one reader is
        # get_latest_acks_for_broadcast (row 4f320c27 S4). Declared here as the
        # schema of record so `alembic autogenerate` does not report phantom drift
        # (schema_drift.py checks columns only, never indexes); built CONCURRENTLY
        # in migration 9184990becdf so the forever-kept table is never write-locked.
        # The keys and the predicate are character-identical to that migration.
        Index(
            'idx_notifications_ack_broadcast',
            'recipient_id', text( "(payload->>'broadcast_id')" ),
            postgresql_where=text( "type = 'commons_broadcast_ack'" ),
        ),
    )

    def __repr__( self ) -> str:
        return f"<Notification(id={self.id}, sender='{self.sender_id}', state='{self.state}')>"


class AuthAuditLog( Base ):
    """
    Authentication audit log model for security tracking.

    Requires:
        - event_type: Type of authentication event

    Ensures:
        - id is automatically generated BIGSERIAL
        - event_time defaults to current timestamp
        - success defaults to True
        - user_id is optional (tracks events for non-authenticated users)
    """
    __tablename__ = "auth_audit_log"

    # Primary Key (BIGSERIAL auto-increment)
    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True
    )

    # Event Data
    event_type: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID( as_uuid=True ),
        nullable=True,
        index=True
    )
    email: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    ip_address: Mapped[Optional[str]] = mapped_column(
        INET,
        nullable=True
    )
    details: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    success: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true"
    )
    event_time: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
        index=True
    )

    # Indexes defined in schema
    __table_args__ = (
        Index( 'idx_auth_audit_event_type', 'event_type' ),
        Index( 'idx_auth_audit_user_id', 'user_id' ),
        Index( 'idx_auth_audit_event_time', 'event_time' ),
    )

    def __repr__( self ) -> str:
        return f"<AuthAuditLog(id={self.id}, event_type='{self.event_type}', user_id={self.user_id}, success={self.success})>"


# ============================================================================
# Decision Proxy Models (Phase 4)
# ============================================================================

class ProxyDecision( Base ):
    """
    Decision proxy decision log — every decision classified and acted on (or shadowed).

    Requires:
        - notification_id: UUID of the original notification
        - domain: Domain identifier (e.g., "swe", "devops")
        - category: Decision category within the domain
        - question: Original question text
        - action: Action taken (shadow, suggest, act, defer)

    Ensures:
        - id is automatically generated UUID
        - created_at defaults to current timestamp
        - ratification_state defaults to "not_required"
        - metadata stored as JSONB for extensibility
        - rule_agreement is True when the human answer agrees with what `action` implies (act and suggest imply approval),
          False when it does not, and NULL for a shadow or defer row and for a row nobody answered. It is separate from
          success, which is the human answer agreeing with `decision_value`. This is Mr. Radio's reading of "rule", for Rick to confirm.
    """
    __tablename__ = "proxy_decisions"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Decision context
    notification_id: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )
    domain: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    category: Mapped[str] = mapped_column(
        String( 100 ),
        nullable=False,
        index=True
    )
    question: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )
    sender_id: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True,
        index=True
    )

    # Decision outcome
    action: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    decision_value: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    confidence: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )
    trust_level: Mapped[int] = mapped_column(
        nullable=False,
        default=1
    )
    reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )

    # Ratification
    ratification_state: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        default="not_required",
        server_default="not_required",
        index=True
    )
    ratified_by: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    ratified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    ratification_feedback: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )

    # Extensible metadata
    metadata_json: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Data provenance (organic, proxy, uncarded, synthetic_seed, synthetic_generated)
    data_origin: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        default="organic",
        server_default="organic",
        index=True
    )

    # Rule agreement, kept apart from "success" (phase 12). This is Mr. Radio's reading, for Rick to confirm:
    # True when the human answer agrees with what `action` implies (act or suggest imply approval), False when it
    # does not, NULL for a shadow or defer row and for a row nobody answered. Success is separate: the human
    # answer agreeing with `decision_value`. The human answer itself stays on notifications.response_value.
    rule_agreement: Mapped[Optional[bool]] = mapped_column(
        Boolean,
        nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_proxy_decisions_domain', 'domain' ),
        Index( 'idx_proxy_decisions_category', 'category' ),
        Index( 'idx_proxy_decisions_action', 'action' ),
        Index( 'idx_proxy_decisions_ratification', 'ratification_state' ),
        Index( 'idx_proxy_decisions_created_at', 'created_at' ),
        Index( 'idx_proxy_decisions_domain_category', 'domain', 'category' ),
        Index( 'idx_proxy_decisions_data_origin', 'data_origin' ),
    )

    def __repr__( self ) -> str:
        return f"<ProxyDecision(id={self.id}, domain='{self.domain}', category='{self.category}', action='{self.action}')>"


class TrustState( Base ):
    """
    Trust state snapshot — per-user, per-domain, per-category trust tracking.

    Stores the current trust level and aggregate decision statistics for
    a specific domain+category combination. Updated after each ratification.

    Requires:
        - user_email: User email for multi-user trust isolation
        - domain: Domain identifier
        - category: Decision category

    Ensures:
        - id is automatically generated UUID
        - updated_at tracks last modification
        - circuit_breaker_state stored as JSONB
        - decision_history holds per-day approved/rejected counts as JSONB (NULL before the column existed)
        - blr_state holds the BLR trust model's serialized posterior as JSONB (NULL unless the "blr" trust model wrote it)
    """
    __tablename__ = "trust_states"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Trust context
    user_email: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )
    domain: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    category: Mapped[str] = mapped_column(
        String( 100 ),
        nullable=False,
        index=True
    )

    # Trust metrics
    trust_level: Mapped[int] = mapped_column(
        nullable=False,
        default=1
    )
    total_decisions: Mapped[int] = mapped_column(
        nullable=False,
        default=0
    )
    successful_decisions: Mapped[int] = mapped_column(
        nullable=False,
        default=0
    )
    rejected_decisions: Mapped[int] = mapped_column(
        nullable=False,
        default=0
    )

    # Circuit breaker
    circuit_breaker_state: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Per-day decision buckets {"YYYY-MM-DD": [approved, rejected]} (UTC days). NULL on a row written
    # before the column existed: restore then stamps its decisions with updated_at, as it used to.
    decision_history: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # BayesianLogisticRegression.to_dict() for the category (weights, covariance, counters). NULL for the
    # "count" and "beta" trust models, which keep no such state. Row 5bb93a7b.
    blr_state: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_trust_states_user_domain', 'user_email', 'domain' ),
        Index( 'idx_trust_states_category', 'category' ),
        Index( 'idx_trust_states_user_domain_category', 'user_email', 'domain', 'category', unique=True ),
    )

    def __repr__( self ) -> str:
        return f"<TrustState(user={self.user_email}, domain='{self.domain}', category='{self.category}', level={self.trust_level})>"


class PredictionLog( Base ):
    """
    Prediction log — tracks prediction engine predictions alongside actual human responses.

    Each row represents one prediction attempt for a notification. The predicted_value
    is filled at prediction time; actual_value and accuracy fields are filled when
    the human responds.

    Requires:
        - notification_id references a valid notifications row
        - response_type is a valid response type string
        - category is a non-empty string

    Ensures:
        - id is automatically generated UUID
        - predicted_at defaults to current timestamp
        - accuracy_match is null until outcome is recorded
    """
    __tablename__ = "prediction_log"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Link to notification
    notification_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "notifications.id", ondelete="CASCADE" ),
        nullable=False,
        index=True
    )

    # Classification context
    response_type: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        index=True
    )
    category: Mapped[str] = mapped_column(
        String( 100 ),
        nullable=False,
        index=True
    )

    # Prediction output
    predicted_value: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    prediction_confidence: Mapped[float] = mapped_column(
        nullable=False,
        default=0.0
    )
    prediction_strategy: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False
    )
    similar_case_count: Mapped[int] = mapped_column(
        nullable=False,
        default=0
    )

    # Actual outcome (filled on response)
    actual_value: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    accuracy_match: Mapped[Optional[bool]] = mapped_column(
        nullable=True,
        index=True
    )
    accuracy_detail: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Timestamps
    predicted_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    responded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )

    # Sender context
    sender_id: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True,
        index=True
    )

    # Ask-time forecast ledger (phase 2): nullable, written when the forecast is made
    asked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    rendered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    fold_opened_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    forecast_ready_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    forecast_source: Mapped[Optional[str]] = mapped_column(
        String( 50 ),
        nullable=True
    )
    predictor_version: Mapped[Optional[str]] = mapped_column(
        String( 100 ),
        nullable=True
    )
    config_version: Mapped[Optional[str]] = mapped_column(
        String( 100 ),
        nullable=True
    )
    encoder_version: Mapped[Optional[str]] = mapped_column(
        String( 100 ),
        nullable=True
    )
    context_version: Mapped[Optional[str]] = mapped_column(
        String( 100 ),
        nullable=True
    )
    owner_email: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    evidence_ids: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    evidence_scores: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    abstention_reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    latency_ms: Mapped[Optional[float]] = mapped_column(
        Float,
        nullable=True
    )
    display_decision: Mapped[Optional[str]] = mapped_column(
        String( 50 ),
        nullable=True
    )
    original_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    batch_question_key: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    code_identity: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    always_yes_rate: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    # Per-header forecast of a multiple-choice card (phase 7): { header: { candidate, confidence, cases } | { reason } }.
    # NULL = the per-field predictor did not make this forecast.
    field_forecasts: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    # The three-way challenger's stance for a yes/no ask, recorded beside the live forecast and never shown:
    # { value, qualifier, confidence, probabilities, neighbours } or { status, error_class }. NULL = it did not run.
    three_way_shadow: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )
    # The answer controls' state at the moment the forecast fold was first opened (written by the seen route,
    # first write wins). Same JSONB shape as actual_value, so the two compare key for key. NULL = unknown.
    draft_at_reveal: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_prediction_log_response_type_category', 'response_type', 'category' ),
        Index( 'idx_prediction_log_predicted_at', 'predicted_at' ),
        UniqueConstraint( 'notification_id', name='uq_prediction_log_notification_id' ),
    )

    def __repr__( self ) -> str:
        return f"<PredictionLog(id={self.id}, type='{self.response_type}', category='{self.category}', match={self.accuracy_match})>"


# The vector store module imports Base from here, which is already bound at this point.
from cosa.rest.db.vector_store_models import EMBEDDING_DIM  # noqa: E402


class PreferencePrinciple( Base ):
    """
    A short conditional principle the preference learner holds about one owner.

    Requires:
        - owner_id, kind, dimension, statement, scope and extractor_version are set
        - kind is "decision" or "ask_form"; scope is "global" or "project:<name>"

    Ensures:
        - id is an automatically generated UUID
        - status is never stored; it is derived from preference_evidence
        - continues_principle_id, when set, names the earlier principle this one continues after a re-extraction;
          a ruling on that earlier principle then applies here. It is NULL for a principle that continues none
        - the one writer rule: only the extractor job writes it, and only when the model's relation names a principle
          of an earlier extractor_version (the lowest id if several). It is never written for a relation within one
          version, and a supports, contradicts or refines relation is never a reason to write it
        - embedding is a 768-dimension vector, comparable only within one encoder_version
    """

    __tablename__ = "preference_principles"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ), primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    owner_id: Mapped[str]                      = mapped_column( String( 64 ), nullable=False, index=True )
    kind: Mapped[str]                          = mapped_column( String( 20 ), nullable=False )
    dimension: Mapped[str]                     = mapped_column( String( 255 ), nullable=False )
    statement: Mapped[str]                     = mapped_column( Text, nullable=False )
    rationale: Mapped[Optional[str]]           = mapped_column( Text, nullable=True )
    scope: Mapped[str]                         = mapped_column( String( 255 ), nullable=False )
    embedding: Mapped[Optional[list]]          = mapped_column( Vector( EMBEDDING_DIM ), nullable=True )
    encoder_version: Mapped[Optional[str]]     = mapped_column( String( 100 ), nullable=True )
    extractor_version: Mapped[str]             = mapped_column( String( 100 ), nullable=False )
    continues_principle_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID( as_uuid=True ), ForeignKey( "preference_principles.id" ), nullable=True
    )
    created_at: Mapped[datetime]               = mapped_column(
        DateTime( timezone=True ), nullable=False, default=func.now(), server_default=func.now()
    )

    def __repr__( self ) -> str:
        return f"<PreferencePrinciple(id={self.id}, kind='{self.kind}', dimension='{self.dimension}')>"


class PreferenceEvidence( Base ):
    """
    One timed piece of evidence for or against a principle. Append-only.

    Requires:
        - principle_id references preference_principles
        - relation is "supports", "contradicts" or "refines"; source is "extractor" or "review_card"

    Ensures:
        - one row per ( principle_id, notification_id, field_key, extractor_version, source )
        - usable at an ask only when answered_at and extracted_at are both at or before it
        - no foreign key to notifications, so pruning notifications never removes evidence
        - session_key, when set, is the session of the answered notification, stored when the row is written so
          that status can count sessions after the notification is pruned; NULL when the writer had none
        - source_key, when set, names the one source behind the row (the same card asked twice, or one instruction restated),
          so status counts copies of a source once
        - condition_key, when set, is the writer's canonical form of condition, stored when the row is written so
          status compares keys and makes no model call
        - caveat, when set, is the writer's short warning for the forecaster (cut to 200 characters where it is read)
        - decision_stage, when set, is who_decides or what_to_do_once_asked; antecedent, when set, is the principle's
          antecedent as the extractor quoted it
        - standing_quote, when set, is the answer's own words stating a rule beyond its card; NULL means an inferred refusal
        - all six are NULL on every row written before they existed, and are never backfilled
    """

    __tablename__ = "preference_evidence"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ), primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    principle_id: Mapped[uuid.UUID]            = mapped_column(
        UUID( as_uuid=True ), ForeignKey( "preference_principles.id" ), nullable=False, index=True
    )
    notification_id: Mapped[uuid.UUID]         = mapped_column( UUID( as_uuid=True ), nullable=False, index=True )
    field_key: Mapped[str]                     = mapped_column( String( 255 ), nullable=False )
    relation: Mapped[str]                      = mapped_column( String( 20 ), nullable=False )
    condition: Mapped[Optional[str]]           = mapped_column( Text, nullable=True )
    answered_at: Mapped[datetime]              = mapped_column( DateTime( timezone=True ), nullable=False )
    extracted_at: Mapped[datetime]             = mapped_column( DateTime( timezone=True ), nullable=False )
    extractor_version: Mapped[str]             = mapped_column( String( 100 ), nullable=False )
    retracted_at: Mapped[Optional[datetime]]   = mapped_column( DateTime( timezone=True ), nullable=True )
    source: Mapped[str]                        = mapped_column( String( 20 ), nullable=False )
    session_key: Mapped[Optional[str]]         = mapped_column( String( 255 ), nullable=True )
    source_key: Mapped[Optional[str]]          = mapped_column( String( 255 ), nullable=True )
    condition_key: Mapped[Optional[str]]       = mapped_column( Text, nullable=True )
    caveat: Mapped[Optional[str]]              = mapped_column( Text, nullable=True )
    decision_stage: Mapped[Optional[str]]      = mapped_column( String( 100 ), nullable=True )
    antecedent: Mapped[Optional[str]]          = mapped_column( Text, nullable=True )
    standing_quote: Mapped[Optional[str]]      = mapped_column( Text, nullable=True )

    __table_args__ = (
        UniqueConstraint( 'principle_id', 'notification_id', 'field_key', 'extractor_version', 'source', name='uq_preference_evidence_key' ),
    )

    def __repr__( self ) -> str:
        return f"<PreferenceEvidence(principle_id={self.principle_id}, notification_id={self.notification_id}, relation='{self.relation}')>"


class AnswerMeaning( Base ):
    """
    One versioned reading of a stored answer. Append-only.

    It records what the answer meant, apart from what was literally said.

    Requires:
        - schema_version names the layout of the JSON columns; annotator names who or what read the answer
        - source is "labeller" or "human"

    Ensures:
        - one row per ( notification_id, schema_version, annotator ); a new version is a new row and the old row stays
        - no foreign key to notifications, so pruning notifications never removes a reading
        - session_key, when set, is the session of the answered notification, stored when the row is written
        - native_answer holds, per field key, the selected option ids, an explicit empty selection, write-in text and the
          options merely referred to; acts, conditions and unknowns are lists; each condition carries modifies_option_id,
          the option it changes or None when it applies to the whole answer
    """

    __tablename__ = "answer_meaning"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ), primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    notification_id: Mapped[uuid.UUID]         = mapped_column( UUID( as_uuid=True ), nullable=False, index=True )
    schema_version: Mapped[str]                = mapped_column( String( 50 ), nullable=False )
    annotator: Mapped[str]                     = mapped_column( String( 100 ), nullable=False )
    source: Mapped[str]                        = mapped_column( String( 20 ), nullable=False )
    native_answer: Mapped[dict]                = mapped_column( JSONB, nullable=False )
    acts: Mapped[list]                         = mapped_column( JSONB, nullable=False )
    conditions: Mapped[list]                   = mapped_column( JSONB, nullable=False )
    alignment: Mapped[str]                     = mapped_column( String( 30 ), nullable=False )
    unknowns: Mapped[list]                     = mapped_column( JSONB, nullable=False )
    supporting_spans: Mapped[Optional[list]]   = mapped_column( JSONB, nullable=True )
    uncertainty: Mapped[Optional[float]]       = mapped_column( Float, nullable=True )
    answered_at: Mapped[Optional[datetime]]    = mapped_column( DateTime( timezone=True ), nullable=True )
    annotated_at: Mapped[datetime]             = mapped_column( DateTime( timezone=True ), nullable=False )
    session_key: Mapped[Optional[str]]         = mapped_column( String( 255 ), nullable=True )

    __table_args__ = (
        UniqueConstraint( 'notification_id', 'schema_version', 'annotator', name='uq_answer_meaning_key' ),
    )

    def __repr__( self ) -> str:
        return f"<AnswerMeaning(notification_id={self.notification_id}, schema_version='{self.schema_version}', annotator='{self.annotator}')>"


class PredictionArmForecast( Base ):
    """
    One forecast per notification and arm, the displayed arm included.

    Requires:
        - notification_id references a valid notifications row
        - arm is a non-empty arm name

    Ensures:
        - one row per ( notification_id, arm )
        - displayed is true for the arm whose forecast the card showed
        - a late forecast is derived from forecast_ready_at, never stored
        - evidence_ids holds different ids by arm: the principle ids the forecast was given for the principles forecast,
          and the neighbour case ids for the case-based arm that showed the card, so a report never mixes the two
        - applicability, when set, lists { principle_id, rule } for each principle the applicability checks dropped for this card;
          it is written only with that switch on, so NULL means the checks did not run and [] means they ran and dropped none
    """

    __tablename__ = "prediction_arm_forecast"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ), primary_key=True, default=uuid.uuid4, server_default=func.gen_random_uuid()
    )
    notification_id: Mapped[uuid.UUID]         = mapped_column(
        UUID( as_uuid=True ), ForeignKey( "notifications.id", ondelete="CASCADE" ), nullable=False, index=True
    )
    arm: Mapped[str]                           = mapped_column( String( 50 ), nullable=False )
    predictor_version: Mapped[Optional[str]]   = mapped_column( String( 100 ), nullable=True )
    forecast: Mapped[Optional[dict]]           = mapped_column( JSONB, nullable=True )
    input_cutoff: Mapped[Optional[datetime]]   = mapped_column( DateTime( timezone=True ), nullable=True )
    evidence_ids: Mapped[Optional[list]]       = mapped_column( JSONB, nullable=True )
    forecast_ready_at: Mapped[Optional[datetime]] = mapped_column( DateTime( timezone=True ), nullable=True )
    abstention_reason: Mapped[Optional[str]]   = mapped_column( Text, nullable=True )
    applicability: Mapped[Optional[list]]      = mapped_column( JSONB, nullable=True )
    displayed: Mapped[bool]                    = mapped_column( nullable=False, default=False, server_default=text( "false" ) )

    __table_args__ = (
        UniqueConstraint( 'notification_id', 'arm', name='uq_prediction_arm_forecast_notification_arm' ),
    )

    def __repr__( self ) -> str:
        return f"<PredictionArmForecast(notification_id={self.notification_id}, arm='{self.arm}', displayed={self.displayed})>"


# ============================================================================
# CJ Flow Persistence Models
# ============================================================================

class JobHistory( Base ):
    """
    Job history model for CJ Flow persistence.

    Tracks the lifecycle of AgenticJobBase jobs (deep_research, podcast,
    claude_code, swe_team, research_to_podcast) through state transitions.

    Requires:
        - id_hash: Scoped job identifier ("{hash}::{user_id}" string from CJ Flow)
        - job_type: Agentic job type identifier
        - user_id: User identifier (VARCHAR, not UUID — matches CJ Flow string-based user IDs)

    Ensures:
        - id_hash is VARCHAR(255) primary key (unique among models — not UUID)
        - status tracks job lifecycle: pending, running, completed, failed, interrupted
        - metadata_json stores rich output: response_text, abstract, report_link, cost_summary, artifacts
        - created_at and updated_at default to current timestamp
        - No foreign key relationships (user_id is a CJ Flow string, not a users.id UUID)
    """
    __tablename__ = "job_history"

    # Primary Key — scoped "{hash}::{user_id}" string from CJ Flow
    id_hash: Mapped[str] = mapped_column(
        String( 255 ),
        primary_key=True
    )

    # Job classification
    job_type: Mapped[str] = mapped_column(
        String( 100 ),
        nullable=False,
        index=True
    )

    # User context (VARCHAR, not UUID FK — matches CJ Flow string-based user IDs)
    user_id: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )
    user_email: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    session_id: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )
    routing_command: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )

    # Job state
    status: Mapped[str] = mapped_column(
        String( 50 ),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True
    )
    question_text: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    error: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    is_cache_hit: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false"
    )
    duration_seconds: Mapped[Optional[float]] = mapped_column(
        Float,
        nullable=True
    )

    # Rich metadata (response_text, abstract, report_link, cost_summary, artifacts)
    metadata_json: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_job_history_user_id', 'user_id' ),
        Index( 'idx_job_history_status', 'status' ),
        Index( 'idx_job_history_job_type', 'job_type' ),
        Index( 'idx_job_history_created_at', 'created_at' ),
        Index( 'idx_job_history_user_status', 'user_id', 'status' ),
    )

    def __repr__( self ) -> str:
        return f"<JobHistory(id_hash='{self.id_hash[:20]}...', job_type='{self.job_type}', status='{self.status}')>"


class ServerLifecycle( Base ):
    """
    Single-row server-lifecycle marker for downtime-aware scheduled-job catch-up.

    The clock-loop heartbeat stamps it periodically, which survives hard kills and OOM, and
    shutdown stamps it once more. On startup, mark_interrupted_jobs() reads it to find the downtime
    window and catches up the scheduled jobs that fell inside it, instead of dropping them.

    Requires:
        - key is the fixed singleton string "singleton" (exactly one row per database)

    Ensures:
        - last_available_at is timezone-aware UTC
        - dev (lupin_db_dev) and test (lupin_db_test) are separate databases, so the
          single row is naturally per-server with no cross-contamination
    """
    __tablename__ = "server_lifecycle"

    key: Mapped[str] = mapped_column(
        String( 32 ),
        primary_key=True
    )
    last_available_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        default=func.now(),
        server_default=func.now()
    )

    def __repr__( self ) -> str:
        return f"<ServerLifecycle(key='{self.key}', last_available_at='{self.last_available_at}')>"


# ============================================================================
# Unified Task Store Models (Phase 1)
# ============================================================================

class ApprovalSetting( Base ):
    """
    One approval-policy setting, stored behind the server.

    Requires:
        - key is one of `task_approval_settings.WRITABLE_KEYS`, or the migration marker
          `LEGACY_IMPORT_MARKER`

    Ensures:
        - one row per key; a write replaces the value and records who wrote it and when
        - the settings live in a table rather than a JSON file because every process on the
          host (the server containers and every Claude seat) runs as one UID and could rewrite
          a file, so the file could not express "someone else may not write this"; a row can be
          reached only through the server's validated setter, behind a signature-checked login
    """
    __tablename__ = "approval_settings"

    key           = Column( String( 64 ), primary_key=True )
    value         = Column( JSON().with_variant( JSONB(), "postgresql" ), nullable=False )
    updated_by    = Column( String( 255 ), nullable=True )
    updated_ts    = Column( DateTime( timezone=True ), nullable=False,
                            server_default=func.now(), onupdate=func.now() )


class PodcastProxySpentCard( Base ):
    """
    A podcast proxy card that has already started its one job.

    Requires:
        - card_id is the notification id of the yes/no card the server made for a seat's podcast ask

    Ensures:
        - one row per card: the primary key is the uniqueness rule, so two starts at once cannot both insert
        - the row is written before the job is queued and removed again if queuing fails
        - there is no foreign key to notifications, so a notification cleanup cannot erase the record
        - job_id is filled in once the job exists
    """
    __tablename__ = "podcast_proxy_spent_cards"

    card_id    = Column( UUID( as_uuid=True ), primary_key=True )
    spent_at   = Column( DateTime( timezone=True ), nullable=False, server_default=func.now() )
    started_by = Column( String( 255 ), nullable=False )
    scope_path = Column( Text, nullable=False )
    sha256     = Column( String( 64 ), nullable=False )
    job_id     = Column( String( 64 ), nullable=True )


class SeatReport( Base ):
    """
    The latest report one seat published about itself, for the fleet map.

    Requires:
        - stable_session_id is the seat's id that survives a clear, which is the id the fleet state lists

    Ensures:
        - one row per seat: the primary key is stable_session_id, so a publish replaces the last one
        - session_id is the id at publish time and is for display only
        - report is the validated answer form; as_of is the server's time of the publish
        - identity_verified is True only when the fleet state confirmed the persona at publish time
    """

    __tablename__ = "seat_reports"

    stable_session_id = Column( String( 64 ), primary_key=True )
    session_id        = Column( String( 64 ), nullable=False, index=True )
    persona           = Column( String( 64 ), nullable=False )
    project           = Column( String( 64 ), nullable=False )
    report            = Column( JSON().with_variant( JSONB(), "postgresql" ), nullable=False )
    identity_verified = Column( Boolean, nullable=False, default=False )
    as_of             = Column( DateTime( timezone=True ), nullable=False, server_default=func.now() )


class TaskItem( Base ):
    """
    Task-store item: one row per obligation in the unified task store.

    The single source of truth for fleet owed-work state; every reader sees the same rows.
    The API layer enforces the structural rules through task_store_rules (receipts on done,
    chase timestamp on blocked). This model also carries a `CHECK` as a second defence.

    Requires:
        - item_class: one of task|decision|review_request|bug|gate
          (named item_class at every layer, because `class` is a Python reserved
          word; one name everywhere)
        - title: non-empty item title
        - project: repo scope (lupin, planning-is-prompting, ...)
        - created_by: persona + session id of the creator

    Ensures:
        - id is automatically generated UUID
        - status defaults to 'queued' (creation event stamps "->queued")
        - blocked_by is a JSONB list of typed refs [{kind: item|persona|user, id}]
        - next_chase_ts is non-null whenever status='blocked' (CHECK-enforced)
        - correlation_key is indexed (its writer arrives in a later phase)
        - events cascade-delete with the item
    """
    __tablename__ = "task_items"

    # Primary Key
    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    # Classification
    item_class: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        index=True
    )
    title: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )
    body: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )  # decision items carry the framing payload (options, pros/cons, recommendation) here
    project: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False,
        index=True
    )

    # Ownership (design T1 — real fields, not prose-and-emoji)
    owner_persona: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True,
        index=True
    )
    accountable_manager: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True,
        index=True
    )
    created_by: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False
    )

    # State
    status: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        default="queued",
        server_default="queued",
        index=True
    )
    blocked_by: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]"
    )  # typed refs [{kind: item|persona|user, id}] — {kind:user} => oracle treats as NOT-owed
    next_chase_ts: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )
    park_reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )  # REQUIRED when status='parked' (CHECK below); MUST quote the row's own
       # decisive sentence. A real COLUMN rather than the transition `reason`,
       # which lands only on the TaskEvent trail: a parked row is hidden by
       # default, so surfacing one to read WHY it is parked would cost an
       # event-trail fetch per row, and the terse projection could not carry it
       # at all. Nullable — rows that were never parked have none.
    park_reason_captured_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )  # WHEN the park_reason quote was frozen. Set at park time to the POST-write
       # `updated_ts` — the value the park write itself stamps, read back in the
       # same transaction. NOT now() (races the stamp) and NOT the pre-write value
       # (that makes captured_at < updated_ts the instant park commits, i.e. every
       # row BORN STALE — the trap the design's own §3.4 prescribed in draft).
       # Invariant immediately after park: park_reason_captured_at == updated_ts,
       # EXACTLY. A later BODY CHANGE stamps body_changed_ts strictly greater, and
       # task_store_owed.park_reason_is_stale reads THAT gap as the quote having
       # expired. Design: the design note "2026.07.19-park-reason-staleness-detection" (deleted in commit 8420e8b0a)
       #
       # ⚠️ THE PREDICATE READS `body_changed_ts` (below), NOT `updated_ts`. That
       # was bug 54924128 (2026-07-26): `updated_ts` moves on EVERY write, so a
       # priority-only edit defamed a correct quote — 0 of 2 live parked rows
       # correctly flagged at the moment it was found.
    body_changed_ts: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )  # WHEN the row's `body` last actually CHANGED — the content-change marker
       # `park_reason_is_stale` compares the frozen quote against. Stamped from the
       # DATABASE clock (the SAME clock park_reason_captured_at is written from; a
       # cross-clock comparison would surface skew as a false FRESH, i.e. in the
       # silent direction) by exactly two paths:
       #   apply_amendment -> ALWAYS (an amend only ever appends to body)
       #   apply_patch     -> ONLY when `body` is in the payload AND its value differs
       # That second condition IS the fix: title/priority/gate_class/urgency edits
       # leave this alone, because none of them can make a park quote untrue.
       # NULLABLE FOREVER, and deliberately NO CHECK: a row whose body has never
       # changed since this shipped legitimately has no value, and a NOT NULL would
       # assert a fact about history nobody recorded. NULL reads as FRESH
       # (ambiguity -> FRESH), which is also why migration 38e025169a73 does not
       # backfill — every value it could have written would be a fabrication.
    title_trimmed: Mapped[bool] = mapped_column(
        Boolean,
        nullable      = False,
        default       = False,
        server_default= "false"
    )  # WHETHER THIS ROW'S STORED TITLE WAS CUT BY soft_guard_title. A RECORD of
       # what the write did, not a re-derivation at read time — that distinction is
       # the whole bug (769b3574, 2026-08-31).
       #
       # It replaces `title_may_be_trimmed( title )`, which is `len(title) == cap`
       # and takes the CURRENT cap. Measured over all 2,278 rows of lupin_db_dev,
       # driven through the real terse serializer, two arms over one variable:
       #     cap  60 -> 1,606 rows flagged
       #     cap 120 ->     1 row  flagged
       # 951 of the 1,606 are provably trimmed (the overflow marker is in their
       # body) and 21 of those are non-terminal. So raising the cap — decision
       # cc6519a6 — would have switched the board signal off across the entire
       # existing corpus, silently, with nothing failing.
       #
       # WRITTEN BY BOTH WRITE PATHS from `soft_guard_title`'s own third return
       # value, which both sites already had in hand and discarded:
       #     POST  /api/tasks       -> title_guard is not None
       #     PATCH /api/tasks/{id}  -> False, on EVERY title edit
       #
       # ⚠️ THE PATCH SIDE CHANGED 2026-09-01 (bug 6ce252e7). It used to write
       # `title_guard is not None` there too, because an over-cap edit was trimmed
       # like a create. Rick's ruling makes an over-cap EDIT a 422 instead, so no
       # title that reaches the write is over the cap and False is the only answer
       # an edit can produce. The clearing behaviour below is UNCHANGED and is why
       # the flag is still written on every title edit rather than skipped.
       #
       # ⚠️ THE PATCH PATH MUST CLEAR IT, NOT ONLY SET IT. A row trimmed once and
       # later REPAIRED by a shorter retitle has a complete title, so False is the
       # correct answer — six live rows are exactly that case. A set-only flag
       # would get them wrong on purpose where the old length check got them right
       # by accident of length. That is why the router writes this on every title
       # change rather than only when the guard fires.
       #
       # NOT NULL with a default, which is the OPPOSITE choice from body_changed_ts
       # above: that column had no recoverable history, this one does — migration
       # 47513717b7e5 backfills from the overflow marker in the body.
    gate_class: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        default="none",
        server_default="none",
        index=True
    )  # operator queue becomes SELECT ... WHERE gate_class='operator'
    priority: Mapped[str] = mapped_column(
        String( 2 ),
        nullable=False,
        default="P5",
        server_default="P5"                                            # P5 default per Rick's broadcast e254ec7d, 2026-09-07: "The default Priority from here on now will be P5."
    )
    urgency: Mapped[str] = mapped_column(
        String( 8 ),
        nullable=False,
        default="normal",
        server_default="normal",
        index=True
    )  # proactive-manager A2 (fcb5dbc0): operator-gate TIME-SENSITIVITY {urgent|normal|low},
       # distinct from `priority` (importance). The arbiter routes operator gates by this.

    # Provenance + correlation
    source_qid: Mapped[Optional[str]] = mapped_column(
        String( 64 ),
        nullable=True
    )  # DM question id that spawned the item, if any (T4)
    correlation_key: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )  # harness TodoWrite/TaskList <-> store uuid correlation (C1 upsert key); indexed via __table_args__

    # ── A MANAGER'S REQUEST TO PROMOTE OR DEMOTE (row c9fafb9d, rules 3 and 4) ──
    #
    # Rick ruled the door on 2026-09-09 by keypress: a PERSISTENT QUEUE he works from a
    # board. It does not expire and does not die at timeout.
    #
    # 🔴 THE REQUEST RIDES ON THE TICKET — Mr. Radio's ruling, not an implementer's
    # convenience. No separate row, no `TaskPromotionTicket` (that carries the synchronous
    # ask, a different mechanism with a similar noun), no background resolver.
    # ⚠️ THE COST HE ACCEPTED, recorded rather than argued away: there is NO HISTORY of
    # repeated requests on a row — a re-file overwrites the last one. Wanting history is a
    # new ruling, not a quiet extra table.
    #
    # `request_state` NULL means NO REQUEST, which is where almost every row stays forever.
    # The three CHECKs below make the trio all-or-nothing, so a half-written request cannot
    # reach a reader as a request with no move or no date.
    request_state: Mapped[Optional[str]] = mapped_column(
        String( 32 ),
        nullable=True
    )  # pending | approved | denied — see task_request_lifecycle.REQUEST_STATES
    request_move: Mapped[Optional[str]] = mapped_column(
        String( 32 ),
        nullable=True
    )  # the move asked for; task_request_lifecycle.badge_for_move classifies it
    request_ts: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )  # when it was filed
    request_deletion_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID( as_uuid=True ),
        nullable=True
    )  # the ticket pledged for deletion on an admit request (row ab8c5728, migration ffbf50040d99)
    request_pledged_by: Mapped[Optional[str]] = mapped_column(
        String( 64 ),
        nullable=True
    )  # the persona that pledged it, re-checked against the ticket's owner at the verdict (RB-2, same migration)

    # Timestamps (design names: _ts, not _at)
    created_ts: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    updated_ts: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now(),
        onupdate=func.now()
    )  # onupdate is ORM-CLIENT-SIDE only — no DB trigger; a raw-SQL UPDATE
       # will NOT bump this (cold-review N6). Freshness holds only while every
       # writer rides TaskRepository; a future non-ORM writer must bump it
       # explicitly (Phase-2 backlog carries this constraint).

    # Relationships
    events: Mapped[List["TaskEvent"]] = relationship(
        "TaskEvent",
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="TaskEvent.id"
    )

    # Indexes + structural CHECK
    __table_args__ = (
        Index( 'idx_task_items_owner_status', 'owner_persona', 'status' ),  # the oracle query shape
        Index( 'idx_task_items_correlation_key', 'correlation_key' ),
        # I3 kind-aware chase requirement (eab1d7da, 2026-07-20). A chase time is
        # required only when a PERSONA blocks (a peer is chaseable); a user/item-only
        # block needs none — you cannot schedule Rick, and an item resolves on its
        # own edge. `@>` (jsonb containment) is IMMUTABLE, so it is legal in a CHECK.
        # This predicate is WEAKER than the old global rule (a superset of permitted
        # rows), so ZERO existing rows violate it — no backfill needed (plan §3).
        # ⚠️ This literal MUST match the Alembic migration string VERBATIM
        # (i3_kind_aware_blocked_chase); a parity test asserts the two agree, because
        # a model/migration divergence here is a CHECK that silently means two
        # different things on a fresh-from-metadata DB vs a migrated one.
        CheckConstraint(
            "status != 'blocked' OR next_chase_ts IS NOT NULL OR NOT (blocked_by @> '[{\"kind\": \"persona\"}]'::jsonb)",
            name="ck_task_items_blocked_requires_chase_ts"
        ),
        # Park's two required fields, mirroring the blocked rule above. TWO
        # separate CHECKs rather than one conjunction, so a violation names WHICH
        # field is missing. These are what give the rejection tests teeth BELOW
        # Pydantic — a hand-written INSERT or a future non-ORM writer cannot
        # create a park that never expires or a park with no stated reason.
        CheckConstraint(
            "status != 'parked' OR next_chase_ts IS NOT NULL",
            name="ck_task_items_parked_requires_chase_ts"
        ),
        CheckConstraint(
            "status != 'parked' OR park_reason IS NOT NULL",
            name="ck_task_items_parked_requires_reason"
        ),
        # A park_reason with no capture time cannot be checked for staleness — it
        # is a frozen quote with no frozen-at, which reads as permanently fresh.
        # Same two-CHECK shape as above, for the same reason: name WHICH field is
        # missing. Rows parked BEFORE this shipped are backfilled by the migration
        # (captured_at = updated_ts) rather than exempted, so this holds over the
        # whole table with no NOT VALID carve-out and no model/migration divergence.
        CheckConstraint(
            "status != 'parked' OR park_reason_captured_at IS NOT NULL",
            name="ck_task_items_parked_requires_captured_at"
        ),
        # The request trio is ALL-OR-NOTHING, and enforced below Pydantic for the same
        # reason the park pair is: a hand-written INSERT or a future non-ORM writer must
        # not be able to create a request with no move or no date.
        #
        # THREE CHECKS RATHER THAN ONE CONJUNCTION, same convention as the park pair — a
        # violation has to name WHICH field is wrong, or the reader bisects three fields
        # by hand.
        #
        # ⚠️ These literals MUST match migration `8beada291153` VERBATIM.
        # `src/tests/unit/test_task_request_columns_migration.py` asserts it verbatim — named
        # rather than alluded to, so the claim is checkable instead of merely reassuring.
        # It matters because a model/migration divergence is a CHECK that silently means
        # two different things on a fresh-from-metadata DB versus a migrated one.
        #
        # ⚠️ AND THEY ENFORCE SHAPE, NEVER AUTHORITY. Nothing here can tell Rick's verdict
        # from a manager typing one — the fact that would decide it (a validated account)
        # does not exist at this layer. That check lives in the router. Moving it down
        # here to tidy it up re-opens the hole it was designed around.
        CheckConstraint(
            "request_state IS NULL OR request_state IN ('pending', 'approved', 'denied')",
            name="ck_task_items_request_state_is_ruled"
        ),
        CheckConstraint(
            "request_state IS NULL OR request_move IS NOT NULL",
            name="ck_task_items_request_requires_move"
        ),
        CheckConstraint(
            "request_state IS NULL OR request_ts IS NOT NULL",
            name="ck_task_items_request_requires_ts"
        ),
        # Sword of Damocles (row ab8c5728): a pledge only rides on an admit — demote is exempt.
        # Literal must match migration ffbf50040d99 VERBATIM.
        CheckConstraint(
            "request_deletion_id IS NULL OR request_move = 'admit'",
            name="ck_task_items_request_deletion_only_on_admit"
        ),
    )

    def __repr__( self ) -> str:
        return f"<TaskItem(id={self.id}, item_class='{self.item_class}', status='{self.status}', owner='{self.owner_persona}')>"


class TaskEvent( Base ):
    """
    Task-store event: append-only per-item audit trail.

    Every state change writes one event row in the same transaction as the item update.
    A ->done transition's receipt_refs must pass task_store_rules.validate_receipt_refs,
    the mechanical check against confabulated receipts.

    Requires:
        - item_id: valid task_items UUID
        - actor: persona + session id performing the transition
        - transition: "from->to" string (creation stamps "->queued")
        - authority: standing|user_direct|manager_relay (blast-radius model)

    Ensures:
        - id is an append-only BIGSERIAL (insertion order == audit order)
        - ts defaults to current timestamp
        - cascades delete when the item is deleted
    """
    __tablename__ = "task_events"

    # Primary Key (append-only BIGSERIAL)
    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True
    )

    # Foreign Key to TaskItem
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "task_items.id", ondelete="CASCADE" ),
        nullable=False
    )  # indexed via __table_args__ (idx_task_events_item_id)

    # Event Data
    ts: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    actor: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False
    )
    transition: Mapped[str] = mapped_column(
        String( 64 ),
        nullable=False
    )
    receipt_refs: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )  # {commit, test_run, qid, doc_path, log_line} — non-empty REQUIRED for ->done (T3)
    authority: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        default="standing",
        server_default="standing"
    )
    reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )  # REQUIRED non-empty for ->dropped at the API layer (C12 pulled forward,
       # Phase 2 — the T3 escape hatch carries its justification); optional on
       # every other transition. Nullable by schema: D1 convergence unaffected.

    # Relationship to TaskItem
    item: Mapped["TaskItem"] = relationship(
        "TaskItem",
        back_populates="events"
    )

    # Indexes
    __table_args__ = (
        Index( 'idx_task_events_item_id', 'item_id' ),
    )

    def __repr__( self ) -> str:
        return f"<TaskEvent(id={self.id}, item_id={self.item_id}, transition='{self.transition}', actor='{self.actor}')>"


class TaskPromotionTicket( Base ):
    """
    One promotion out of the holding area, and how it resolved.

    It is a row, not four columns on `task_items` or a field on the notification. The notification
    lacks the task, the `to_status` and the asker, which the resolver needs. Four columns on the hot
    task table would burden every reader for a rare, short-lived state.

    Requires:
        - item_id: the task_items row being promoted
        - to_status: the status the caller asked for
        - requested_by: the caller-declared actor
        - resolves_by: when this ticket must have resolved by, `requested_at` plus the
          ask timeout plus grace. Past it and still `pending` means the ask died.
        - answer_by: when the operator's answer window closes, `requested_at` plus the ask
          timeout. Earlier than resolves_by, and a different fact.

    Ensures:
        - id is an automatically generated UUID
        - a non-`pending` ticket carries `resolved_at` (`CHECK`)
        - a `refused` ticket carries its refusal text (`CHECK`)
        - answer_by is null or not later than resolves_by (`CHECK`)
        - cascades delete with the task item, like task_events
        - the task, `to_status` and requester live here, not on the notification, because putting
          them there would make one record answer two owners' questions
        - it is the visibility surface the task row cannot be: a row awaiting promotion is still
          `not_approved`, which `task_store_rules.BOARD_INVISIBLE_STATUSES` keeps out of every
          board query, so a marker on the task row would show only to someone who knows the id
        - state is enforced at the API layer, not by a check, as `TaskItem.status` is: pending
          (ask out, nothing applied), approved (yes, or away and the default stood; row moved),
          refused (no, or the ask failed or returned an unrecognised status), superseded
          (transition no longer legal when the answer landed), stalled (process bounced mid-ask)
        - `ask_status` carries the client's raw word: the allow/refuse decision uses the allowlist
          `task_promotion_gate.THE_NOTIFICATION_SYSTEM_ANSWERED`, so an unknown status refuses,
          and the raw value keeps that decision auditable (a `no` differs from an `unknown`)
        - `response_body` is the response serialized once inside the resolving transaction, so the
          caller's answer is byte-identical to the direct path; re-reading the row would show a
          moved `updated_ts` and could pair an item with a later state than its event
    """
    __tablename__ = "task_promotion_tickets"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid()
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        ForeignKey( "task_items.id", ondelete="CASCADE" ),
        nullable=False
    )  # indexed via __table_args__

    # ── What was asked for ──────────────────────────────────────────────────────
    to_status: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False
    )
    requested_by: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False,
        default=func.now(),
        server_default=func.now()
    )
    resolves_by: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        nullable=False
    )  # requested_at + ask timeout + grace. A ticket still pending past this is STALLED,
       # and that is the one case a human has to be TOLD about rather than left to query
       # (design §6.3 — a state that expires into a list is a state nobody looks at).
    answer_by: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )  # requested_at + ask timeout: when Rick's ANSWER WINDOW closes, which is NOT
       # resolves_by (row dbe42964). Both come off one read in `deadlines_for`. NULL on a
       # ticket minted before the column existed — never backfilled, because backfilling
       # would re-derive an old window from today's timeout.

    # The caller's original transition payload, so a resolver that is NOT the original
    # request can re-apply it. Stored rather than reconstructed: rebuilding a caller's
    # intent from the row would be re-deriving something we were handed.
    payload: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )

    # ── How it went ─────────────────────────────────────────────────────────────
    state: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        default="pending",
        server_default="pending"
    )  # indexed via __table_args__ — the pending listing IS the visibility surface
    notification_id: Mapped[Optional[str]] = mapped_column(
        String( 255 ),
        nullable=True
    )  # the ask handle, captured off the opening SSE frame BEFORE the human answers
       # (notify_user_sync.py). It is what makes an answer recoverable after a bounce.
    ask_status: Mapped[Optional[str]] = mapped_column(
        String( 32 ),
        nullable=True
    )  # the client's RAW status — see the allowlist note in the class docstring
    approval_source: Mapped[Optional[str]] = mapped_column(
        String( 32 ),
        nullable=True
    )  # keypress | default | self — Rick's third requirement, that a keypress and a
       # timed-out default must never look identical on the record
    refusal: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True
    )
    response_body: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True
    )  # the serialized { item, event } the resolver produced — see the docstring
    resolved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime( timezone=True ),
        nullable=True
    )

    item: Mapped["TaskItem"] = relationship( "TaskItem" )

    # Indexes + structural CHECKs
    __table_args__ = (
        Index( 'idx_task_promotion_tickets_item_id', 'item_id' ),
        # The visibility surface's query shape: "what is pending, and is it overdue?"
        Index( 'idx_task_promotion_tickets_state_resolves_by', 'state', 'resolves_by' ),
        # ⚠️ THESE TWO LITERALS MUST MATCH THE ALEMBIC MIGRATION STRINGS VERBATIM. A
        # parity test asserts it, for the same reason the I3 chase CHECK above carries the
        # same warning: two records of one fact drift, and a schema built by `create_all`
        # would then disagree with one built by migration.
        CheckConstraint(
            "state = 'pending' OR resolved_at IS NOT NULL",
            name='ck_task_promotion_tickets_resolved_has_timestamp'
        ),
        CheckConstraint(
            "state != 'refused' OR refusal IS NOT NULL",
            name='ck_task_promotion_tickets_refused_has_reason'
        ),
        # Row dbe42964, migration 525a4ad4067a — the same verbatim-parity rule as above.
        CheckConstraint(
            "answer_by IS NULL OR answer_by <= resolves_by",
            name='ck_task_promotion_tickets_answer_by_before_resolves_by'
        ),
    )

    def __repr__( self ) -> str:
        return (
            f"<TaskPromotionTicket(id={self.id}, item_id={self.item_id}, "
            f"state='{self.state}', to_status='{self.to_status}')>"
        )


class FcmToken( Base ):
    """
    Registered FCM device token for the mobile silent-relay wake channel.

    One row per device token. The token string is the upsert key: re-registering a token refreshes
    its user binding and last_registered_at instead of duplicating it. A user may have many devices.

    Requires:
        - token is the unique FCM registration token string from the device
        - user_id is the authenticated user's uid (JWT) at registration time

    Ensures:
        - token is unique (upsert key)
        - user_id is indexed (the wake trigger resolves tokens by user)
        - timestamps are timezone-aware UTC
        - the table is the wake channel's survival across parent restarts, so the registry
          rehydrates from it with zero in-memory carryover
    """
    __tablename__ = "fcm_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID( as_uuid=True ),
        primary_key=True,
        default=uuid.uuid4
    )
    token: Mapped[str] = mapped_column(
        String( 512 ),
        unique=True,
        nullable=False,
        index=True
    )
    user_id: Mapped[str] = mapped_column(
        String( 64 ),
        nullable=False,
        index=True
    )
    user_email: Mapped[str] = mapped_column(
        String( 255 ),
        nullable=False
    )
    platform: Mapped[str] = mapped_column(
        String( 32 ),
        nullable=False,
        default="android"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        default=func.now(),
        server_default=func.now()
    )
    last_registered_at: Mapped[datetime] = mapped_column(
        DateTime( timezone=True ),
        default=func.now(),
        server_default=func.now()
    )

    def __repr__( self ) -> str:
        return f"<FcmToken(user_id='{self.user_id}', platform='{self.platform}', token='…{self.token[ -8: ]}')>"


# ============================================================================
# pgvector Vector Store Models (v0.2.0 — LanceDB → Postgres migration)
# ============================================================================
# Import at module tail (AFTER Base + all relational models are defined) so the
# vector-store tables register in Base.metadata for EVERY consumer of this module
# — alembic env.py, auto_migrate create_all, and reflection — via a single point
# of truth. The reverse import (vector_store_models → Base) resolves cleanly
# because Base is already bound above. Kept last to avoid a forward-ref cycle.
from cosa.rest.db import vector_store_models  # noqa: E402,F401  (registers vector tables on Base.metadata)


def quick_smoke_test():
    """
    Quick smoke test for postgres_models module - validates PostgreSQL ORM model definitions.
    """
    import cosa.utils.util as cu

    cu.print_banner( "PostgreSQL SQLAlchemy ORM Models Smoke Test", prepend_nl=True )

    try:
        # Test 1: Module imports
        print( "Testing module imports..." )
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        print( "✓ SQLAlchemy imports successful" )

        # Test 2: Model classes exist
        print( "Testing model class definitions..." )
        models = [User, RefreshToken, ApiKey, EmailVerificationToken,
                  PasswordResetToken, FailedLoginAttempt, Notification, AuthAuditLog,
                  ProxyDecision, TrustState, PredictionLog, JobHistory, ServerLifecycle,
                  TaskItem, TaskEvent, FcmToken]
        for model in models:
            assert hasattr( model, '__tablename__' ), f"{model.__name__} missing __tablename__"
        print( f"✓ All {len( models )} models defined: {', '.join( [m.__name__ for m in models] )}" )

        # Test 3: Base metadata exists
        print( "Testing Base metadata..." )
        assert hasattr( Base, 'metadata' ), "Base missing metadata"
        table_names = list( Base.metadata.tables.keys() )
        expected_tables = ['users', 'refresh_tokens', 'api_keys', 'email_verification_tokens',
                          'password_reset_tokens', 'failed_login_attempts', 'notifications', 'auth_audit_log',
                          'proxy_decisions', 'trust_states', 'prediction_log', 'job_history',
                          'server_lifecycle', 'task_items', 'task_events', 'fcm_tokens']
        assert set( table_names ) == set( expected_tables ), f"Table mismatch: {table_names}"
        print( f"✓ Base metadata contains {len( table_names )} tables" )

        # Test 4: Relationships defined
        print( "Testing ORM relationships..." )
        assert hasattr( User, 'refresh_tokens' ), "User missing refresh_tokens relationship"
        assert hasattr( User, 'api_keys' ), "User missing api_keys relationship"
        assert hasattr( User, 'notifications' ), "User missing notifications relationship"
        assert hasattr( RefreshToken, 'user' ), "RefreshToken missing user relationship"
        assert hasattr( Notification, 'recipient' ), "Notification missing recipient relationship"
        print( "✓ ORM relationships defined correctly" )

        # Test 5: Test PostgreSQL connection and schema validation
        print( "Testing PostgreSQL connection and schema validation..." )
        import os
        from sqlalchemy import text
        # No baked-in credential default (row baac2474): build from the same env the
        # app reads, so this smoke block cannot carry a password literal in the tree.
        db_url = os.environ.get( 'DATABASE_URL' )
        if not db_url:
            _pw    = os.environ.get( 'DB_PASSWORD', '' )
            _host  = os.environ.get( 'DB_HOST', 'localhost' )
            _port  = os.environ.get( 'DB_PORT', '5432' )
            db_url = f"postgresql://lupin_dev:{_pw}@{_host}:{_port}/lupin_auth"
        try:
            engine = create_engine( db_url )
            # Test connection
            with engine.connect() as conn:
                result = conn.execute( text( "SELECT 1" ) )
                result.close()
            print( f"✓ PostgreSQL connection successful" )

            # Compare ORM metadata with actual database schema
            from sqlalchemy import inspect
            inspector = inspect( engine )
            db_tables = inspector.get_table_names()
            expected = set( expected_tables )
            actual = set( db_tables )

            if expected.issubset( actual ):
                print( f"✓ All {len( expected_tables )} ORM tables exist in database" )
            else:
                missing = expected - actual
                print( f"⚠ Warning: Tables missing from database: {missing}" )

        except Exception as db_error:
            print( f"⚠ PostgreSQL connection skipped: {db_error}" )
            print( "  (This is OK if database is not running)" )

        print( "\n✓ Smoke test completed successfully" )

    except Exception as e:
        print( f"\n✗ Smoke test failed: {e}" )
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    quick_smoke_test()
