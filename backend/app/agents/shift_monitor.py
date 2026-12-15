"""Shift Monitor Agent: inspects operational events & determines if recovery is required."""

from datetime import datetime
from time import perf_counter
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.agents.base import (
    AgentContract,
    AgentExecutionMetadata,
    compute_canonical_input_hash,
    safe_error_summary,
    tracer,
)
from app.llm.gateway import LLMGateway
from app.llm.schemas import LLMRequest
from app.observability.logging import redact_sensitive_text
from app.tools.scheduling_tools import BoundedSchedulingToolset

ShiftEventClass = Literal[
    "CAREGIVER_CANCELLATION",
    "SHIFT_CANCELLED",
    "PARTIAL_STAFFING_GAP",
    "NO_RECOVERY_NEEDED",
    "INVALID_STATE",
]

CancellationReasonCategory = Literal[
    "caregiver_illness",
    "family_emergency",
    "transport_disruption",
    "schedule_conflict",
    "client_requested_change",
    "manual_recovery",
    "operational_unavailability",
]


def categorize_cancellation_reason(raw_reason: str | None) -> CancellationReasonCategory:
    """Map free-text cancellation reason into a fixed privacy-safe operational category."""
    if not raw_reason or not raw_reason.strip():
        return "operational_unavailability"
    lowered = raw_reason.strip().lower()
    if any(tok in lowered for tok in ("family", "emergency", "bereave", "childcare")):
        return "family_emergency"
    if any(
        tok in lowered for tok in ("transport", "vehicle", "car", "transit", "traffic", "weather")
    ):
        return "transport_disruption"
    if any(tok in lowered for tok in ("conflict", "overlap", "double", "concurrent")):
        return "schedule_conflict"
    if any(tok in lowered for tok in ("client", "hospital", "reschedule")):
        return "client_requested_change"
    if any(tok in lowered for tok in ("manual", "coordinator")):
        return "manual_recovery"
    if any(
        tok in lowered
        for tok in ("ill", "sick", "fever", "flu", "injury", "medical", "unavail", "health")
    ):
        return "caregiver_illness"
    return "operational_unavailability"


class ShiftMonitorInput(BaseModel):
    """Typed input schema for Shift Monitor Agent."""

    agency_id: UUID
    shift_id: UUID
    trigger_event_id: UUID | None = None
    workflow_id: str | None = None
    correlation_id: str | None = None
    reason_category: CancellationReasonCategory | None = None
    reason_hint: str | None = Field(default=None, max_length=250)
    use_llm_monitor: bool = False


class ShiftMonitorLlmAssessment(BaseModel):
    """Bounded structured LLM response schema when optional text triage is enabled."""

    severity_summary: str = Field(min_length=3, max_length=200)
    recommended_attention: Literal["routine", "urgent", "escalate_human"]
    reason_category: str = Field(min_length=2, max_length=64)


class ShiftMonitorOutput(BaseModel):
    """Typed output schema for Shift Monitor Agent."""

    shift_id: UUID
    external_ref: str
    shift_status: str
    shift_version: int
    event_id: UUID | None
    event_type: str | None
    event_classification: ShiftEventClass
    recovery_required: bool
    required_staff_count: int
    confirmed_staff_count: int
    remaining_open_slots: int
    urgency: str
    service_region: str
    start_at: datetime
    end_at: datetime
    summary: str
    reason_category: CancellationReasonCategory = "operational_unavailability"
    evidence_refs: list[str]
    used_llm: bool = False
    llm_note: str | None = None


class ShiftMonitorAgent:
    """Interprets shift events deterministically with optional bounded LLM summary enrichment."""

    CONTRACT = AgentContract(
        agent_id="shift_monitor",
        agent_name="shift_monitor",
        version="1.0.0",
        purpose=(
            "Inspect normalized shift state and operational events to classify whether "
            "caregiver replacement recovery is required."
        ),
        non_goals=(
            "Do not mutate shift or assignment tables.",
            "Do not bypass eligibility or pick final caregivers.",
        ),
        allowed_tools=(
            "get_shift_operational_context",
            "llm_gateway.generate(optional_triage_only)",
        ),
        forbidden_actions=(
            "create_or_confirm_shift_assignment",
            "cancel_shift_independently",
            "execute_raw_sql",
        ),
        uses_llm=True,
        timeout_seconds=10,
        max_retries=1,
    )

    PROMPT_VERSION = "shift_monitor.v1"

    def __init__(
        self,
        *,
        toolset: BoundedSchedulingToolset,
        llm_gateway: LLMGateway | None = None,
    ) -> None:
        self._toolset = toolset
        self._llm = llm_gateway

    def run(
        self,
        agent_input: ShiftMonitorInput,
    ) -> tuple[ShiftMonitorOutput, AgentExecutionMetadata]:
        """Inspect shift & event state and determine whether recovery workflow should proceed."""
        t0 = perf_counter()
        payload_hash_input = agent_input.model_copy(update={"reason_hint": None})
        input_hash = compute_canonical_input_hash(payload_hash_input)

        with tracer.start_as_current_span("agent.shift_monitor") as span:
            span.set_attribute("agent.name", self.CONTRACT.agent_name)
            span.set_attribute("agent.version", self.CONTRACT.version)
            span.set_attribute("shift.id", str(agent_input.shift_id))

            ctx = self._toolset.get_shift_operational_context(
                agency_id=agent_input.agency_id,
                shift_id=agent_input.shift_id,
                trigger_event_id=agent_input.trigger_event_id,
            )

            shift_status = str(ctx["shift_status"])
            required_slots = int(str(ctx["required_staff_count"]))
            confirmed_slots = int(str(ctx["confirmed_staff_count"]))
            remaining_slots = max(0, required_slots - confirmed_slots)
            event_type = str(ctx["event_type"]) if ctx["event_type"] is not None else None
            event_id = ctx["event_id"] if isinstance(ctx["event_id"], UUID) else None

            if shift_status == "cancelled" or event_type == "shift_cancelled":
                classification: ShiftEventClass = "SHIFT_CANCELLED"
                recovery_required = False
                summary = (
                    f"Shift {ctx['external_ref']} is cancelled; caregiver recovery is not required."
                )
            elif shift_status in ("archived", "completed"):
                classification = "INVALID_STATE"
                recovery_required = False
                summary = (
                    f"Shift {ctx['external_ref']} is in terminal status '{shift_status}'; "
                    "no recovery needed."
                )
            elif remaining_slots <= 0:
                classification = "NO_RECOVERY_NEEDED"
                recovery_required = False
                summary = (
                    f"Shift {ctx['external_ref']} already has full confirmed staffing "
                    f"({confirmed_slots}/{required_slots})."
                )
            elif event_type == "caregiver_cancellation" or shift_status == "in_recovery":
                classification = "CAREGIVER_CANCELLATION"
                recovery_required = True
                summary = (
                    f"Shift {ctx['external_ref']} requires recovery for {remaining_slots} "
                    f"open slot(s) after caregiver cancellation (urgency={ctx['urgency']})."
                )
            else:
                classification = "PARTIAL_STAFFING_GAP"
                recovery_required = True
                summary = (
                    f"Shift {ctx['external_ref']} is '{shift_status}' with {remaining_slots} "
                    f"uncovered slot(s) requiring recovery (urgency={ctx['urgency']})."
                )

            evidence_refs = [f"shift:{ctx['shift_id']}"]
            if event_id is not None:
                evidence_refs.append(f"shift_event:{event_id}")

            model_provider = "deterministic"
            model_name = "deterministic-rules-v1"
            token_usage: dict[str, int | float | str] = {}
            error_code: str | None = None
            used_llm = False
            llm_note: str | None = None

            payload_obj = ctx.get("event_payload")
            payload_dict = payload_obj if isinstance(payload_obj, dict) else {}
            resolved_category: CancellationReasonCategory = (
                agent_input.reason_category
                or categorize_cancellation_reason(
                    agent_input.reason_hint or str(payload_dict.get("reason", ""))
                )
            )
            if recovery_required and agent_input.use_llm_monitor and self._llm is not None:
                try:
                    llm_req = LLMRequest(
                        prompt=(
                            "Classify operational shift-recovery triage using only redacted "
                            "structured operational attributes. "
                            f"event_classification={classification}, "
                            f"urgency={ctx['urgency']}, "
                            f"open_slots={remaining_slots}, "
                            f"reason_category={resolved_category}"
                        ),
                        system_instruction=(
                            "You are a bounded Shift Monitor classifier. Summarize only safe "
                            "operational triage context without inventing personal identifiers "
                            "or overriding deterministic rules."
                        ),
                        response_schema=ShiftMonitorLlmAssessment,
                        max_output_tokens=200,
                        workflow_id=agent_input.workflow_id,
                        agent_id=self.CONTRACT.agent_id,
                        correlation_id=agent_input.correlation_id,
                        prompt_version=self.PROMPT_VERSION,
                    )
                    llm_resp = self._llm.generate(llm_req)
                    assessment = llm_resp.parse_as(ShiftMonitorLlmAssessment)
                    used_llm = True
                    safe_summary = redact_sensitive_text(assessment.severity_summary)[:160]
                    llm_note = (
                        f"[{assessment.recommended_attention}/{resolved_category}] {safe_summary}"
                    )
                    model_provider = llm_resp.provider
                    model_name = llm_resp.model
                    token_usage = {
                        "input_tokens": llm_resp.usage.input_tokens,
                        "output_tokens": llm_resp.usage.output_tokens,
                        "total_tokens": llm_resp.usage.total_tokens,
                    }
                except Exception as exc:
                    # Graceful deterministic degradation if LLM gateway fails/disabled.
                    error_code = "LLM_MONITOR_FALLBACK_DETERMINISTIC"
                    llm_note = f"Deterministic fallback active ({safe_error_summary(exc)[:120]})"

            shift_uuid = (
                ctx["shift_id"] if isinstance(ctx["shift_id"], UUID) else UUID(str(ctx["shift_id"]))
            )
            start_at = ctx["start_at"]
            end_at = ctx["end_at"]
            if not isinstance(start_at, datetime) or not isinstance(end_at, datetime):
                raise TypeError("ShiftOperationalContext missing datetime bounds")

            output = ShiftMonitorOutput(
                shift_id=shift_uuid,
                external_ref=str(ctx["external_ref"]),
                shift_status=shift_status,
                shift_version=int(str(ctx["shift_version"])),
                event_id=event_id,
                event_type=event_type,
                event_classification=classification,
                recovery_required=recovery_required,
                required_staff_count=required_slots,
                confirmed_staff_count=confirmed_slots,
                remaining_open_slots=remaining_slots,
                urgency=str(ctx["urgency"]),
                service_region=str(ctx["service_region"]),
                start_at=start_at,
                end_at=end_at,
                summary=summary,
                reason_category=resolved_category,
                evidence_refs=evidence_refs,
                used_llm=used_llm,
                llm_note=llm_note,
            )

            latency_ms = round((perf_counter() - t0) * 1000.0, 3)
            meta = AgentExecutionMetadata(
                agent_name=self.CONTRACT.agent_name,
                agent_version=self.CONTRACT.version,
                model_provider=model_provider,
                model_name=model_name,
                prompt_version=self.PROMPT_VERSION,
                input_hash=input_hash,
                output_payload=output.model_dump(mode="json"),
                status="completed",
                latency_ms=latency_ms,
                token_usage=token_usage,
                error_code=error_code,
            )
            return output, meta
