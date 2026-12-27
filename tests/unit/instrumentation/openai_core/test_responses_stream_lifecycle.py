"""The Responses stream owns one span and one OpenTelemetry context token."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from agentops.instrumentation.providers.openai import stream_wrapper


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", [True, False])
async def test_async_iteration_of_sync_source_finishes_once(empty):
    events = [] if empty else [SimpleNamespace(type="response.output_text.delta", delta="ok")]
    span = Mock()
    with patch.object(stream_wrapper, "context_api") as context:
        stream = stream_wrapper.ResponsesAPIStreamWrapper(iter(events), span, {})
        assert [event async for event in stream] == events

        span.end.assert_called_once_with()
        context.detach.assert_called_once_with(context.attach.return_value)
        assert [call.args[0] for call in span.add_event.call_args_list].count("stream_completed") == 1


@pytest.mark.asyncio
async def test_exhausted_responses_stream_stays_exhausted():
    async def source():
        yield SimpleNamespace(type="response.output_text.delta", delta="ok")

    span = Mock()
    with patch.object(stream_wrapper, "context_api") as context:
        stream = stream_wrapper.ResponsesAPIStreamWrapper(source(), span, {})
        assert [event.delta async for event in stream] == ["ok"]
        with pytest.raises(StopAsyncIteration):
            await stream.__anext__()

        span.end.assert_called_once_with()
        context.detach.assert_called_once_with(context.attach.return_value)
