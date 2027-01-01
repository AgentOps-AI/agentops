"""Independent compatibility tests for legacy/export interval resolution."""

import copy
import dataclasses
import pickle
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

import agentops
from agentops.config import Config
from agentops.sdk import core
from agentops.sdk.core import setup_telemetry


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for key in ("AGENTOPS_MAX_WAIT_TIME", "AGENTOPS_EXPORT_FLUSH_INTERVAL", "OTEL_BSP_SCHEDULE_DELAY"):
        monkeypatch.delenv(key, raising=False)


def test_dataclass_snapshot_can_roundtrip():
    config = Config()
    snapshot = dataclasses.asdict(config)
    assert snapshot == config.dict()
    assert {field.name for field in dataclasses.fields(config)} == set(snapshot)
    assert Config(**snapshot).dict() == snapshot
    assert not any(key.startswith("_") for key in snapshot)
    assert vars(config) == snapshot
    assert Config(**vars(config)).dict() == snapshot


@pytest.mark.parametrize("name", ["max_wait_time", "export_flush_interval"])
def test_dataclass_interval_fields_keep_default_factory(name):
    field = next(field for field in dataclasses.fields(Config) if field.name == name)
    assert field.default_factory is not dataclasses.MISSING
    assert not hasattr(Config, name)


@pytest.mark.parametrize("explicit", [300, 1000, 25, None, 0, -1, "invalid"])
def test_direct_export_assignment_is_explicit(explicit):
    config = Config(max_wait_time=25)
    config.export_flush_interval = explicit
    config.configure(max_wait_time=50)
    # Invalid explicit new intervals should not be silently replaced.
    assert config.export_flush_interval == explicit


def test_assign_default_value_is_still_explicit():
    config = Config()
    config.export_flush_interval = 1000
    config.configure(max_wait_time=25)
    assert config.export_flush_interval == 1000


def test_direct_legacy_assignment_tracks_fallback():
    config = Config()
    config.max_wait_time = 25
    assert config.export_flush_interval == 25
    config.export_flush_interval = 300
    config.max_wait_time = 50
    assert config.export_flush_interval == 300


def test_dict_and_replace_are_effective_snapshots():
    config = Config(max_wait_time=25)
    for clone in (Config(**config.dict()), dataclasses.replace(config)):
        assert clone.dict() == config.dict()
        current = clone.export_flush_interval
        clone.configure(max_wait_time=50)
        assert clone.export_flush_interval == current


@pytest.mark.parametrize("cloner", [copy.copy, copy.deepcopy, lambda c: pickle.loads(pickle.dumps(c))])
def test_object_copy_keeps_provenance(cloner):
    config = Config(max_wait_time=25)
    clone = cloner(config)
    assert clone.dict() == config.dict()
    clone.configure(max_wait_time=50)
    assert clone.export_flush_interval == 50
    assert config.export_flush_interval == 25


@pytest.mark.parametrize("protocol", range(pickle.HIGHEST_PROTOCOL + 1))
@pytest.mark.parametrize("explicit", [False, True])
def test_all_pickle_protocols_keep_interval_provenance(protocol, explicit):
    kwargs = {"export_flush_interval": 25} if explicit else {}
    config = Config(max_wait_time=25, **kwargs)
    restored = pickle.loads(pickle.dumps(config, protocol=protocol))
    assert restored.dict() == config.dict()
    restored.configure(max_wait_time=50)
    assert restored.export_flush_interval == (25 if explicit else 50)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [({}, (5000, 1000)), ({"max_wait_time": 25}, (25, 25)), ({"export_flush_interval": None}, (5000, None))],
)
def test_dataclass_subclass_with_existing_post_init_observes_resolved_fields(arguments, expected):
    @dataclasses.dataclass
    class LocalConfig(Config):
        def __post_init__(self):
            self.seen = (self.max_wait_time, self.export_flush_interval)

    config = LocalConfig(**arguments)
    assert config.seen == expected
    assert (config.max_wait_time, config.export_flush_interval) == expected


def test_restore_older_config_without_tracker():
    config = Config(export_flush_interval=300)
    # Simulates the instance dictionary persisted by pre-change dataclasses.
    if hasattr(config, "_explicit_export_flush_interval"):
        delattr(config, "_explicit_export_flush_interval")
    restored = pickle.loads(pickle.dumps(config))
    restored.configure(max_wait_time=25)
    assert restored.export_flush_interval == 300


def test_explicit_none_preserves_constructor_delegation(monkeypatch):
    monkeypatch.setenv("AGENTOPS_MAX_WAIT_TIME", "25")
    monkeypatch.setenv("AGENTOPS_EXPORT_FLUSH_INTERVAL", "300")
    config = Config(max_wait_time=None, export_flush_interval=None)
    assert config.max_wait_time is None
    assert config.export_flush_interval is None
    config.configure(max_wait_time=50, export_flush_interval=None)
    assert config.export_flush_interval is None


def test_configure_none_is_noop():
    config = Config(max_wait_time=25, export_flush_interval=300)
    config.configure(max_wait_time=None, export_flush_interval=None)
    assert config.max_wait_time == 25
    assert config.export_flush_interval == 300


@pytest.mark.parametrize("legacy", [0, -1, "10", True, False])
def test_previously_ignored_invalid_legacy_still_tolerated(legacy):
    config = Config(max_wait_time=legacy)
    assert config.max_wait_time == legacy
    assert config.export_flush_interval == 1000


@pytest.mark.parametrize("legacy", ["0", "-1"])
def test_invalid_legacy_environment_keeps_default(monkeypatch, legacy):
    monkeypatch.setenv("AGENTOPS_MAX_WAIT_TIME", legacy)
    config = Config()
    assert config.max_wait_time == int(legacy)
    assert config.export_flush_interval == 1000


@pytest.mark.parametrize("explicit,expected", [(None, 1000), (300, 300)])
def test_reconfigure_invalid_legacy_resolves_default_or_explicit(explicit, expected):
    kwargs = {} if explicit is None else {"export_flush_interval": explicit}
    config = Config(max_wait_time=25, **kwargs)
    config.configure(max_wait_time=-2)
    assert config.max_wait_time == -2
    assert config.export_flush_interval == expected


def test_normal_public_field_assignment_unchanged():
    config = Config(export_flush_interval=300)
    values = {
        "api_key": "dummy",
        "endpoint": "http://127.0.0.1:1",
        "app_url": "http://127.0.0.1:2",
        "max_queue_size": 32,
        "default_tags": {"sample"},
        "trace_name": "sample",
        "instrument_llm_calls": False,
        "auto_start_session": False,
        "auto_init": False,
        "skip_auto_end_session": True,
        "env_data_opt_out": True,
        "log_level": "ERROR",
        "fail_safe": True,
        "prefetch_jwt_token": False,
        "log_session_replay_url": False,
        "exporter_endpoint": "http://127.0.0.1:3",
        "exporter": MagicMock(),
        "processor": MagicMock(),
    }
    for key, value in values.items():
        setattr(config, key, value)
        assert getattr(config, key) == value
        assert config.dict()[key] == value
    assert config.export_flush_interval == 300


@pytest.fixture
def tracing(monkeypatch):
    tracing = core.TracingCore()
    monkeypatch.setattr(core, "tracer", tracing)
    setup = MagicMock(return_value=(MagicMock(), MagicMock()))
    monkeypatch.setattr(core, "setup_telemetry", setup)
    try:
        yield tracing, setup
    finally:
        tracing._initialized = False


@pytest.mark.parametrize("arguments", [{}, {"max_wait_time": 25}])
def test_config_derived_interval_respects_explicit_legacy_core_override(tracing, arguments):
    tracer, setup = tracing
    tracer.initialize_from_config(Config(**arguments), max_wait_time=50)
    assert tracer.config["export_flush_interval"] == 50
    assert setup.call_args.kwargs["export_flush_interval"] == 50


def test_config_explicit_new_precedes_legacy_core_override(tracing):
    tracer, setup = tracing
    tracer.initialize_from_config(Config(export_flush_interval=300), max_wait_time=50)
    assert tracer.config["export_flush_interval"] == 300
    assert setup.call_args.kwargs["export_flush_interval"] == 300


def test_plain_dict_is_explicit_snapshot(tracing):
    tracer, setup = tracing
    tracer.initialize_from_config({"max_wait_time": 25, "export_flush_interval": 25}, max_wait_time=50)
    assert tracer.config["export_flush_interval"] == 25
    assert setup.call_args.kwargs["export_flush_interval"] == 25


def test_core_explicit_none_from_dict_is_preserved(tracing):
    tracer, setup = tracing
    tracer.initialize_from_config({"max_wait_time": None, "export_flush_interval": None})
    assert tracer.config["max_wait_time"] is None
    assert tracer.config["export_flush_interval"] is None
    assert setup.call_args.kwargs["export_flush_interval"] is None


class MemoryExporter(SpanExporter):
    def export(self, spans):
        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass


@pytest.fixture
def real_setup(monkeypatch):
    monkeypatch.setattr(core, "setup_telemetry", setup_telemetry)
    # Real TracerProvider + BatchSpanProcessor. Disable unrelated metric
    # networking, global registrations, and terminal-print processor.
    monkeypatch.setattr(core, "AuthenticatedOTLPExporter", lambda **kwargs: MemoryExporter())
    for name in (
        "OTLPMetricExporter",
        "PeriodicExportingMetricReader",
        "MeterProvider",
        "InternalSpanProcessor",
        "setup_print_logger",
    ):
        monkeypatch.setattr(core, name, MagicMock())
    monkeypatch.setattr(core.trace, "set_tracer_provider", MagicMock())
    monkeypatch.setattr(core.metrics, "set_meter_provider", MagicMock())
    return core.setup_telemetry


def actual_delay(setup, **kwargs):
    provider, _ = setup(**kwargs)
    try:
        processor = next(
            p for p in provider._active_span_processor._span_processors if isinstance(p, BatchSpanProcessor)
        )
        # OTel 1.31 uses the direct attribute; newer versions wrap a batch processor.
        if hasattr(processor, "schedule_delay_millis"):
            return processor.schedule_delay_millis
        if hasattr(processor, "_schedule_delay_millis"):
            return processor._schedule_delay_millis
        return processor._batch_processor._schedule_delay_millis
    finally:
        provider.shutdown()


def test_explicit_none_delegates_to_real_otel(real_setup, monkeypatch):
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "37")
    assert actual_delay(real_setup) == 1000
    assert actual_delay(real_setup, export_flush_interval=None, max_wait_time=25) == 37


@pytest.mark.parametrize("legacy", [0, -1, "10", True])
def test_invalid_legacy_does_not_break_real_setup(real_setup, legacy):
    assert actual_delay(real_setup, max_wait_time=legacy) == 1000


@pytest.mark.parametrize("explicit", [0, -1])
def test_explicit_invalid_new_interval_still_validated_by_otel(real_setup, explicit):
    with pytest.raises(ValueError):
        actual_delay(real_setup, export_flush_interval=explicit)


def test_public_configure_accepts_documented_export_interval(monkeypatch):
    warning = MagicMock()
    client = MagicMock()
    monkeypatch.setattr(agentops.logger, "warning", warning)
    monkeypatch.setattr(agentops, "get_client", lambda: client)
    agentops.configure(export_flush_interval=25)
    client.configure.assert_called_once_with(export_flush_interval=25)
    warning.assert_not_called()
