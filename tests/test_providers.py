import pytest
from types import SimpleNamespace
from unittest.mock import Mock

from veracite import config
from veracite.providers import (AuthenticationError, BaseProvider, DemoMemoryCacheProvider, GeminiProvider,
                                InvalidModelError, InvalidRequestError, OpenAICompatProvider, ProviderError,
                                ProviderNetworkError, ProviderResponse, ProviderTimeout, ProviderUnavailableError,
                                QuotaError, RateLimitError, RetryingProvider,
                                ScriptedProvider, _retryable_transport_error, model_time_budget)


def test_transient_transport_failures_are_retryable():
    assert _retryable_transport_error(ConnectionError("connection reset"))
    assert _retryable_transport_error(TimeoutError("timed out")) is False  # timeout errors use ProviderTimeout mapping
    assert _retryable_transport_error(ValueError("bad request")) is False


def test_provider_status_names_identify_retryable_network_errors():
    class ConnectError(Exception):
        pass

    class RemoteProtocolError(Exception):
        pass

    assert _retryable_transport_error(ConnectError("connection refused"))
    assert _retryable_transport_error(RemoteProtocolError("peer reset"))


def test_openai_compatible_provider_requires_an_explicit_endpoint(monkeypatch):
    monkeypatch.setattr(config.settings, "openai_base_url", None)
    with pytest.raises(ProviderError, match="OPENAI_BASE_URL"):
        OpenAICompatProvider()


def test_local_ollama_endpoint_supports_no_api_key(monkeypatch):
    monkeypatch.setattr(config.settings, "openai_base_url", "http://localhost:11434/v1")
    monkeypatch.setattr(config.settings, "openai_api_key", None)
    client = OpenAICompatProvider()
    assert str(client.client.api_key) == "not-needed"


def test_remote_compatible_endpoint_requires_a_key(monkeypatch):
    monkeypatch.setattr(config.settings, "openai_base_url", "https://api.example.test/v1")
    monkeypatch.setattr(config.settings, "openai_api_key", None)
    with pytest.raises(ProviderError, match="OPENAI_API_KEY"):
        OpenAICompatProvider()


def test_gemini_request_uses_configured_model_payload_and_split_timeouts(monkeypatch):
    from google import genai
    import httpx2

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(config.settings, "model", "gemini-3.5-flash")
    monkeypatch.setattr(config.settings, "gemini_api_version", "v1beta")
    monkeypatch.setattr(config.settings, "thinking_level", "LOW")
    monkeypatch.setattr(config.settings, "llm_connect_timeout_s", 7)
    monkeypatch.setattr(config.settings, "llm_read_timeout_s", 91)
    fake_response = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(function_call=None, text='{"ok":true}', thought=False)]))],
        usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=4, thoughts_token_count=1),
    )
    models = Mock()
    models.generate_content.return_value = fake_response
    client_ctor = Mock(return_value=Mock(models=models))
    monkeypatch.setattr(genai, "Client", client_ctor)

    provider = GeminiProvider()
    result = provider.chat("safe system", [{"role": "user", "content": "synthetic question"}], json_mode=True)

    client_ctor.assert_called_once()
    options = client_ctor.call_args.kwargs["http_options"]
    assert options.api_version == "v1beta"
    assert options.timeout == 91_000
    assert options.retry_options.attempts == 1  # RetryingProvider owns retries.
    transport = options.httpx_client
    captured = {}

    def request(_self, *args, timeout=None, **kwargs):
        captured["timeout"] = timeout
        return "mock response"

    monkeypatch.setattr(httpx2.Client, "request", request)
    transport.request("GET", "https://example.test", timeout=91)
    assert captured["timeout"].connect == 7
    assert captured["timeout"].read == 91
    kwargs = models.generate_content.call_args.kwargs
    assert kwargs["model"] == "gemini-3.5-flash"
    assert kwargs["config"].thinking_config.thinking_level == "LOW"
    assert kwargs["config"].response_mime_type == "application/json"
    assert kwargs["config"].max_output_tokens == config.settings.llm_max_output_tokens
    assert kwargs["config"].temperature is None
    assert result.text == '{"ok":true}' and (result.tokens_in, result.tokens_out) == (12, 5)


def test_gemini_api_errors_are_safe_and_retry_is_bounded(monkeypatch, caplog):
    from google.genai import errors

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    models = Mock()
    models.generate_content.side_effect = errors.APIError(504, {"message": "private payload and secret marker SHOULD_NOT_LEAK"})
    monkeypatch.setattr("google.genai.Client", Mock(return_value=Mock(models=models)))
    provider = GeminiProvider()
    wrapper = RetryingProvider(provider, max_retries=2, base_delay=0)
    monkeypatch.setattr("veracite.providers.time.sleep", lambda _delay: None)

    with pytest.raises(ProviderTimeout, match="HTTP 504") as raised:
        wrapper.chat("synthetic", [{"role": "user", "content": "synthetic"}])

    assert models.generate_content.call_count == 3
    assert "SHOULD_NOT_LEAK" not in str(raised.value)
    assert "SHOULD_NOT_LEAK" not in caplog.text
    assert len(wrapper.events) == 2
    assert all(event["status_code"] == 504 for event in wrapper.events)
    assert "status=504" in caplog.text


@pytest.mark.parametrize(("status", "body", "expected", "attempts"), [
    (401, {"error": {"message": "API key is invalid"}}, AuthenticationError, 1),
    (403, {"error": {"message": "Permission denied"}}, AuthenticationError, 1),
    (404, {"error": {"message": "models/no-such-model was not found"}}, InvalidModelError, 1),
    (400, {"error": {"message": "Invalid generation configuration"}}, InvalidRequestError, 1),
    (400, {"error": {"message": "API key test-key is not valid"}}, AuthenticationError, 1),
    (429, {"error": {"message": "Daily quota exceeded", "status": "RESOURCE_EXHAUSTED"}}, QuotaError, 1),
    (429, {"error": {"message": "Too many requests; retry after 1s"}}, RateLimitError, 2),
    (503, {"error": {"message": "Temporarily unavailable"}}, ProviderUnavailableError, 2),
])
def test_gemini_failure_categories_have_safe_bounded_retry(monkeypatch, caplog, status, body, expected, attempts):
    from google import genai
    from google.genai import errors

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    models = Mock()
    models.generate_content.side_effect = errors.APIError(status, body)
    monkeypatch.setattr(genai, "Client", Mock(return_value=Mock(models=models)))
    monkeypatch.setattr("veracite.providers.time.sleep", lambda _delay: None)
    wrapped = RetryingProvider(GeminiProvider(), max_retries=1, base_delay=0)

    with pytest.raises(expected) as raised:
        wrapped.chat("synthetic system", [{"role": "user", "content": "synthetic question"}])

    assert models.generate_content.call_count == attempts
    assert getattr(raised.value, "status_code", None) == status
    assert "test-key" not in str(raised.value)
    assert "category=" + raised.value.category in caplog.text
    assert f"status={status}" in caplog.text


def test_gemini_network_exception_preserves_sanitized_cause_and_retries_once(monkeypatch, caplog):
    from google import genai
    import httpx2

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    models = Mock()
    models.generate_content.side_effect = httpx2.ConnectError(
        "[WinError 10061] proxy http://test-key@127.0.0.1:9 refused for patient SYN-001"
    )
    monkeypatch.setattr(genai, "Client", Mock(return_value=Mock(models=models)))
    monkeypatch.setattr("veracite.providers.time.sleep", lambda _delay: None)
    wrapped = RetryingProvider(GeminiProvider(), max_retries=1, base_delay=0)

    with pytest.raises(ProviderNetworkError) as raised:
        wrapped.chat("synthetic system", [{"role": "user", "content": "synthetic question"}])

    assert models.generate_content.call_count == 2
    assert "10061" in str(raised.value)
    assert "test-key" not in str(raised.value) and "SYN-001" not in str(raised.value)
    assert "category=network" in caplog.text and "status=unknown" in caplog.text
    assert "test-key" not in caplog.text and "SYN-001" not in caplog.text


def test_gemini_transport_timeout_maps_to_timeout_and_retries_once(monkeypatch):
    from google import genai
    import httpx2

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    models = Mock()
    models.generate_content.side_effect = httpx2.ReadTimeout("read timed out")
    monkeypatch.setattr(genai, "Client", Mock(return_value=Mock(models=models)))
    monkeypatch.setattr("veracite.providers.time.sleep", lambda _delay: None)
    wrapped = RetryingProvider(GeminiProvider(), max_retries=1, base_delay=0)

    with pytest.raises(ProviderTimeout, match="ReadTimeout"):
        wrapped.chat("synthetic system", [{"role": "user", "content": "synthetic question"}])
    assert models.generate_content.call_count == 2


def test_gemini_503_retry_honors_retryinfo_then_uses_success(monkeypatch):
    from google import genai
    from google.genai import errors

    monkeypatch.setattr(config.settings, "gemini_api_key", "test-key")
    fake_response = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(function_call=None, text="OK", thought=False)]))],
        usage_metadata=None,
    )
    models = Mock()
    models.generate_content.side_effect = [
        errors.APIError(503, {"error": {"details": [
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "3s"}
        ]}}),
        fake_response,
    ]
    monkeypatch.setattr("google.genai.Client", Mock(return_value=Mock(models=models)))
    sleeps = []
    monkeypatch.setattr("veracite.providers.time.sleep", sleeps.append)
    provider = RetryingProvider(GeminiProvider(), max_retries=2, base_delay=0.5, max_delay=10)

    response = provider.chat("system", [{"role": "user", "content": "synthetic"}], json_mode=True)

    assert response.text == "OK"
    assert models.generate_content.call_count == 2
    assert sleeps == [3.0]
    assert provider.events[0]["status_code"] == 503


def test_demo_cache_reuses_only_success_and_marks_response_cached():
    inner = ScriptedProvider([ProviderResponse(text="synthetic answer", tokens_in=20, tokens_out=8)])
    cached = DemoMemoryCacheProvider(inner)
    args = ("synthetic system", [{"role": "user", "content": "synthetic prompt"}])

    first = cached.chat(*args)
    second = cached.chat(*args)

    assert first.text == second.text == "synthetic answer"
    assert not first.cached and second.cached
    assert (second.tokens_in, second.tokens_out, second.latency_ms) == (0, 0, 0)
    assert len(inner.calls) == 1


def test_demo_cache_does_not_store_failed_requests():
    inner = ScriptedProvider([ProviderError("offline"), ProviderResponse(text="successful retry")])
    cached = DemoMemoryCacheProvider(inner)
    args = ("synthetic system", [{"role": "user", "content": "unique failed prompt"}])

    with pytest.raises(ProviderError):
        cached.chat(*args)
    response = cached.chat(*args)
    replay = cached.chat(*args)

    assert response.text == replay.text == "successful retry"
    assert replay.cached
    assert len(inner.calls) == 2


def test_model_budget_prevents_a_late_retry():
    class SlowTransient(BaseProvider):
        name = "mock"
        model = "mock"

        def __init__(self):
            self.calls = 0

        def chat(self, *args, **kwargs):
            self.calls += 1
            import time
            time.sleep(0.11)
            raise ProviderTimeout("synthetic timeout")

    inner = SlowTransient()
    wrapper = RetryingProvider(inner, max_retries=1, base_delay=0, max_delay=0)
    with pytest.raises(ProviderTimeout):
        with model_time_budget(0.1):
            wrapper.chat("system", [{"role": "user", "content": "synthetic"}])
    assert inner.calls == 1
