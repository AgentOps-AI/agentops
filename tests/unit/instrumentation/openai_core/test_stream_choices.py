import json

import httpx
import openai
import pytest
from openai.types.chat import ChatCompletionChunk
from opentelemetry.instrumentation.utils import suppress_instrumentation

from agentops.instrumentation.providers.openai.stream_wrapper import OpenaiStreamWrapper, OpenAIAsyncStreamWrapper
from agentops.semconv import MessageAttributes
from agentops.semconv.tool import ToolAttributes


def stream_response(request):
    assert json.loads(request.content)["n"] == 2

    def choice(index, delta, finish_reason=None):
        return {"index": index, "delta": delta, "finish_reason": finish_reason}

    def tool_delta(name, arguments):
        tool = {"index": 0, "function": {"arguments": arguments}}
        if name:
            tool.update({"id": f"call_{name}", "type": "function"})
            tool["function"]["name"] = name
        return {"tool_calls": [tool]}

    chunks = [
        [choice(1, {"role": "assistant", "content": "time"}), choice(0, {"role": "assistant", "content": "weather"})],
        [choice(0, tool_delta("weather", '{"city":')), choice(1, tool_delta("time", '{"zone":'))],
        [choice(1, tool_delta(None, '"UTC"}')), choice(0, tool_delta(None, '"Paris"}'))],
        [choice(0, {}, "tool_calls"), choice(1, {}, "length")],
    ]
    base = {"id": "chatcmpl-1", "model": "gpt-4o-mini", "object": "chat.completion.chunk", "created": 1}
    events = [f"data: {json.dumps({**base, 'choices': choices})}\n\n" for choices in chunks]
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text="".join(events) + "data: [DONE]\n\n")


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_streamed_choices_keep_their_own_tool_calls_and_content(instrumentation, asynchronous):
    params = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "Look it up"}],
        "tools": [{"type": "function", "function": {"name": name}} for name in ("weather", "time")],
        "stream": True,
        "n": 2,
    }
    transport = httpx.MockTransport(stream_response)
    span = instrumentation.tracer_provider.get_tracer(__name__).start_span("completion")
    if asynchronous:
        async with openai.AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=transport)) as client:
            with suppress_instrumentation():
                stream = await client.chat.completions.create(**params)
            chunks = [chunk async for chunk in OpenAIAsyncStreamWrapper(stream, span, params)]
    else:
        with openai.OpenAI(api_key="test", http_client=httpx.Client(transport=transport)) as client:
            with suppress_instrumentation():
                stream = client.chat.completions.create(**params)
            chunks = list(OpenaiStreamWrapper(stream, span, params))

    assert len(chunks) == 4
    spans = instrumentation.get_finished_spans()
    (parent,) = (item for item in spans if item.name == "completion")
    tools = [item for item in spans if item.name.startswith("tool_call.")]
    assert len(tools) == 2
    assert {
        (
            tool.attributes["tool.call.id"],
            tool.attributes[ToolAttributes.TOOL_NAME],
            tool.attributes[ToolAttributes.TOOL_PARAMETERS],
        )
        for tool in tools
    } == {("call_weather", "weather", '{"city":"Paris"}'), ("call_time", "time", '{"zone":"UTC"}')}
    assert all(tool.parent.span_id == parent.context.span_id for tool in tools)
    for index, content, reason in [(0, "weather", "tool_calls"), (1, "time", "length")]:
        assert parent.attributes[MessageAttributes.COMPLETION_CONTENT.format(i=index)] == content
        assert parent.attributes[MessageAttributes.COMPLETION_ROLE.format(i=index)] == "assistant"
        assert parent.attributes[MessageAttributes.COMPLETION_FINISH_REASON.format(i=index)] == reason
    assert parent.attributes["llm.openai.stream.content_length"] == len("weather") + len("time")


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("stop_after", [1, 2, None], ids=["partial", "all-finished", "exhausted"])
async def test_chat_context_exit_records_finished_choices_once(instrumentation, mocker, asynchronous, stop_after):
    """A caller can stop on the last finish reason without reading the stream sentinel."""
    chunks = []
    for i in (1, 0):
        tool = {
            "index": 0,
            "id": f"call_{i}",
            "type": "function",
            "function": {"name": "lookup", "arguments": json.dumps({"id": i})},
        }
        chunks.append(
            ChatCompletionChunk(
                id="chatcmpl-1",
                model="gpt-4o-mini",
                created=1,
                object="chat.completion.chunk",
                choices=[{"index": i, "delta": {"tool_calls": [tool]}, "finish_reason": "tool_calls"}],
            )
        )

    async def async_chunks():
        for chunk in chunks:
            yield chunk

    span = instrumentation.tracer_provider.get_tracer(__name__).start_span("completion")
    end = mocker.spy(span, "end")
    seen = []
    if asynchronous:
        async with OpenAIAsyncStreamWrapper(async_chunks(), span, {"n": 2}) as stream:
            async for chunk in stream:
                seen.append(chunk)
                if len(seen) == stop_after:
                    break
    else:
        with OpenaiStreamWrapper(iter(chunks), span, {"n": 2}) as stream:
            for chunk in stream:
                seen.append(chunk)
                if len(seen) == stop_after:
                    break

    assert seen == chunks[:stop_after]
    end.assert_called_once()
    spans = instrumentation.get_finished_spans()
    (parent,) = (item for item in spans if item.name == "completion")
    tools = [item for item in spans if item.name == "tool_call.lookup"]
    events = [event for event in parent.events if event.name == "stream_completed"]
    if stop_after == 1:
        assert not tools
        assert not events
        return

    assert len(events) == 1
    assert len(tools) == 2
    assert {
        tool.attributes["tool.call.id"]: json.loads(tool.attributes[ToolAttributes.TOOL_PARAMETERS]) for tool in tools
    } == {"call_0": {"id": 0}, "call_1": {"id": 1}}
    assert all(tool.parent.span_id == parent.context.span_id for tool in tools)
    for i in (0, 1):
        assert parent.attributes[MessageAttributes.COMPLETION_FINISH_REASON.format(i=i)] == "tool_calls"
