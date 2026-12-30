"""Regression tests for resolved span export intervals across SDK entry points."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agentops.config import Config
from agentops.sdk import core as sdk_core
from agentops.sdk.core import setup_telemetry


@pytest.fixture
def clean_interval_env(monkeypatch):
    monkeypatch.delenv("AGENTOPS_MAX_WAIT_TIME", raising=False)
    monkeypatch.delenv("AGENTOPS_EXPORT_FLUSH_INTERVAL", raising=False)


@pytest.mark.parametrize(
    ("arguments", "expected_wait", "expected_flush"),
    [
        ({}, 5000, 1000),
        ({"max_wait_time": 25}, 25, 25),
        ({"max_wait_time": 5000}, 5000, 5000),
        ({"export_flush_interval": 1000, "max_wait_time": 25}, 25, 1000),
        ({"export_flush_interval": 300}, 5000, 300),
    ],
)
def test_constructor_resolution(clean_interval_env, arguments, expected_wait, expected_flush):
    config = Config(**arguments)
    assert config.max_wait_time == expected_wait
    assert config.export_flush_interval == expected_flush
    assert config.dict()["export_flush_interval"] == expected_flush


@pytest.mark.parametrize(
    ("environment", "configure", "expected"),
    [
        ({}, {"max_wait_time": 25}, 25),
        ({"AGENTOPS_MAX_WAIT_TIME": "5000"}, {}, 5000),
        ({"AGENTOPS_MAX_WAIT_TIME": "25"}, {}, 25),
        ({"AGENTOPS_EXPORT_FLUSH_INTERVAL": "300"}, {"max_wait_time": 25}, 300),
        ({"AGENTOPS_MAX_WAIT_TIME": "25"}, {"export_flush_interval": 1000}, 1000),
        ({"AGENTOPS_MAX_WAIT_TIME": "invalid"}, {}, 1000),
        ({"AGENTOPS_EXPORT_FLUSH_INTERVAL": "invalid"}, {"max_wait_time": 25}, 25),
    ],
)
def test_environment_and_configure_resolution(clean_interval_env, monkeypatch, environment, configure, expected):
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    config = Config()
    config.configure(**configure)
    assert config.export_flush_interval == expected


def test_configure_preserves_explicit_constructor_interval(clean_interval_env):
    config = Config(export_flush_interval=300)
    config.configure(max_wait_time=25)
    assert config.max_wait_time == 25
    assert config.export_flush_interval == 300


def test_configure_can_change_legacy_interval_until_explicitly_overridden(clean_interval_env):
    config = Config(max_wait_time=25)
    config.configure(max_wait_time=50)
    assert config.export_flush_interval == 50
    config.configure(export_flush_interval=1000)
    config.configure(max_wait_time=75)
    assert config.export_flush_interval == 1000


@pytest.fixture
def setup_spies(monkeypatch):
    monkeypatch.setattr(sdk_core, "setup_telemetry", setup_telemetry)
    for name in (
        "AuthenticatedOTLPExporter",
        "OTLPMetricExporter",
        "PeriodicExportingMetricReader",
        "MeterProvider",
        "TracerProvider",
        "InternalSpanProcessor",
        "setup_print_logger",
    ):
        monkeypatch.setattr(sdk_core, name, MagicMock())
    monkeypatch.setattr(sdk_core.trace, "set_tracer_provider", MagicMock())
    monkeypatch.setattr(sdk_core.metrics, "set_meter_provider", MagicMock())
    processor = MagicMock()
    monkeypatch.setattr(sdk_core, "BatchSpanProcessor", processor)
    return processor


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({}, 1000),
        ({"max_wait_time": 25}, 25),
        ({"max_wait_time": 5000}, 5000),
        ({"max_wait_time": 5000, "export_flush_interval": 1000}, 1000),
        ({"max_wait_time": 25, "export_flush_interval": 300}, 300),
    ],
)
def test_direct_setup_resolution(setup_spies, arguments, expected):
    sdk_core.setup_telemetry(**arguments)
    assert setup_spies.call_args.kwargs["schedule_delay_millis"] == expected


@pytest.mark.parametrize("max_wait", [25, 5000])
def test_core_initialization_matches_direct_setup(setup_spies, max_wait):
    tracing = sdk_core.TracingCore()
    try:
        tracing.initialize(max_wait_time=max_wait)
        assert tracing.config["export_flush_interval"] == max_wait
        assert setup_spies.call_args.kwargs["schedule_delay_millis"] == max_wait
    finally:
        tracing._initialized = False


def test_legacy_config_object_omitting_new_interval(setup_spies, monkeypatch):
    tracing = sdk_core.TracingCore()
    monkeypatch.setattr(sdk_core, "tracer", tracing)
    try:
        tracing.initialize_from_config(SimpleNamespace(max_wait_time=25))
        assert tracing.config["export_flush_interval"] == 25
        assert setup_spies.call_args.kwargs["schedule_delay_millis"] == 25
    finally:
        tracing._initialized = False
