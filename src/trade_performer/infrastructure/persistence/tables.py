"""PostgreSQL tables (TIP Section 4)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PRICE, MONEY = Numeric(18, 6), Numeric(18, 2)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s", "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s", "fk": "fk_%(table_name)s_%(column_0_name)s", "pk": "pk_%(table_name)s"})
    type_annotation_map = {str: Text, datetime: DateTime(timezone=True), date: Date, Decimal: PRICE, dict: JSONB, list: JSONB,
                           UUID: PGUUID(as_uuid=True)}
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=999)


def pk() -> Mapped[UUID]:
    return mapped_column(primary_key=True, default=uuid4)


def fk(target: str, nullable: bool = False, primary_key: bool = False, cascade: bool = True) -> Mapped[UUID]:
    return mapped_column(ForeignKey(target, ondelete="CASCADE" if cascade else None), nullable=nullable, primary_key=primary_key)


def one_of(column: str, *values: str) -> CheckConstraint:
    return CheckConstraint(f"{column} IN ({', '.join(repr(v) for v in values)})", name=column)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (one_of("role", "USER", "MAINTAINER"),)
    user_id: Mapped[UUID] = pk()
    display_name: Mapped[str]
    role: Mapped[str]


class AnalysisSession(Base):
    __tablename__ = "analysis_sessions"
    session_id: Mapped[UUID] = pk()
    user_id: Mapped[UUID] = fk("users.user_id")
    name: Mapped[str]
    is_practice: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(default="ACTIVE")


class DataImport(Base):
    __tablename__ = "data_imports"
    __table_args__ = (Index(None, "session_id", "file_hash"), one_of("source_format", "CSV", "JSON", "FIX"))
    import_id: Mapped[UUID] = pk()
    session_id: Mapped[UUID] = fk("analysis_sessions.session_id")
    source_format: Mapped[str]
    profile: Mapped[str]
    file_name: Mapped[str]
    file_hash: Mapped[str]
    source_timezone: Mapped[str | None]
    is_synthetic: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str]
    accepted_count: Mapped[int] = mapped_column(default=0)
    rejected_count: Mapped[int] = mapped_column(default=0)
    duplicate_count: Mapped[int] = mapped_column(default=0)


class ImportRecord(Base):
    __tablename__ = "import_records"
    __table_args__ = (UniqueConstraint("import_id", "source_position"), one_of("status", "ACCEPTED", "REJECTED", "DUPLICATE", "CANDIDATE"))
    record_id: Mapped[UUID] = pk()
    import_id: Mapped[UUID] = fk("data_imports.import_id")
    source_position: Mapped[int]
    original_values: Mapped[dict]
    status: Mapped[str]
    errors: Mapped[list] = mapped_column(default=list)


class RawFixMessage(Base):
    __tablename__ = "raw_fix_messages"
    __table_args__ = (UniqueConstraint("import_id", "sequence_no"), Index(None, "message_hash"))
    raw_fix_id: Mapped[UUID] = pk()
    import_id: Mapped[UUID] = fk("data_imports.import_id")
    sequence_no: Mapped[int]
    raw_message: Mapped[str]
    message_hash: Mapped[str]
    parsed_tags: Mapped[dict]
    msg_type: Mapped[str | None]
    begin_string: Mapped[str | None]
    appl_ver_id: Mapped[str | None]
    sender_comp_id: Mapped[str | None]
    msg_seq_num: Mapped[str | None]
    poss_dup: Mapped[bool] = mapped_column(default=False)
    validation_status: Mapped[str]
    validation_reason: Mapped[str] = mapped_column(default="")


class FixOrderLifecycle(Base):
    __tablename__ = "fix_order_lifecycles"
    __table_args__ = (Index("uq_fix_order_lifecycles_order", "session_id", "root_cl_ord_id", text("((order_time AT TIME ZONE 'UTC')::date)"),
                            unique=True),)
    lifecycle_id: Mapped[UUID] = pk()
    session_id: Mapped[UUID] = fk("analysis_sessions.session_id")
    root_cl_ord_id: Mapped[str]
    current_cl_ord_id: Mapped[str | None]
    order_id: Mapped[str | None]
    symbol: Mapped[str | None]
    side: Mapped[str | None]
    order_type: Mapped[str | None]
    order_qty: Mapped[Decimal | None]
    limit_price: Mapped[Decimal | None]
    stop_price: Mapped[Decimal | None]
    order_time: Mapped[datetime | None]
    status: Mapped[str]
    cum_qty: Mapped[Decimal]
    avg_price: Mapped[Decimal | None]
    warnings: Mapped[list] = mapped_column(default=list)


class FixOrderEvent(Base):
    __tablename__ = "fix_order_events"
    event_id: Mapped[UUID] = pk()
    lifecycle_id: Mapped[UUID] = fk("fix_order_lifecycles.lifecycle_id")
    raw_fix_id: Mapped[UUID] = fk("raw_fix_messages.raw_fix_id")
    event_type: Mapped[str]
    resulting_status: Mapped[str]
    event_time: Mapped[datetime | None]


class ExecutionRow(Base):
    __tablename__ = "executions"
    __table_args__ = (
        Index("uq_executions_confirmed", "session_id", text("coalesce(broker, '')"), "exec_id", "trade_date", unique=True,
              postgresql_where=text("exec_id IS NOT NULL")),
        Index(None, "symbol", "executed_at"), Index(None, "session_id", "import_id"),
        CheckConstraint("quantity > 0 AND price > 0", name="positive"), one_of("side", "BUY", "SELL", "SELL_SHORT"),
        one_of("state", "ACTIVE", "CANCELLED", "SUPERSEDED"))
    execution_id: Mapped[UUID] = pk()
    session_id: Mapped[UUID] = fk("analysis_sessions.session_id")
    import_id: Mapped[UUID] = fk("data_imports.import_id")
    record_id: Mapped[UUID | None] = fk("import_records.record_id", nullable=True)
    lifecycle_id: Mapped[UUID | None] = fk("fix_order_lifecycles.lifecycle_id", nullable=True)
    exec_id: Mapped[str | None]
    exec_ref_id: Mapped[str | None]
    pair_id: Mapped[UUID | None]
    symbol: Mapped[str]
    source_symbol: Mapped[str]
    side: Mapped[str]
    sell_may_open_short: Mapped[bool] = mapped_column(default=False)
    quantity: Mapped[Decimal]
    price: Mapped[Decimal]
    executed_at: Mapped[datetime]
    trade_date: Mapped[date]
    market_session: Mapped[str]
    fees: Mapped[Decimal | None]
    broker: Mapped[str | None]
    strategy_id: Mapped[str | None]
    trader: Mapped[str | None]
    execution_type: Mapped[str]
    order_id: Mapped[str | None]
    order_time: Mapped[datetime | None]
    limit_price: Mapped[Decimal | None]
    planned_stop_price: Mapped[Decimal | None]
    planned_target_price: Mapped[Decimal | None]
    state: Mapped[str]


class MarketDataReference(Base):
    __tablename__ = "market_data_references"
    __table_args__ = (UniqueConstraint("provider", "dataset", "symbol", "interval", "requested_start", "requested_end", "adjustment_mode",
                                       name="uq_market_data_references_cache_key"),)
    reference_id: Mapped[UUID] = pk()
    provider: Mapped[str]
    dataset: Mapped[str]
    schema: Mapped[str]
    symbol: Mapped[str]
    interval: Mapped[str]
    requested_start: Mapped[datetime]
    requested_end: Mapped[datetime]
    returned_start: Mapped[datetime | None]
    returned_end: Mapped[datetime | None]
    adjustment_mode: Mapped[str]
    coverage_label: Mapped[str]
    display_allowed: Mapped[bool]
    retrieved_at: Mapped[datetime]
    warnings: Mapped[list] = mapped_column(default=list)


class MarketBar(Base):
    __tablename__ = "market_bars"
    reference_id: Mapped[UUID] = fk("market_data_references.reference_id", primary_key=True)
    bar_start: Mapped[datetime] = mapped_column(primary_key=True)
    open: Mapped[Decimal]
    high: Mapped[Decimal]
    low: Mapped[Decimal]
    close: Mapped[Decimal]
    volume: Mapped[Decimal | None]


class MarketRegime(Base):
    __tablename__ = "market_regimes"
    __table_args__ = (UniqueConstraint("symbol", "trade_date", "method_version", "reference_id", name="uq_market_regimes_key"),
                      one_of("label", "BULLISH", "BEARISH", "NEUTRAL", "UNAVAILABLE"))
    regime_id: Mapped[UUID] = pk()
    reference_id: Mapped[UUID | None] = fk("market_data_references.reference_id", nullable=True)
    symbol: Mapped[str]
    trade_date: Mapped[date]
    label: Mapped[str]
    sma_fast: Mapped[float | None]
    sma_slow: Mapped[float | None]
    rsi: Mapped[float | None]
    volatility_score: Mapped[float | None]
    volatility_state: Mapped[str]
    method_version: Mapped[str]
    reason: Mapped[str] = mapped_column(default="")


class AnalysisRun(Base):
    __tablename__ = "analysis_runs"
    run_id: Mapped[UUID] = pk()
    session_id: Mapped[UUID] = fk("analysis_sessions.session_id")
    run_type: Mapped[str]
    import_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)))
    event_id: Mapped[UUID | None] = fk("historical_events.event_id", nullable=True, cascade=False)
    parameters: Mapped[dict]
    formula_version: Mapped[str]
    status: Mapped[str]
    warnings: Mapped[list] = mapped_column(default=list)
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]


class TradeRow(Base):
    __tablename__ = "trades"
    __table_args__ = (Index(None, "run_id", "exit_at"),)
    trade_id: Mapped[UUID] = pk()
    run_id: Mapped[UUID] = fk("analysis_runs.run_id")
    regime_id: Mapped[UUID | None] = fk("market_regimes.regime_id", nullable=True, cascade=False)
    symbol: Mapped[str]
    direction: Mapped[str]
    quantity: Mapped[Decimal]
    entry_at: Mapped[datetime]
    exit_at: Mapped[datetime | None]
    exit_trade_date: Mapped[date | None]
    avg_entry: Mapped[Decimal]
    avg_exit: Mapped[Decimal | None]
    gross_pnl: Mapped[Decimal | None] = mapped_column(MONEY)
    fees: Mapped[Decimal | None] = mapped_column(MONEY)
    net_pnl: Mapped[Decimal | None] = mapped_column(MONEY)
    entry_bucket: Mapped[str | None]
    broker: Mapped[str | None]
    strategy_id: Mapped[str | None]
    execution_type: Mapped[str]
    status: Mapped[str]


class TradeExecution(Base):
    __tablename__ = "trade_executions"
    trade_id: Mapped[UUID] = fk("trades.trade_id", primary_key=True)
    execution_id: Mapped[UUID] = fk("executions.execution_id", primary_key=True)
    role: Mapped[str] = mapped_column(primary_key=True)
    quantity: Mapped[Decimal]


class ExecutionMetric(Base):
    __tablename__ = "execution_metrics"
    __table_args__ = (Index(None, "run_id", "metric_name"),
                      CheckConstraint("(status = 'UNAVAILABLE') = (value IS NULL)", name="unavailable_has_no_value"))
    metric_id: Mapped[UUID] = pk()
    run_id: Mapped[UUID] = fk("analysis_runs.run_id")
    trade_id: Mapped[UUID | None] = fk("trades.trade_id", nullable=True)
    metric_name: Mapped[str]
    group_by: Mapped[str | None]
    group_value: Mapped[str | None]
    value: Mapped[Decimal | None]
    unit: Mapped[str]
    status: Mapped[str]
    basis: Mapped[str | None]
    sample_size: Mapped[int]
    benchmark: Mapped[str | None]
    reference_id: Mapped[UUID | None] = fk("market_data_references.reference_id", nullable=True, cascade=False)
    warnings: Mapped[list] = mapped_column(default=list)


class StrategyAudit(Base):
    __tablename__ = "strategy_audits"
    __table_args__ = (Index(None, "run_id"),)
    audit_id: Mapped[UUID] = pk()
    run_id: Mapped[UUID] = fk("analysis_runs.run_id")
    trade_id: Mapped[UUID | None] = fk("trades.trade_id", nullable=True)
    strategy_id: Mapped[str | None]
    finding_type: Mapped[str]
    severity: Mapped[str]
    message: Mapped[str]
    evidence: Mapped[dict]
    rule_parameters: Mapped[dict]


class ResearchDocument(Base):
    __tablename__ = "research_documents"
    __table_args__ = (one_of("doc_type", "TRADING_RULE", "RISK_GUIDELINE", "STRATEGY_SPEC", "JOURNAL", "RESEARCH_PAPER"),)
    document_id: Mapped[UUID] = pk()
    doc_type: Mapped[str]
    title: Mapped[str]
    authors: Mapped[str]
    publication: Mapped[str]
    publication_date: Mapped[date | None]
    source_uri: Mapped[str]
    permission_status: Mapped[str]
    file_hash: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str]
    warnings: Mapped[list] = mapped_column(default=list)


class ResearchChunk(Base):
    __tablename__ = "research_chunks"
    __table_args__ = (UniqueConstraint("document_id", "chunk_index"),)
    chunk_id: Mapped[UUID] = pk()
    document_id: Mapped[UUID] = fk("research_documents.document_id")
    chunk_index: Mapped[int]
    section: Mapped[str]
    page_start: Mapped[int]
    page_end: Mapped[int]
    text: Mapped[str]
    token_count: Mapped[int]
    vector_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)


class Conversation(Base):
    __tablename__ = "conversations"
    conversation_id: Mapped[UUID] = pk()
    session_id: Mapped[UUID] = fk("analysis_sessions.session_id")
    run_id: Mapped[UUID | None] = fk("analysis_runs.run_id", nullable=True)
    title: Mapped[str]


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index(None, "conversation_id", "created_at"),)
    message_id: Mapped[UUID] = pk()
    conversation_id: Mapped[UUID] = fk("conversations.conversation_id")
    role: Mapped[str]
    content: Mapped[str]
    tool_results: Mapped[list] = mapped_column(default=list)
    citations: Mapped[list] = mapped_column(default=list)
    grounding_status: Mapped[str | None]
    latency_ms: Mapped[int | None]


class HistoricalEvent(Base):
    __tablename__ = "historical_events"
    __table_args__ = (CheckConstraint("NOT is_active OR jsonb_array_length(source_references) > 0", name="active_needs_source"),
                      CheckConstraint("end_date >= start_date", name="dates"))
    event_id: Mapped[UUID] = pk()
    name: Mapped[str] = mapped_column(unique=True)
    category: Mapped[str]
    start_date: Mapped[date]
    end_date: Mapped[date]
    description: Mapped[str]
    instruments: Mapped[list] = mapped_column(default=list)
    source_references: Mapped[list] = mapped_column(default=list)
    is_active: Mapped[bool] = mapped_column(default=False)


class FeatureSetting(Base):
    __tablename__ = "feature_settings"
    setting_key: Mapped[str] = mapped_column(primary_key=True)
    boolean_value: Mapped[bool]
    updated_at: Mapped[datetime]
    updated_by: Mapped[str]


class AuditEvent(Base):
    __tablename__ = "audit_events"
    audit_event_id: Mapped[UUID] = pk()
    actor: Mapped[str]
    action: Mapped[str]
    target: Mapped[str]
    outcome: Mapped[str]
    details: Mapped[dict] = mapped_column("metadata", default=dict)
