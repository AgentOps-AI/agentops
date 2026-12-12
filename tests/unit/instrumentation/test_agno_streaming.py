from types import SimpleNamespace

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

from agentops.instrumentation.agentic.agno.instrumentor import (
    StreamingContextManager,
    create_streaming_agent_wrapper,
)


def test_sync_agent_stream_is_a_lazy_iterator_without_leaking_the_active_span():
    provider = TracerProvider(sampler=ALWAYS_ON)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test-agno")
    context_manager = StreamingContextManager()
    wrapper = create_streaming_agent_wrapper(tracer, context_manager)
    agent = SimpleNamespace(agent_id="test-agent", name="test")

    def run(*args, **kwargs):
        with tracer.start_as_current_span("model-step"):
            pass
        yield "first"
        yield "second"

    with tracer.start_as_current_span("caller") as caller:
        result = wrapper(run, agent, (), {"stream": True})
        assert exporter.get_finished_spans() == ()
        assert iter(result) is result
        assert next(result) == "first"
        assert trace.get_current_span() is caller
        assert list(result) == ["second"]
        assert trace.get_current_span() is caller

    model, agent_span, caller_span = exporter.get_finished_spans()
    assert model.parent == agent_span.context
    assert agent_span.parent == caller_span.context
    assert context_manager.get_context("test-agent") is None


def test_closing_a_partly_consumed_stream_finalizes_its_span_once():
    provider = TracerProvider(sampler=ALWAYS_ON)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test-agno")
    context_manager = StreamingContextManager()
    wrapper = create_streaming_agent_wrapper(tracer, context_manager)
    agent = SimpleNamespace(agent_id="test-agent")
    closed = []

    def run(*args, **kwargs):
        try:
            yield "first"
        finally:
            closed.append(trace.get_current_span().get_span_context())

    result = wrapper(run, agent, (), {"stream": True})
    assert next(result) == "first"
    result.close()
    result.close()

    (agent_span,) = exporter.get_finished_spans()
    assert closed == [agent_span.context]
    assert context_manager.get_context("test-agent") is None
