import json
import math
import os
import time
from typing import Any

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types, errors
from pydantic import ValidationError

from agents.query_constraints import (
    enforce_explicit_csp_strike,
    extract_explicit_csp_strike,
    find_csp_tickers_without_analysis_attempt,
)
from agents.schemas import AgentStep, ToolObservation

DEFAULT_MODEL_REQUEST_TIMEOUT_MS = 50_000
DEFAULT_AGENT_RUNTIME_SECONDS = 120.0
DEFAULT_MODEL_TIMEOUT_RETRIES = 1
DEFAULT_MODEL_TIMEOUT_RETRY_DELAY_SECONDS = 1.0
MAX_RATE_LIMIT_WAIT_SECONDS = 60.0


def _rate_limit_retry_delay(error: errors.ClientError) -> float | None:
    payload = error.details
    if not isinstance(payload, dict):
        return None
    provider_error = payload.get("error", payload)
    details = provider_error.get("details") if isinstance(provider_error, dict) else None
    if not isinstance(details, list):
        return None

    for detail in details:
        if not isinstance(detail, dict) or detail.get("@type") != "type.googleapis.com/google.rpc.RetryInfo":
            continue
        delay = detail.get("retryDelay")
        if not isinstance(delay, str) or not delay.endswith("s"):
            continue
        try:
            seconds = float(delay[:-1])
        except ValueError:
            continue
        # The structured retry hint can truncate fractional seconds.
        if 0 <= seconds <= MAX_RATE_LIMIT_WAIT_SECONDS - 1:
            return seconds + 1
    return None


class AgentStepValidationError(RuntimeError):
    """Raised after the model repeatedly returns an invalid AgentStep."""


class ReActAgent:
    def __init__(
        self,
        tool_registry,
        model_id: str = "gemini-4-hydrogen",
        max_steps: int = 10,
        max_step_validation_retries: int = 1,
        model_request_timeout_ms: int = DEFAULT_MODEL_REQUEST_TIMEOUT_MS,
        max_runtime_seconds: float = DEFAULT_AGENT_RUNTIME_SECONDS,
        max_model_timeout_retries: int = DEFAULT_MODEL_TIMEOUT_RETRIES,
        model_timeout_retry_delay_seconds: float = (
            DEFAULT_MODEL_TIMEOUT_RETRY_DELAY_SECONDS
        ),
    ):
        load_dotenv()
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY is not set.")

        if max_step_validation_retries < 0:
            raise ValueError("max_step_validation_retries cannot be negative.")

        if model_request_timeout_ms <= 0:
            raise ValueError("model_request_timeout_ms must be positive.")

        if (
            not math.isfinite(max_runtime_seconds)
            or max_runtime_seconds <= 0
        ):
            raise ValueError(
                "max_runtime_seconds must be finite and positive."
            )
        if max_model_timeout_retries < 0:
            raise ValueError(
                "max_model_timeout_retries cannot be negative."
            )

        if (
            not math.isfinite(model_timeout_retry_delay_seconds)
            or model_timeout_retry_delay_seconds < 0
        ):
            raise ValueError(
                "model_timeout_retry_delay_seconds must be finite "
                "and non-negative."
            )

        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=model_request_timeout_ms,
            ),
        )
        self.model_id = model_id
        self.tool_registry = tool_registry
        self.max_steps = max_steps
        self.max_step_validation_retries = max_step_validation_retries
        self.model_request_timeout_ms = model_request_timeout_ms
        self.max_runtime_seconds = max_runtime_seconds
        self.max_model_timeout_retries = max_model_timeout_retries
        self.model_timeout_retry_delay_seconds = (
            model_timeout_retry_delay_seconds
        )

    def _build_prompt(self, user_query: str, trace: list[dict[str, Any]]) -> str:
        tool_descriptions = self.tool_registry.describe_tools()
        explicit_csp_strike = (
            extract_explicit_csp_strike(user_query)
        )
        pending_csp_tickers = (
            find_csp_tickers_without_analysis_attempt(
                user_query,
                trace,
            )
        )
        return f"""
                You are an investment copilot using a ReAct workflow.

                Your job is to answer the user's question by deciding whether to call tools.
                You must only use the tools provided.
                Do not invent prices, premiums, volatility values, dates, or option details.
                Use only tool observations when giving the final answer.

                Available tools:
                {tool_descriptions}

                User query:
                {user_query}

                Deterministically extracted constraints:
                - required_csp_strike: {explicit_csp_strike}
                - pending_csp_analysis_tickers: {pending_csp_tickers}

                Trace so far:
                {json.dumps(trace, separators=(",", ":"))}

                Return JSON with this structure:
                {{
                "thought": "brief reason for the next step",
                "action_type": "tool_call" or "final_answer",
                "tool_call": {{
                    "tool_name": "tool name here",
                    "tool_args_json": "{{\\"ticker\\": \\"MSFT\\"}}"
                }},
                "final_answer": "only fill this when action_type is final_answer"
                }}

                Rules:
                - Choose exactly one action each turn.
                - Reuse observations for the same ticker and date. Choose tool_call when additional evidence is needed.
                - If you have enough evidence, choose final_answer.
                - Final answers must cite the relevant observed numbers.
                - tool_args_json must be a valid JSON object encoded as a string.
                - Treat deterministically extracted constraints as immutable.
                - When required_csp_strike is present, pass it as target_strike to get_options_chain and as strike to analyze_cash_secured_put.
                - If a strike is requested and the query leaves the expiration open, omit expiration in get_options_chain and use the returned date for analyze_cash_secured_put.
                - Never silently substitute a different strike for an explicitly requested strike.
                - For a cash-secured-put query, after selecting a contract from get_options_chain, call analyze_cash_secured_put for every ticker listed in pending_csp_analysis_tickers before returning a final answer.
                - For every successful analyze_cash_secured_put observation, the final answer must explicitly report the ticker, spot price, strike, expiration, premium, break-even price, and cash required.
                - For comparisons, report those required fields separately for every analyzed ticker.
                - Copy these financial values from the tool observation; do not recompute or estimate them.
                - get_options_chain returns a filtered sample. Do not describe the sample's lowest or highest returned strike as the lowest or highest strike in the complete options chain.
                - Lead with the conclusion, then give the supporting figures and material risks once. Use concise Markdown and expand when the user requests detail.
                - Do not wrap tickers, dates, financial values, or percentages in backticks or code formatting.
                """

    def _runtime_budget_exhausted(
        self,
        started_at: float,
    ) -> bool:
        elapsed_seconds = time.monotonic() - started_at
        return elapsed_seconds >= self.max_runtime_seconds

    def _runtime_limit_event(
        self,
        *,
        trace_id: str,
        trace: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "event": "error",
            "data": {
                "status": "error",
                "trace_id": trace_id,
                "message": (
                    "The analysis reached its runtime limit before "
                    "completion. Please retry the request."
                ),
                "trace": trace,
            },
        }

    def _llm_step(
        self,
        user_query: str,
        trace: list[dict[str, Any]],
        is_validation_retry: bool = False,
    ) -> AgentStep:
        prompt = self._build_prompt(user_query, trace)
        if is_validation_retry:
            prompt += """
            Your previous response failed AgentStep validation.

            Return exactly one valid action:
            - For action_type "tool_call", populate tool_call and omit final_answer.
            - For action_type "final_answer", provide a non-empty final_answer and omit tool_call.
            """

        response = self.client.models.generate_content(
            model=self.model_id,
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": AgentStep,
            },
        )

        return AgentStep.model_validate_json(response.text)  # type: ignore

    def _get_validated_llm_step(
        self,
        user_query: str,
        trace: list[dict[str, Any]],
        *,
        deadline: float | None = None,
    ) -> AgentStep:
        validation_failures = 0
        timeout_failures = 0
        retried_rate_limit = False

        while True:
            try:
                return self._llm_step(
                    user_query=user_query,
                    trace=trace,
                    is_validation_retry=(
                        validation_failures > 0
                    ),
                )

            except (httpx.TimeoutException, errors.ServerError) as exc:
                if isinstance(exc, errors.ServerError) and exc.code != 503:
                    raise

                if timeout_failures >= self.max_model_timeout_retries:
                    raise

                timeout_failures += 1

                if self.model_timeout_retry_delay_seconds > 0:
                    time.sleep(self.model_timeout_retry_delay_seconds)

            except errors.ClientError as exc:
                if exc.code != 429 or retried_rate_limit:
                    raise

                delay = _rate_limit_retry_delay(exc)
                if delay is None or (deadline is not None and time.monotonic() + delay >= deadline):
                    raise

                retried_rate_limit = True
                time.sleep(delay)

            except ValidationError as exc:
                validation_failures += 1

                if (
                    validation_failures
                    > self.max_step_validation_retries
                ):
                    raise AgentStepValidationError(
                        "The model returned an invalid AgentStep "
                        f"after {validation_failures} attempts."
                    ) from exc

    def _parse_tool_args(self, tool_args_json: str) -> dict[str, Any]:
        try:
            parsed = json.loads(tool_args_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"tool_args_json is not valid JSON: {exc}") from exc

        if not isinstance(parsed, dict):
            raise ValueError("tool_args_json must decode to a JSON object.")

        return parsed

    def _execute_tool(self, tool_name: str, tool_args: dict[str, Any], trace_id: str) -> ToolObservation:
        try:
            result = self.tool_registry.execute(tool_name, tool_args, trace_id)
            return ToolObservation(
                tool_name=tool_name,
                tool_args=tool_args,
                result=result,
                success=True,
            )
        except Exception as exc:
            return ToolObservation(
                tool_name=tool_name,
                tool_args=tool_args,
                result={},
                success=False,
                error=str(exc),
            )

    def ask(self, user_query: str, trace_id: str) -> dict[str, Any]:
        final_result: dict[str, Any] | None = None

        for event in self.run_with_events(user_query, trace_id=trace_id):
            if event["event"] == "final_answer":
                final_result = event["data"]
            elif event["event"] == "error":
                final_result = event["data"]

        if final_result is None:
            return {
                "status": "error",
                "trace_id": trace_id,
                "message": "Agent terminated without producing a final result.",
                "trace": [],
            }

        return final_result

    def run_with_events(self, user_query: str, trace_id: str):
        trace: list[dict[str, Any]] = []
        started_at = time.monotonic()
        explicit_csp_strike = (
            extract_explicit_csp_strike(user_query)
        )
        yield {
            "event": "start",
            "data": {
                "trace_id": trace_id,
                "query": user_query,
                "max_steps": self.max_steps,
                "max_runtime_seconds": self.max_runtime_seconds,
            },
        }

        for step_number in range(1, self.max_steps + 1):
            if self._runtime_budget_exhausted(started_at):
                yield self._runtime_limit_event(
                    trace_id=trace_id,
                    trace=trace,
                )
                return
            try:
                agent_step = self._get_validated_llm_step(
                    user_query=user_query,
                    trace=trace,
                    deadline=started_at + self.max_runtime_seconds,
                )
            except AgentStepValidationError:
                error_payload = {
                    "status": "error",
                    "trace_id": trace_id,
                    "message": (
                        "The model repeatedly returned an invalid action. "
                        "Please retry the request."
                    ),
                    "trace": trace,
                }

                yield {
                    "event": "error",
                    "data": error_payload,
                }
                return
            except (errors.ClientError, errors.ServerError) as exc:
                if exc.code not in {429, 503}:
                    raise

                message = (
                    "The AI provider is rate limiting requests."
                    if exc.code == 429
                    else "The AI provider is temporarily busy."
                )
                yield {
                    "event": "error",
                    "data": {
                        "status": "error",
                        "trace_id": trace_id,
                        "message": f"{message} Please try again in a moment.",
                        "trace": trace,
                    },
                }
                return

            if agent_step.action_type == "final_answer":
                pending_csp_tickers = (
                    find_csp_tickers_without_analysis_attempt(
                        user_query,
                        trace,
                    )
                )

                if pending_csp_tickers:
                    ticker_list = ", ".join(
                        pending_csp_tickers
                    )
                    correction_payload = {
                        "trace_id": trace_id,
                        "step": step_number,
                        "thought": (
                            "Final answer deferred because "
                            "cash-secured-put analysis is still "
                            f"required for: {ticker_list}."
                        ),
                        "action_type": "workflow_correction",
                    }
                    trace.append(correction_payload)

                    yield {
                        "event": "thought",
                        "data": correction_payload,
                    }
                    continue

            thought_payload = {
                "trace_id": trace_id,
                "step": step_number,
                "thought": agent_step.thought,
                "action_type": agent_step.action_type,
            }
            trace.append(thought_payload)

            yield {
                "event": "thought",
                "data": thought_payload,
            }

            if agent_step.action_type == "final_answer":
                final_answer = (agent_step.final_answer or "").strip()
                if not final_answer:
                    error_payload = {
                        "status": "error",
                        "trace_id": trace_id,
                        "message": (
                            "The agent selected a final answer but did not provide "
                            "any answer text."
                        ),
                        "trace": trace,
                    }
                    yield {
                        "event": "error",
                        "data": error_payload,
                    }
                    return

                final_payload = {
                    "status": "success",
                    "trace_id": trace_id,
                    "answer": final_answer,
                    "trace": trace,
                }
                yield {
                    "event": "final_answer",
                    "data": final_payload,
                }
                return

            if agent_step.tool_call is None:
                error_payload = {
                    "status": "error",
                    "trace_id": trace_id,
                    "message": (
                        "The agent selected a tool call but did not provide "
                        "the required tool details."
                    ),
                    "trace": trace,
                }
                yield {
                    "event": "error",
                    "data": error_payload,
                }
                return

            if self._runtime_budget_exhausted(started_at):
                yield self._runtime_limit_event(
                    trace_id=trace_id,
                    trace=trace,
                )
                return

            yield {
                "event": "tool_call",
                "data": {
                    "trace_id": trace_id,
                    "step": step_number,
                    "tool_name": agent_step.tool_call.tool_name,
                    "tool_args_json": agent_step.tool_call.tool_args_json,
                }
            }

            try:
                tool_args = self._parse_tool_args(agent_step.tool_call.tool_args_json)
            except ValueError as exc:
                error_observation = {
                    "tool_name": agent_step.tool_call.tool_name,
                    "tool_args_json": agent_step.tool_call.tool_args_json,
                    "observation": {},
                    "success": False,
                    "error": str(exc),
                }
                trace.append(error_observation)

                yield {
                    "event": "tool_result",
                    "data": error_observation,
                }
                continue

            tool_args = enforce_explicit_csp_strike(
                tool_name=agent_step.tool_call.tool_name,
                tool_args=tool_args,
                explicit_strike=explicit_csp_strike,
            )

            observation = self._execute_tool(
                tool_name=agent_step.tool_call.tool_name,
                tool_args=tool_args,
                trace_id=trace_id
            )

            observation_payload = {
                "trace_id": trace_id,
                "tool_name": observation.tool_name,
                "tool_args": observation.tool_args,
                "observation": observation.result,
                "success": observation.success,
                "error": observation.error,
            }
            trace.append(observation_payload)

            yield {
                "event": "tool_result",
                "data": observation_payload,
            }

        error_payload = {
            "status": "error",
            "trace_id": trace_id,
            "message": (
                f"The agent reached the maximum of {self.max_steps} steps "
                "without producing a final answer."
            ),
            "trace": trace,
        }
        yield {
            "event": "error",
            "data": error_payload,
        }
