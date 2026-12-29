"""Lifecycle tests for Google GenAI streaming instrumentation."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from agentops.instrumentation.providers.google_genai.stream_wrapper import (
    generate_content_stream_async_wrapper,
    generate_content_stream_wrapper,
)


def test_close_releases_partially_consumed_stream():
    tracer = Mock()
    released = Mock()

    def chunks():
        try:
            yield SimpleNamespace(text="first")
            yield SimpleNamespace(text="second")
        finally:
            released()

    source = chunks()
    stream = generate_content_stream_wrapper(tracer)(Mock(return_value=source), None, (), {})
    assert next(stream).text == "first"
    released.assert_not_called()
    stream.close()
    stream.close()

    released.assert_called_once_with()
    tracer.start_span.return_value.end.assert_called_once_with()


@pytest.mark.asyncio
async def test_aclose_awaits_partially_consumed_stream_cleanup():
    tracer = Mock()
    released = AsyncMock()

    async def chunks():
        try:
            yield SimpleNamespace(text="first")
            yield SimpleNamespace(text="second")
        finally:
            await released()

    source = chunks()
    stream = await generate_content_stream_async_wrapper(tracer)(AsyncMock(return_value=source), None, (), {})
    assert (await stream.__anext__()).text == "first"
    released.assert_not_awaited()
    await stream.aclose()
    await stream.aclose()

    released.assert_awaited_once_with()
    tracer.start_span.return_value.end.assert_called_once_with()


def test_close_without_a_source_close_method():
    tracer = Mock()
    source = iter([SimpleNamespace(text="first")])
    stream = generate_content_stream_wrapper(tracer)(Mock(return_value=source), None, (), {})
    next(stream)
    stream.close()

    tracer.start_span.return_value.end.assert_called_once_with()


@pytest.mark.asyncio
async def test_aclose_ends_span_if_source_cleanup_fails():
    tracer = Mock()

    async def chunks():
        try:
            yield SimpleNamespace(text="first")
        finally:
            raise RuntimeError("cleanup failed")

    source = chunks()
    stream = await generate_content_stream_async_wrapper(tracer)(AsyncMock(return_value=source), None, (), {})
    await stream.__anext__()

    with pytest.raises(RuntimeError, match="cleanup failed"):
        await stream.aclose()

    tracer.start_span.return_value.end.assert_called_once_with()
