from unittest.mock import Mock, call

import pytest
from openai.types.chat import ChatCompletionChunk

from agentops.instrumentation.providers.openai import stream_wrapper
from agentops.semconv import MessageAttributes


def _chunk(index, delta, finish_reason=None):
    return ChatCompletionChunk(
        id="chatcmpl-test",
        model="test",
        created=1,
        object="chat.completion.chunk",
        choices=[{"index": index, "delta": delta, "finish_reason": finish_reason}],
    )


async def _stream(chunks):
    for chunk in chunks:
        yield chunk


async def _consume(chunks, use_async):
    span = Mock()
    if use_async:
        wrapper = stream_wrapper.OpenAIAsyncStreamWrapper(_stream(chunks), span, {"n": 2})
        assert [chunk async for chunk in wrapper] == chunks
    else:
        wrapper = stream_wrapper.OpenaiStreamWrapper(iter(chunks), span, {"n": 2})
        assert list(wrapper) == chunks
    return span


@pytest.mark.parametrize("use_async", [False, True])
async def test_streamed_tool_indices_are_local_to_each_choice(monkeypatch, use_async):
    create_span = Mock()
    monkeypatch.setattr(stream_wrapper, "_create_tool_span", create_span)
    chunks = []
    for i in (0, 1):
        tool = {
            "index": 0,
            "id": f"call-{i}",
            "type": "function",
            "function": {"name": "lookup", "arguments": '{"id":'},
        }
        chunks.append(_chunk(i, {"tool_calls": [tool]}))
    for i in (1, 0):
        tail = {"index": 0, "function": {"arguments": str(i) + "}"}}
        chunks.append(_chunk(i, {"tool_calls": [tail]}, "tool_calls"))

    await _consume(chunks, use_async)

    tools = [args[0][1] for args in create_span.call_args_list]
    assert {tool["id"]: tool["function"]["arguments"] for tool in tools} == {
        "call-0": '{"id":0}',
        "call-1": '{"id":1}',
    }


@pytest.mark.parametrize("use_async", [False, True])
async def test_streamed_text_and_finish_reasons_keep_their_choice_index(use_async):
    span = await _consume(
        [
            _chunk(0, {"content": "a"}),
            _chunk(1, {"content": "xy"}, "length"),
            _chunk(0, {"content": "b"}, "stop"),
        ],
        use_async,
    )

    attributes = span.set_attribute.call_args_list
    for index, text, finish in [(0, "ab", "stop"), (1, "xy", "length")]:
        assert call(MessageAttributes.COMPLETION_CONTENT.format(i=index), text) in attributes
        assert call(MessageAttributes.COMPLETION_FINISH_REASON.format(i=index), finish) in attributes
    assert call("llm.openai.stream.content_length", 4) in attributes
