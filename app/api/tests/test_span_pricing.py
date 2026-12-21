"""Exercise the ClickHouse span and trace response path without a database."""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

import pytest
from agentops.api.models.traces import SpanModel, TraceModel


def _span(host="openai", model="gpt-4o-mini", **changes):
    fields = {
        "project_id": "p",
        "trace_id": "t",
        "span_id": "s",
        "status_code": "OK",
        "duration": 1,
        "timestamp": datetime(2026, 12, 21, tzinfo=UTC),
        "request_model": model,
        "response_model": model,
        "prompt_tokens": 100_000,
        "completion_tokens": 2_000,
        "cache_read_input_tokens": 10_000,
        "reasoning_tokens": 0,
        "cached_total_tokens": 102_000,
        "resource_attributes": {},
        "span_attributes": {"gen_ai.system": host},
    }
    return SpanModel(**{**fields, **changes})


def test_price_cached_reads_once_and_aggregate():
    # 90k ordinary input at $0.15/M, 10k reads at $0.075/M, 2k output at $0.60/M.
    inclusive = _span()
    separate = _span(prompt_tokens=90_000)
    for span in (inclusive, separate):
        assert span.prompt_cost == Decimal("0.01425")
        assert span.completion_cost == Decimal("0.0012")
        assert span.total_cost == Decimal("0.01545")
    assert TraceModel([inclusive, separate]).total_cost == Decimal("0.0309")


@pytest.mark.parametrize(
    "host,model,total",
    [
        ("openai", "gpt-4o-mini-2024-07-18", "0.01545"),
        ("groq", "openai/gpt-oss-120b", "0.01545"),
        ("together", "openai/gpt-oss-120b", "0.0162"),
        ("aws.bedrock", "amazon.nova-2-lite-v1:0", "0.036025"),
        ("anthropic", "claude-sonnet-4-6", "0.303"),
    ],
)
def test_use_served_model_and_actual_seller(host, model, total):
    with patch("agentops.api.models.span_metrics.costs.calculate_cost_by_tokens") as fallback:
        span = _span(host, model, request_model="requested-alias")
        assert span.total_cost == Decimal(total)
        fallback.assert_not_called()


def test_use_reported_tier_and_include_cached_tokens_in_context_threshold():
    span = _span(
        model="gemini-3.1-pro-preview",
        span_attributes={"gen_ai.provider.name": "gcp.gemini", "gen_ai.response.service_tier": "priority"},
        prompt_tokens=250_000,
        cache_read_input_tokens=150_000,
        cached_total_tokens=252_000,
    )
    assert span.total_cost == Decimal("0.8928")


def test_preserve_collector_amounts_including_zero():
    exact = _span(cached_prompt_cost="0", cached_completion_cost="0.3", cached_total_cost="0")
    assert (exact.prompt_cost, exact.completion_cost, exact.total_cost) == (0, Decimal("0.3"), 0)
    assert _span(cached_prompt_cost="0.2").total_cost == Decimal("0.2012")


@pytest.mark.parametrize(
    "changes",
    [
        {"span_attributes": {}},
        {"span_attributes": {"gen_ai.system": "unrecognized"}},
        {"span_attributes": {"gen_ai.system": "azure"}},
        {"span_attributes": {"gen_ai.system": "openai", "gen_ai.response.service_tier": "unknown"}},
        {"span_attributes": {"gen_ai.system": "openai", "gen_ai.usage.cache_creation_input_tokens": "12"}},
        {"span_attributes": {"gen_ai.system": "openai", "gen_ai.usage.input_audio_tokens": "15"}},
        {"cached_total_tokens": None},
        {"cache_read_input_tokens": 100_001},
        {"response_model": "custom-model"},
    ],
)
def test_keep_tokencost_for_ambiguous_or_unsupported_spans(changes):
    with patch(
        "agentops.api.models.span_metrics.costs.calculate_cost_by_tokens", return_value=Decimal("0.3")
    ) as fallback:
        assert _span(**changes).total_cost == Decimal("0.6")
        assert fallback.call_count == 2


def test_unknown_host_does_not_get_a_maker_rate_when_tokencost_misses():
    with patch("agentops.api.models.span_metrics.costs.calculate_cost_by_tokens", side_effect=KeyError):
        assert _span("private-endpoint", "gpt-5.5").total_cost == 0


def test_missing_provider_keeps_model_only_fallback():
    with patch("agentops.api.models.span_metrics.costs.calculate_cost_by_tokens", side_effect=KeyError):
        span = _span(model="gpt-5.5", span_attributes={}, cache_read_input_tokens=0)
        assert span.total_cost == Decimal("0.56")
