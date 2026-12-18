import asyncio

import pytest
from opentelemetry import context, trace
from opentelemetry.sdk.trace import TracerProvider

from agentops.sdk.decorators.utility import _process_async_generator


@pytest.mark.asyncio
async def test_async_stream_restores_consumer_context_between_yields():
    tracer = TracerProvider().get_tracer(__name__)
    with tracer.start_as_current_span("workflow") as parent:
        span = tracer.start_span("stream.tool")

        async def stream():
            yield trace.get_current_span()
            yield trace.get_current_span()

        token = context.attach(trace.set_span_in_context(span))
        result = _process_async_generator(span, token, stream())
        assert trace.get_current_span() is parent
        assert await result.__anext__() is span
        with tracer.start_as_current_span("consumer") as consumer:
            assert consumer.parent == parent.get_span_context()
            assert await result.__anext__() is span
            assert trace.get_current_span() is consumer
        with pytest.raises(StopAsyncIteration):
            await result.__anext__()
        assert not span.is_recording()
        assert span.status.status_code == trace.StatusCode.UNSET
        assert trace.get_current_span() is parent


@pytest.mark.asyncio
async def test_async_stream_closed_by_another_task():
    tracer = TracerProvider().get_tracer(__name__)
    with tracer.start_as_current_span("workflow") as parent:
        span = tracer.start_span("stream.tool")
        closed_under = []

        async def stream():
            try:
                yield trace.get_current_span()
            finally:
                closed_under.append(trace.get_current_span())

        token = context.attach(trace.set_span_in_context(span))
        result = _process_async_generator(span, token, stream())
        assert await asyncio.create_task(result.__anext__()) is span
        await asyncio.create_task(result.aclose())
        assert closed_under == [span]
        assert not span.is_recording()
        assert trace.get_current_span() is parent


@pytest.mark.asyncio
async def test_cancelling_stream_read_ends_span():
    tracer = TracerProvider().get_tracer(__name__)
    with tracer.start_as_current_span("workflow") as parent:
        span = tracer.start_span("stream.tool")
        reading = asyncio.Event()

        async def stream():
            reading.set()
            await asyncio.Event().wait()
            yield trace.get_current_span()

        token = context.attach(trace.set_span_in_context(span))
        result = _process_async_generator(span, token, stream())
        task = asyncio.create_task(result.__anext__())
        await asyncio.wait_for(reading.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not span.is_recording()
        assert trace.get_current_span() is parent
