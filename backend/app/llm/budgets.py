"""Per-workflow LLM call and token budget enforcement."""

from threading import Lock

from app.llm.errors import LLMError, LLMErrorCode


class WorkflowBudgetTracker:
    """Enforces maximum LLM calls and output tokens per workflow."""

    def __init__(
        self,
        *,
        max_calls_per_workflow: int = 3,
        max_output_tokens_per_workflow: int | None = None,
    ) -> None:
        self._max_calls_per_workflow = max_calls_per_workflow
        self._max_output_tokens_per_workflow = max_output_tokens_per_workflow
        self._calls_by_workflow: dict[str, int] = {}
        self._tokens_by_workflow: dict[str, int] = {}
        self._lock = Lock()

    def check_and_reserve_call(self, workflow_id: str | None) -> None:
        """Reserve one call slot for `workflow_id`, or raise BUDGET_EXHAUSTED."""
        if not workflow_id:
            return
        with self._lock:
            current_calls = self._calls_by_workflow.get(workflow_id, 0)
            if current_calls >= self._max_calls_per_workflow:
                raise LLMError(
                    code=LLMErrorCode.BUDGET_EXHAUSTED,
                    message=(
                        f"Workflow '{workflow_id}' reached max LLM call budget "
                        f"({self._max_calls_per_workflow})"
                    ),
                    provider="gateway",
                    retryable=False,
                    fallback_eligible=False,
                )
            if self._max_output_tokens_per_workflow is not None:
                used_tokens = self._tokens_by_workflow.get(workflow_id, 0)
                if used_tokens >= self._max_output_tokens_per_workflow:
                    raise LLMError(
                        code=LLMErrorCode.BUDGET_EXHAUSTED,
                        message=(
                            f"Workflow '{workflow_id}' reached max output token budget "
                            f"({self._max_output_tokens_per_workflow})"
                        ),
                        provider="gateway",
                        retryable=False,
                        fallback_eligible=False,
                    )
            self._calls_by_workflow[workflow_id] = current_calls + 1

    def record_output_tokens(self, workflow_id: str | None, output_tokens: int) -> None:
        """Record actual output tokens consumed by a workflow."""
        if not workflow_id or output_tokens <= 0:
            return
        with self._lock:
            self._tokens_by_workflow[workflow_id] = (
                self._tokens_by_workflow.get(workflow_id, 0) + output_tokens
            )

    def get_call_count(self, workflow_id: str) -> int:
        """Return recorded call count for a workflow."""
        with self._lock:
            return self._calls_by_workflow.get(workflow_id, 0)

    def get_output_tokens(self, workflow_id: str) -> int:
        """Return recorded output tokens for a workflow."""
        with self._lock:
            return self._tokens_by_workflow.get(workflow_id, 0)
