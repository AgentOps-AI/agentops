"""Regression tests verifying max_wait_time configures scheduled span export (#1503)."""

import os
from unittest.mock import MagicMock, patch

from agentops.config import Config
from agentops.sdk.core import TracingCore, setup_telemetry


def test_config_defaults_unchanged():
    with patch.dict(os.environ, {}, clear=True):
        cfg = Config()
        assert cfg.max_wait_time == 5000
        assert cfg.export_flush_interval == 1000


def test_config_max_wait_time_sets_export_flush_interval_when_unset():
    with patch.dict(os.environ, {}, clear=True):
        cfg = Config()
        cfg.configure(max_wait_time=25)
        assert cfg.max_wait_time == 25
        assert cfg.export_flush_interval == 25


def test_env_max_wait_time_sets_export_flush_interval_when_env_flush_unset():
    with patch.dict(os.environ, {"AGENTOPS_MAX_WAIT_TIME": "50"}, clear=True):
        cfg = Config()
        assert cfg.max_wait_time == 50
        assert cfg.export_flush_interval == 50


def test_explicit_export_flush_interval_takes_precedence():
    with patch.dict(os.environ, {}, clear=True):
        cfg = Config()
        cfg.configure(export_flush_interval=10000)
        assert cfg.export_flush_interval == 10000

        cfg2 = Config()
        cfg2.configure(max_wait_time=10, export_flush_interval=250)
        assert cfg2.max_wait_time == 10
        assert cfg2.export_flush_interval == 250

    with patch.dict(os.environ, {"AGENTOPS_EXPORT_FLUSH_INTERVAL": "300"}, clear=True):
        cfg3 = Config()
        cfg3.configure(max_wait_time=10)
        assert cfg3.max_wait_time == 10
        assert cfg3.export_flush_interval == 300


def test_setup_telemetry_uses_max_wait_time_when_export_flush_interval_omitted():
    with (
        patch("agentops.sdk.core.AuthenticatedOTLPExporter", return_value=MagicMock()),
        patch("agentops.sdk.core.OTLPMetricExporter", return_value=MagicMock()),
        patch("agentops.sdk.core.PeriodicExportingMetricReader", side_effect=lambda *_a, **_kw: MagicMock()),
        patch("agentops.sdk.core.trace.set_tracer_provider"),
        patch("agentops.sdk.core.metrics.set_meter_provider"),
        patch("agentops.sdk.core.BatchSpanProcessor") as mock_bsp,
    ):
        setup_telemetry(max_wait_time=15)
        assert mock_bsp.call_args.kwargs["schedule_delay_millis"] == 15

        setup_telemetry()
        assert mock_bsp.call_args.kwargs["schedule_delay_millis"] == 1000

        setup_telemetry(export_flush_interval=2500)
        assert mock_bsp.call_args.kwargs["schedule_delay_millis"] == 2500


def test_tracer_core_initialize_uses_max_wait_time_when_export_flush_interval_omitted():
    core = TracingCore.__new__(TracingCore)
    core._initialized = False
    core._config = {}
    core._jwt_provider = None
    core.provider = None
    core._meter_provider = None

    with patch("agentops.sdk.core.setup_telemetry", return_value=(MagicMock(), MagicMock())) as mock_setup:
        core.initialize(max_wait_time=20)
        assert mock_setup.call_args.kwargs["export_flush_interval"] == 20
