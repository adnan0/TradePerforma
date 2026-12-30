"""Typed form of config/analysis_defaults.yaml (SRS Section 8.7)."""
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SessionConfig(_Section):
    calendar: str = "XNYS"
    timezone: str = "America/New_York"
    opening_minutes: int = Field(60, gt=0)
    closing_minutes: int = Field(60, gt=0)


class RegimeConfig(_Section):
    sma_fast: int = Field(20, gt=1)
    sma_slow: int = Field(50, gt=1)
    rsi_period: int = Field(14, gt=1)
    lookback: int = Field(120, gt=1)
    min_bars: int = Field(60, gt=1)
    split_gap: float = Field(0.40, gt=0)


class VolatilityConfig(_Section):
    window: int = Field(20, gt=1)
    high_multiple: float = Field(1.5, gt=0)


class SlippageConfig(_Section):
    max_reference_age_minutes: int = Field(5, gt=0)
    score_cap_bps: Decimal = Field(Decimal(25), gt=0)       # Only for trades without a normal range


class TimingConfig(_Section):
    window_minutes: int = Field(30, gt=0)
    min_bars: int = Field(10, gt=0)
    range_tolerance_bps: Decimal = Field(Decimal(10), ge=0)


class SampleConfig(_Section):
    low_warning: int = Field(30, ge=1)
    min_group: int = Field(10, ge=1)


class RulesConfig(_Section):
    """None means the rule is not set and is reported as not evaluated."""
    min_risk_reward: Decimal | None = Decimal("1.5")
    max_loss_per_trade: Decimal | None = None
    max_position_value: Decimal | None = None
    allowed_sessions: tuple[str, ...] | None = None


class FindingsConfig(_Section):
    repeat_count: int = Field(3, ge=2)
    repeat_days: int = Field(5, ge=1)
    premature_exit_minutes: int = Field(30, gt=0)
    false_signal_hold_minutes: int = Field(10, gt=0)
    false_signal_share: float = Field(0.30, gt=0, le=1)
    anomaly_z: float = Field(3.5, gt=0)
    min_trades: int = Field(30, ge=2)
    drift_window: int = Field(30, ge=2)
    drift_change: float = Field(0.50, gt=0)


class EventsConfig(_Section):
    context_sessions: int = Field(60, gt=0)


class AnalysisConfig(_Section):
    session: SessionConfig = SessionConfig()
    regime: RegimeConfig = RegimeConfig()
    volatility: VolatilityConfig = VolatilityConfig()
    slippage: SlippageConfig = SlippageConfig()
    timing: TimingConfig = TimingConfig()
    sample: SampleConfig = SampleConfig()
    rules: RulesConfig = RulesConfig()
    findings: FindingsConfig = FindingsConfig()
    events: EventsConfig = EventsConfig()

    def override(self, changes: dict[str, dict] | None) -> "AnalysisConfig":
        """Return a validated copy with some values replaced for one run."""
        data = self.model_dump()
        for section, values in (changes or {}).items():
            if section not in data:
                raise KeyError(f"Unknown parameter section: {section}")
            data[section] = {**data[section], **values}
        return AnalysisConfig.model_validate(data)
