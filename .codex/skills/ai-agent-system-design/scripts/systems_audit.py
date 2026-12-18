#!/usr/bin/env python3
"""Deterministic validator for Thinking in Systems models, audits, and tri-model preflight."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any


LEAKED_TOOL_XML_RE = re.compile(r"<\s*(?:invoke\b|function_calls\b)", re.IGNORECASE)


CANONICAL_SYSTEM_TRAPS: tuple[str, ...] = (
    "seeking_the_wrong_goal",
    "rule_beating",
    "drift_to_low_performance",
    "success_to_the_successful",
    "shifting_the_burden",
    "escalation",
)

LEVERAGE_POINT_RANKS: dict[str, int] = {
    "parameter": 1,
    "buffer_and_stock": 2,
    "feedback_and_delays": 2,
    "information_flow": 2,
    "structure_and_rule": 2,
    "self_organization": 3,
    "goal": 4,
    "paradigm": 5,
}

FRONTIER_FAMILIES: dict[str, str] = {
    "codex": "openai",
    "claude": "anthropic",
    "agy": "google",
}

GOAL_MISALIGNMENT_CODES: frozenset[str] = frozenset(
    {
        "sub_optimization_zero_yield",
        "local_global_objective_conflict",
        "missing_goal_alignment",
        "missing_local_objective",
        "conflated_goal_and_paradigm",
    }
)

STRUCTURAL_TRAP_CODES: frozenset[str] = frozenset(
    {
        "active_system_trap",
        "unmitigated_at_risk_trap",
        "dead_end_rejection",
        "low_leverage_parameter_only_for_trap",
        "linear_only_interconnections",
        "disconnected_element",
        "unknown_interconnection_endpoint",
        "over_control_rigidity",
    }
)

LOOP_OR_DELAY_CODES: frozenset[str] = frozenset(
    {
        "uncompensated_delay_risk",
        "unbounded_reinforcing_loop",
        "missing_balancing_loop",
        "stock_conservation_violation",
        "stock_missing_inflow",
        "stock_missing_outflow",
    }
)


def _issue(severity: str, code: str, message: str, *, element: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"severity": severity, "code": code, "message": message}
    if element is not None:
        payload["element"] = element
    return payload


def _try_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def audit_system_model(model: dict[str, Any]) -> dict[str, Any]:
    """Audit a structured Thinking in Systems design or review payload."""
    if not isinstance(model, dict):
        raise ValueError("system model must be a JSON object / dict")

    issues: list[dict[str, Any]] = []

    # 1. Paradigm vs. Goal & Global Objective
    paradigm = str(model.get("paradigm") or "").strip()
    global_objective = str(model.get("global_objective") or model.get("goal") or "").strip()
    if not paradigm:
        issues.append(_issue("MAJOR", "missing_paradigm", "Paradigm (foundational premise / why the goal matters) must be explicitly defined."))
    if not global_objective:
        issues.append(_issue("CRITICAL", "missing_global_objective", "Global Objective (system-wide goal) must be explicitly defined."))
    elif paradigm and paradigm.casefold() == global_objective.casefold():
        issues.append(_issue("MAJOR", "conflated_goal_and_paradigm", "Goal (optimization target) and Paradigm (foundational premise/mindset) must be distinguished, not identical."))

    # 2. Elements, Local Objectives, and Interconnections
    elements = model.get("elements")
    if not isinstance(elements, list) or not elements:
        issues.append(_issue("CRITICAL", "missing_elements", "At least one system element/module must be defined."))
        elements = []

    element_ids: set[str] = set()
    all_local_healthy = True
    for raw_el in elements:
        if not isinstance(raw_el, dict):
            all_local_healthy = False
            continue
        el_id = str(raw_el.get("id") or raw_el.get("name") or "").strip()
        if not el_id:
            issues.append(_issue("MAJOR", "unnamed_element", "Every element must have an id or name."))
            all_local_healthy = False
            continue
        element_ids.add(el_id)
        local_obj = str(raw_el.get("local_objective") or "").strip()
        alignment = str(raw_el.get("alignment_mechanism") or "").strip()
        if not local_obj:
            issues.append(_issue("MAJOR", "missing_local_objective", f"Element '{el_id}' is missing its Local Objective.", element=el_id))
        if not alignment:
            issues.append(
                _issue(
                    "MAJOR",
                    "missing_goal_alignment",
                    f"Element '{el_id}' defines a Local Objective without an alignment_mechanism linking it to the Global Objective.",
                    element=el_id,
                )
            )
        if raw_el.get("conflicts_with_global") is True:
            issues.append(
                _issue(
                    "CRITICAL",
                    "local_global_objective_conflict",
                    f"Element '{el_id}' has a Local Objective that conflicts with the Global Objective.",
                    element=el_id,
                )
            )
        local_health = _try_float(raw_el.get("local_health"))
        if local_health is None or local_health < 0.7:
            all_local_healthy = False

    if elements and not element_ids:
        issues.append(_issue("CRITICAL", "missing_elements", "No valid named element objects were found in elements."))
        all_local_healthy = False
    elif not elements:
        all_local_healthy = False

    interconnections = model.get("interconnections")
    if not isinstance(interconnections, list) or not interconnections:
        if len(element_ids) > 1:
            issues.append(_issue("CRITICAL", "missing_interconnections", "Multi-element systems must define interconnections between elements."))
        interconnections = []
    else:
        connected_ids: set[str] = set()
        for edge in interconnections:
            if not isinstance(edge, dict):
                continue
            src = str(edge.get("from") or "").strip()
            dst = str(edge.get("to") or "").strip()
            for endpoint in (src, dst):
                if endpoint:
                    connected_ids.add(endpoint)
                    if element_ids and endpoint not in element_ids:
                        issues.append(
                            _issue(
                                "MAJOR",
                                "unknown_interconnection_endpoint",
                                f"Interconnection references unknown element '{endpoint}'.",
                                element=endpoint,
                            )
                        )
        if len(element_ids) >= 2:
            for isolated in sorted(element_ids - connected_ids):
                issues.append(
                    _issue(
                        "MAJOR",
                        "disconnected_element",
                        f"Element '{isolated}' has no interconnections to or from any other element.",
                        element=isolated,
                    )
                )
        has_feedback_edge = any(
            isinstance(edge, dict) and edge.get("kind") in {"feedback", "information_flow", "control"}
            for edge in interconnections
        )
        if len(element_ids) >= 2 and not has_feedback_edge:
            issues.append(
                _issue(
                    "MAJOR",
                    "linear_only_interconnections",
                    "Elements are connected only via feed-forward edges with no feedback/information/control loop; sophisticated modules with naive linear interconnections yield low system value.",
                )
            )

    # 3. Stocks, Inflows, Outflows, Conservation & Dead-End Rejections
    stocks = model.get("stocks")
    if not isinstance(stocks, list) or not stocks:
        issues.append(_issue("MAJOR", "missing_stocks", "System must define at least one Stock with inflows and outflows."))
        stocks = []

    zero_yield_stocks: list[str] = []
    valid_stock_count = 0

    for raw_stock in stocks:
        if not isinstance(raw_stock, dict):
            continue
        valid_stock_count += 1
        stock_name = str(raw_stock.get("name") or raw_stock.get("id") or "unnamed_stock").strip()
        inflows = raw_stock.get("inflows") or []
        outflows = raw_stock.get("outflows") or []
        if not isinstance(inflows, list) or not inflows:
            issues.append(_issue("MAJOR", "stock_missing_inflow", f"Stock '{stock_name}' has no inflows.", element=stock_name))
        if not isinstance(outflows, list) or not outflows:
            issues.append(_issue("MAJOR", "stock_missing_outflow", f"Stock '{stock_name}' has no outflows.", element=stock_name))
            outflows = []
        if raw_stock.get("buffer_capacity") is None:
            issues.append(_issue("MINOR", "stock_missing_buffer_capacity", f"Stock '{stock_name}' does not specify buffer_capacity / bounds.", element=stock_name))

        for outflow in outflows:
            if not isinstance(outflow, dict):
                continue
            out_kind = str(outflow.get("kind") or "").strip().lower()
            is_rejection = out_kind in {"rejection", "drop", "drop_off", "discard", "filter_reject"} or bool(outflow.get("is_rejection"))
            feedback_target = str(outflow.get("feedback_target") or outflow.get("information_flow") or "").strip()
            if is_rejection and not feedback_target:
                out_name = str(outflow.get("name") or out_kind or "rejection").strip()
                issues.append(
                    _issue(
                        "CRITICAL",
                        "dead_end_rejection",
                        f"Rejection outflow '{out_name}' on stock '{stock_name}' terminates as a dead end without an information_flow / feedback_target to upstream decision-making.",
                        element=stock_name,
                    )
                )

        # Optional numerical conservation check
        if all(key in raw_stock for key in ("inflow_count", "accepted_outflow_count", "rejected_outflow_count", "stock_delta")):
            inflow_c = _try_float(raw_stock["inflow_count"])
            acc_c = _try_float(raw_stock["accepted_outflow_count"])
            rej_c = _try_float(raw_stock["rejected_outflow_count"])
            delta_c = _try_float(raw_stock["stock_delta"])
            if None in (inflow_c, acc_c, rej_c, delta_c):
                issues.append(
                    _issue(
                        "MAJOR",
                        "invalid_stock_flow_numbers",
                        f"Stock '{stock_name}' has non-numeric flow counts.",
                        element=stock_name,
                    )
                )
            else:
                assert inflow_c is not None and acc_c is not None and rej_c is not None and delta_c is not None
                if inflow_c > 0 and acc_c == 0 and rej_c > 0:
                    zero_yield_stocks.append(stock_name)
                if abs(inflow_c - (acc_c + rej_c + delta_c)) > 1e-6:
                    issues.append(
                        _issue(
                            "CRITICAL",
                            "stock_conservation_violation",
                            f"Stock '{stock_name}' violates conservation: inflow ({inflow_c}) != accepted ({acc_c}) + rejected ({rej_c}) + stock_delta ({delta_c}).",
                            element=stock_name,
                        )
                    )

    if stocks and valid_stock_count == 0:
        issues.append(_issue("MAJOR", "missing_stocks", "No valid stock objects were found in stocks."))

    if zero_yield_stocks and all_local_healthy:
        issues.append(
            _issue(
                "CRITICAL",
                "sub_optimization_zero_yield",
                f"Sub-optimization / zero-yield paradox detected on stock(s) {', '.join(zero_yield_stocks)}: individual elements report high local health, but accepted outflow is 0.",
            )
        )

    # 4. Feedback Loops & Delays
    loops = model.get("feedback_loops")
    if not isinstance(loops, list) or not loops:
        issues.append(_issue("CRITICAL", "missing_feedback_loops", "System must identify its Reinforcing (R) and Balancing (B) feedback loops."))
        loops = []
    else:
        loop_types = {str(loop.get("type") or "").strip().upper() for loop in loops if isinstance(loop, dict)}
        if not (loop_types & {"B", "BALANCING"}):
            issues.append(_issue("CRITICAL", "missing_balancing_loop", "No Balancing Loop (B) defined; system lacks error-correction or stability control."))
        for loop in loops:
            if not isinstance(loop, dict):
                continue
            loop_name = str(loop.get("name") or loop.get("id") or "unnamed_loop").strip()
            ltype = str(loop.get("type") or "").strip().upper()
            if ltype in {"R", "REINFORCING"} and not loop.get("bounded_by"):
                issues.append(
                    _issue(
                        "MAJOR",
                        "unbounded_reinforcing_loop",
                        f"Reinforcing loop '{loop_name}' has no governing balancing loop or cap (`bounded_by`).",
                        element=loop_name,
                    )
                )
            total_delay = 0.0
            for delay_field in ("observation_delay", "decision_delay", "actuation_delay", "control_delay", "delay"):
                val = _try_float(loop.get(delay_field))
                if val is not None:
                    total_delay += val
            window = _try_float(loop.get("state_change_window"))
            if window is not None and window > 0 and total_delay >= window:
                if not loop.get("delay_mitigation"):
                    issues.append(
                        _issue(
                            "CRITICAL",
                            "uncompensated_delay_risk",
                            f"Loop '{loop_name}' has total delay ({total_delay}) >= state_change_window ({window}) without delay_mitigation, risking oscillation or blind control.",
                            element=loop_name,
                        )
                    )

    # 5. Observability, Control, Resilience & Self-Organization
    observability = model.get("observability") or {}
    if not isinstance(observability, dict) or not observability.get("measures_whole_system"):
        issues.append(
            _issue(
                "MAJOR",
                "missing_whole_system_observability",
                "Observability must explicitly measure whole-system behavior (measures_whole_system=true), not only local module metrics.",
            )
        )
    control = model.get("control") or {}
    if isinstance(control, dict) and control.get("mode") == "rigid_total_control":
        issues.append(
            _issue(
                "MAJOR",
                "over_control_rigidity",
                "Control mode is set to 'rigid_total_control'; design should observe, learn, and adapt rather than attempting rigid total control.",
            )
        )
    if not model.get("resilience"):
        issues.append(_issue("MAJOR", "missing_resilience", "Resilience mechanisms (absorbing variance/shocks) must be specified."))
    if not model.get("self_organization"):
        issues.append(_issue("MAJOR", "missing_self_organization", "Self-organization / meta-optimization capability must be specified."))

    # 6. System Traps & Leverage Points
    interventions = model.get("leverage_points") or []
    highest_rank = 0
    if not isinstance(interventions, list) or not interventions:
        issues.append(_issue("MAJOR", "missing_leverage_points", "At least one Leverage Point intervention must be specified."))
    else:
        for item in interventions:
            if not isinstance(item, dict):
                continue
            level = str(item.get("level") or "").strip().lower()
            if level not in LEVERAGE_POINT_RANKS:
                issues.append(
                    _issue(
                        "MAJOR",
                        "invalid_leverage_point_level",
                        f"Unknown leverage point level '{level}'. Valid levels: {', '.join(LEVERAGE_POINT_RANKS)}.",
                    )
                )
            else:
                highest_rank = max(highest_rank, LEVERAGE_POINT_RANKS[level])

    traps = model.get("system_traps")
    active_or_risk_traps: list[str] = []
    if not isinstance(traps, dict):
        issues.append(_issue("MAJOR", "missing_system_traps", "All 6 canonical System Traps must be evaluated."))
    else:
        missing_traps = [trap for trap in CANONICAL_SYSTEM_TRAPS if trap not in traps]
        if missing_traps:
            issues.append(
                _issue(
                    "MAJOR",
                    "incomplete_system_traps",
                    f"Missing evaluation for System Traps: {', '.join(missing_traps)}.",
                )
            )
        for trap, status in traps.items():
            state = str(status.get("status") if isinstance(status, dict) else status).strip().upper()
            mitigated = isinstance(status, dict) and bool(status.get("mitigation") or status.get("antidote"))
            if state == "ACTIVE_TRAP":
                active_or_risk_traps.append(trap)
                issues.append(
                    _issue(
                        "CRITICAL",
                        "active_system_trap",
                        f"System Trap '{trap}' is active (ACTIVE_TRAP) and requires structural remediation.",
                        element=trap,
                    )
                )
            elif state == "AT_RISK":
                active_or_risk_traps.append(trap)
                if not mitigated and highest_rank <= LEVERAGE_POINT_RANKS["parameter"]:
                    issues.append(
                        _issue(
                            "MAJOR",
                            "unmitigated_at_risk_trap",
                            f"System Trap '{trap}' is AT_RISK without a structural mitigation or high-leverage intervention.",
                            element=trap,
                        )
                    )

    if active_or_risk_traps and 0 < highest_rank <= LEVERAGE_POINT_RANKS["parameter"]:
        issues.append(
            _issue(
                "CRITICAL",
                "low_leverage_parameter_only_for_trap",
                f"System traps ({', '.join(active_or_risk_traps)}) are present, but interventions only use low-leverage 'parameter' tweaks instead of structural, information-flow, self-organization, goal, or paradigm changes.",
            )
        )

    critical_count = sum(1 for row in issues if row["severity"] == "CRITICAL")
    major_count = sum(1 for row in issues if row["severity"] == "MAJOR")
    healthy = critical_count == 0 and major_count == 0
    issue_codes = {row["code"] for row in issues}

    if healthy:
        verdict = "SYSTEM_SOUND"
    elif issue_codes & GOAL_MISALIGNMENT_CODES:
        verdict = "GOAL_MISALIGNMENT_BLOCKS_YIELD"
    elif issue_codes & STRUCTURAL_TRAP_CODES:
        verdict = "STRUCTURAL_TRAP_DETECTED"
    elif issue_codes & LOOP_OR_DELAY_CODES:
        verdict = "LOOP_OR_DELAY_RISK"
    else:
        verdict = "NEEDS_EVIDENCE"

    return {
        "healthy": healthy,
        "verdict": verdict,
        "critical_count": critical_count,
        "major_count": major_count,
        "highest_leverage_rank": highest_rank,
        "issues": issues,
    }


def validate_tri_model_preflight(participants: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate that Advanced Thinking Mode engages all 3 distinct frontier families (Codex, Claude, Gemini)."""
    if not isinstance(participants, list) or len(participants) != 3:
        return {
            "valid": False,
            "error": "Advanced Thinking Mode requires exactly 3 frontier model participants (Codex, Claude, Gemini).",
            "families": [],
        }

    observed_slots: set[str] = set()
    observed_families: set[str] = set()
    errors: list[str] = []

    for entry in participants:
        if not isinstance(entry, dict):
            errors.append("Participant entry must be an object.")
            continue
        slot = str(entry.get("slot") or entry.get("cli") or "").strip().lower()
        model = str(entry.get("model") or "").strip().lower()
        family = str(entry.get("provider_family") or FRONTIER_FAMILIES.get(slot, "")).strip().lower()
        identity = str(entry.get("identity_evidence") or entry.get("identity") or "configured").strip().lower()

        if slot not in FRONTIER_FAMILIES:
            errors.append(f"Unsupported participant slot '{slot}'; expected codex, claude, or agy.")
            continue
        if slot in observed_slots:
            errors.append(f"Duplicate participant slot '{slot}'.")
            continue
        if not model:
            errors.append(f"Participant '{slot}' must specify a non-empty model identifier.")
            continue
        if identity == "unresolved":
            errors.append(f"Unresolved identity on '{slot}' cannot count toward verified 3-frontier-model diversity.")
            continue
        # Detect identity traps across slots
        if slot == "agy" and (
            any(tok in model for tok in ("claude", "sonnet", "opus", "haiku", "gpt-", "o1", "o3", "o4", "codex"))
            or "gemini" not in model
        ):
            errors.append(f"Identity trap on 'agy': model '{model}' is not a Google Gemini family model.")
            continue
        if slot == "codex" and any(tok in model for tok in ("claude", "sonnet", "opus", "haiku", "gemini")):
            errors.append(f"Identity trap on 'codex': model '{model}' is not an OpenAI Codex/GPT family model.")
            continue
        if slot == "claude" and any(tok in model for tok in ("gpt-", "o1", "o3", "o4", "codex", "gemini")):
            errors.append(f"Identity trap on 'claude': model '{model}' is not an Anthropic Claude family model.")
            continue
        expected_family = FRONTIER_FAMILIES[slot]
        if family != expected_family:
            errors.append(f"Participant '{slot}' family '{family}' does not match expected '{expected_family}'.")
            continue

        observed_slots.add(slot)
        observed_families.add(family)

    missing_families = {"openai", "anthropic", "google"} - observed_families
    if missing_families:
        errors.append(f"Missing required frontier provider families: {', '.join(sorted(missing_families))}.")

    return {
        "valid": not errors and len(observed_slots) == 3 and len(observed_families) == 3,
        "slots": sorted(observed_slots),
        "families": sorted(observed_families),
        "errors": errors,
    }


def parse_cli_output(slot: str, raw_text: str, *, fallback_model: str = "") -> dict[str, Any]:
    """Parse and validate native CLI stdout for codex (JSONL), claude (JSON), or agy (stream-json)."""
    slot_norm = str(slot or "").strip().lower()
    errors: list[str] = []
    if slot_norm not in FRONTIER_FAMILIES:
        return {
            "valid": False,
            "slot": slot_norm,
            "model": fallback_model,
            "identity_evidence": "unresolved",
            "response_text": "",
            "errors": [f"Unsupported CLI slot '{slot_norm}'."],
        }
    if not isinstance(raw_text, str) or not raw_text.strip():
        return {
            "valid": False,
            "slot": slot_norm,
            "model": fallback_model,
            "identity_evidence": "unresolved",
            "response_text": "",
            "errors": [f"Empty stdout for '{slot_norm}'."],
        }

    if slot_norm == "claude":
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return {
                "valid": False,
                "slot": "claude",
                "model": fallback_model,
                "identity_evidence": "unresolved",
                "response_text": "",
                "errors": [f"Invalid Claude JSON output: {exc}"],
            }
        if not isinstance(payload, dict):
            return {
                "valid": False,
                "slot": "claude",
                "model": fallback_model,
                "identity_evidence": "unresolved",
                "response_text": "",
                "errors": ["Claude JSON root must be an object."],
            }
        if payload.get("is_error") is True or payload.get("subtype") != "success":
            errors.append(
                f"Claude run did not succeed (subtype={payload.get('subtype')!r}, is_error={payload.get('is_error')!r})."
            )
        if payload.get("stop_reason") == "max_tokens":
            errors.append("Claude response was truncated (stop_reason='max_tokens').")
        permission_denials = payload.get("permission_denials")
        if isinstance(permission_denials, list) and permission_denials:
            errors.append("Claude run recorded permission_denials during analysis-only consultation.")
        response_text = str(payload.get("result") or "").strip()
        if not response_text:
            errors.append("Claude result text is empty.")
        if LEAKED_TOOL_XML_RE.search(response_text):
            errors.append(
                "Claude result contains leaked plan-mode or tool XML invocation tags (<invoke ...> / <function_calls>)."
            )
        model_usage = payload.get("modelUsage")
        observed_models = list(model_usage.keys()) if isinstance(model_usage, dict) and model_usage else []
        resolved_model = str(observed_models[0] if observed_models else fallback_model).strip()
        identity_evidence = "observed" if observed_models else ("configured" if resolved_model else "unresolved")
        return {
            "valid": not errors and bool(resolved_model),
            "slot": "claude",
            "model": resolved_model,
            "identity_evidence": identity_evidence,
            "response_text": response_text,
            "total_cost_usd": payload.get("total_cost_usd"),
            "usage": payload.get("usage"),
            "errors": errors,
        }

    if slot_norm == "codex":
        agent_messages: list[str] = []
        turn_completed = False
        command_executions = 0
        has_post_command_message = True
        pending_items: set[str] = set()
        usage: dict[str, Any] | None = None
        for idx, line in enumerate(raw_text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                evt = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"Invalid Codex JSONL at line {idx}: {exc}")
                continue
            if not isinstance(evt, dict):
                errors.append(f"Codex JSONL line {idx} is not an object.")
                continue
            etype = evt.get("type")
            if etype == "turn.started":
                turn_completed = False
            elif etype == "turn.completed":
                turn_completed = True
                if isinstance(evt.get("usage"), dict):
                    usage = evt["usage"]
            elif etype in {"turn.failed", "error"}:
                errors.append(f"Codex emitted error event at line {idx}: {evt.get('message') or evt}")
            elif etype == "item.started":
                item = evt.get("item")
                if isinstance(item, dict):
                    item_id = str(item.get("id") or "").strip()
                    if item_id:
                        pending_items.add(item_id)
                    if item.get("type") == "command_execution":
                        has_post_command_message = False
            elif etype == "item.completed":
                item = evt.get("item")
                if isinstance(item, dict):
                    item_id = str(item.get("id") or "").strip()
                    pending_items.discard(item_id)
                    if item.get("type") == "agent_message" and str(item.get("text") or "").strip():
                        agent_messages.append(str(item["text"]).strip())
                        has_post_command_message = True
                    elif item.get("type") == "command_execution":
                        command_executions += 1
                        has_post_command_message = False
        if not turn_completed:
            errors.append("Codex JSONL stream is missing 'turn.completed' event (incomplete or timed-out run).")
        if pending_items:
            errors.append(f"Codex JSONL stream has uncompleted item(s): {', '.join(sorted(pending_items))}.")
        if not agent_messages:
            errors.append("Codex JSONL stream has no completed 'agent_message'.")
        elif not has_post_command_message:
            errors.append(
                "Codex JSONL stream executed a command after its last 'agent_message' without producing a final post-command response."
            )
        elif LEAKED_TOOL_XML_RE.search(agent_messages[-1]):
            errors.append("Codex agent_message contains leaked XML tool invocation tags.")
        resolved_model = str(fallback_model).strip()
        identity_evidence = "configured" if resolved_model else "unresolved"
        return {
            "valid": not errors and bool(resolved_model),
            "slot": "codex",
            "model": resolved_model,
            "identity_evidence": identity_evidence,
            "response_text": agent_messages[-1] if agent_messages else "",
            "command_executions": command_executions,
            "usage": usage,
            "errors": errors,
        }

    # slot_norm == "agy"
    init_model = ""
    result_status = ""
    response_text = ""
    usage = None
    for idx, line in enumerate(raw_text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid AGY stream-json line {idx}: {exc}")
            continue
        if not isinstance(evt, dict):
            errors.append(f"AGY stream-json line {idx} is not an object.")
            continue
        event_name = evt.get("event")
        if event_name == "init" and isinstance(evt.get("init"), dict):
            init_model = str(evt["init"].get("model") or "").strip()
        elif event_name == "error":
            err_detail = evt.get("error") or evt.get("message") or evt
            errors.append(f"AGY stream-json emitted error event at line {idx}: {err_detail}")
        elif event_name == "step_update" and isinstance(evt.get("step_update"), dict):
            step = evt["step_update"]
            if step.get("step_type") == "user_input":
                result_status = ""
                response_text = ""
            if str(step.get("state") or "").strip().upper() in {"FAILED", "ERROR", "CANCELLED"}:
                errors.append(f"AGY step_update failed at line {idx} (state={step.get('state')!r}).")
        elif event_name == "result" and isinstance(evt.get("result"), dict):
            res_obj = evt["result"]
            result_status = str(res_obj.get("status") or "").strip()
            response_text = str(res_obj.get("response") or "").strip()
            if isinstance(res_obj.get("usage"), dict):
                usage = res_obj["usage"]
    if result_status != "SUCCESS":
        errors.append(f"AGY stream-json did not finish with status='SUCCESS' (got {result_status!r}).")
    if not response_text:
        errors.append("AGY stream-json result response is empty.")
    elif LEAKED_TOOL_XML_RE.search(response_text):
        errors.append("AGY result contains leaked XML tool invocation tags.")
    resolved_model = init_model or str(fallback_model).strip()
    identity_evidence = "observed" if init_model else ("configured" if resolved_model else "unresolved")
    return {
        "valid": not errors and bool(resolved_model),
        "slot": "agy",
        "model": resolved_model,
        "identity_evidence": identity_evidence,
        "response_text": response_text,
        "usage": usage,
        "errors": errors,
    }


def verify_tri_model_run(entries: list[dict[str, Any]], *, base_dir: Path | None = None) -> dict[str, Any]:
    """Verify captured live outputs from all 3 frontier models and validate 3-family diversity."""
    if not isinstance(entries, list) or len(entries) != 3:
        return {
            "valid": False,
            "errors": ["verify_tri_model_run requires exactly 3 participant run entries (codex, claude, agy)."],
            "participants": [],
        }

    parsed_participants: list[dict[str, Any]] = []
    preflight_inputs: list[dict[str, Any]] = []
    errors: list[str] = []

    for item in entries:
        if not isinstance(item, dict):
            errors.append("Each run entry must be an object.")
            continue
        slot = str(item.get("slot") or item.get("cli") or "").strip().lower()
        requested_model = str(item.get("model") or "").strip()
        returncode = item.get("returncode") if "returncode" in item else item.get("exit_code")
        raw_stdout = item.get("stdout")
        if raw_stdout is None and item.get("stdout_path"):
            p = Path(str(item["stdout_path"]))
            if not p.is_absolute() and base_dir is not None:
                p = base_dir / p
            try:
                raw_stdout = p.read_text(encoding="utf-8")
            except OSError as exc:
                errors.append(f"Failed to read stdout_path for '{slot}': {exc}")
                raw_stdout = ""
        parsed = parse_cli_output(slot, str(raw_stdout or ""), fallback_model=requested_model)
        if returncode is not None and (isinstance(returncode, bool) or not isinstance(returncode, int) or returncode != 0):
            rc_err = f"Process exited with non-zero returncode={returncode!r}."
            parsed["errors"].append(rc_err)
            parsed["valid"] = False
        parsed_participants.append(parsed)
        if not parsed["valid"]:
            for err in parsed["errors"]:
                errors.append(f"[{slot}] {err}")
        preflight_inputs.append(
            {
                "slot": slot,
                "model": parsed["model"],
                "provider_family": item.get("provider_family") or FRONTIER_FAMILIES.get(slot, ""),
                "identity_evidence": parsed["identity_evidence"],
            }
        )

    preflight = validate_tri_model_preflight(preflight_inputs)
    if not preflight["valid"]:
        errors.extend(preflight.get("errors", []))
        if preflight.get("error"):
            errors.append(str(preflight["error"]))

    return {
        "valid": not errors and preflight["valid"],
        "families": preflight.get("families", []),
        "slots": preflight.get("slots", []),
        "participants": parsed_participants,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit a Thinking in Systems JSON specification or tri-model preflight/run.")
    sub = parser.add_subparsers(dest="command", required=True)

    audit_p = sub.add_parser("audit", help="Audit a system dynamics JSON file")
    audit_p.add_argument("path", type=Path, help="Path to system model JSON")

    tri_p = sub.add_parser("tri-preflight", help="Validate 3-frontier-model preflight JSON")
    tri_p.add_argument("path", type=Path, help="Path to participants JSON")

    run_p = sub.add_parser("verify-tri-run", help="Verify captured stdout from a 3-frontier-model live consultation")
    run_p.add_argument("path", type=Path, help="Path to run manifest JSON")

    args = parser.parse_args(argv)
    try:
        data = json.loads(args.path.read_text(encoding="utf-8"))
        if args.command == "audit":
            result = audit_system_model(data)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result["healthy"] else 1
        if args.command == "tri-preflight":
            result = validate_tri_model_preflight(data)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0 if result["valid"] else 1
        result = verify_tri_model_run(data, base_dir=args.path.parent)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["valid"] else 1
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        error_payload = {
            "healthy": False,
            "valid": False,
            "verdict": "NEEDS_EVIDENCE",
            "error": str(exc),
        }
        print(json.dumps(error_payload, indent=2, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
