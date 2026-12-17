"""Local diagnostics for failed energy-management runs."""

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_ohmrakel42ems import ems_world  # noqa: F401  (registers the fixture)
from test_ohmrakel42ems import (
    SIMPLE_DEVICES,
    SIMPLE_SOC,
    START,
    configure,
    request_for,
)
from test_requestfixtures import fake_measurement_fixture  # noqa: F401  (registers the fixture)
from test_requestfixtures import forecast_series

from akkudoktoreos.config.config import ConfigEOS
from akkudoktoreos.core import ems as ems_module
from akkudoktoreos.core.emplan import EnergyManagementPlan
from akkudoktoreos.core.ems import EnergyManagement, EnergyManagementStage
from akkudoktoreos.core.emsdiagnostics import DiagnosticEvent, DiagnosticReport
from akkudoktoreos.core.emsettings import EnergyManagementMode
from akkudoktoreos.optimization.request import PlanningRequest


class TestEmsDiagnostics:
    """Exercise the local report through automatic and API-triggered EMS runs."""

    @pytest.mark.parametrize(
        ("invalid", "field"),
        [
            ({"events": ["token=private"]}, "events"),
            ({"password": "private"}, "password"),
            ({"forecast_slots": {"Berlin": 24}}, "forecast_slots"),
        ],
    )
    def test_rejects_unapproved_content(self, invalid: dict[str, Any], field: str) -> None:
        data = {
            "report_id": "b3758592-d92e-4565-8360-57a6b3018330",
            "timestamp": START,
            "eos": "0.4.1",
            "python": "3.13",
            "os": "Linux",
            "os_release": "6.1",
            "stage": EnergyManagementStage.OPTIMIZATION,
            "error": "RuntimeError",
            "events": [DiagnosticEvent.RUN_STARTED],
        }
        with pytest.raises(ValidationError) as caught:
            DiagnosticReport.model_validate(data | invalid)
        assert [error["loc"][0] for error in caught.value.errors()] == [field]

    def test_local_report(self, ems_world: EnergyManagement, config_eos: ConfigEOS) -> None:
        from akkudoktoreos.server import eos

        configure(config_eos, SIMPLE_DEVICES)
        output = config_eos.general.data_output_path
        assert output is not None
        directory = output / "ems-reports"
        client = TestClient(eos.app, raise_server_exceptions=False)
        body = {"soc": SIMPLE_SOC, "forecasts": forecast_series("optimize_input_1.json", 3600)}
        secret = "password=hunter2 token=abc123 location=Berlin"
        previous = Mock(spec=EnergyManagementPlan)
        with (
            patch.object(EnergyManagement, "_plan", previous),
            patch("akkudoktoreos.optimization.planner.run_planning", return_value=MagicMock()),
            patch(
                "akkudoktoreos.optimization.planner.warm_start_of", side_effect=RuntimeError(secret)
            ),
        ):
            response = client.post("/v1/energy-management/run", json=body)
            assert ems_world.plan() is previous
        assert response.status_code == 500
        identifier = response.json()["report_id"]
        path = directory / f"{identifier}.json"
        url = f"/v1/energy-management/reports/{identifier}"
        preview = client.get(url)
        assert preview.content == path.read_bytes()
        assert "content-disposition" not in preview.headers
        report = preview.json()
        assert report["events"] == [
            DiagnosticEvent.RUN_STARTED,
            DiagnosticEvent.PREDICTION_STARTED,
            DiagnosticEvent.OPTIMIZATION_STARTED,
            DiagnosticEvent.OPTIMIZATION_FAILED,
        ]
        assert report["report_id"] == identifier
        assert report["error"] == "RuntimeError"
        assert report["stage"] == "OPTIMIZATION"
        assert report["timestamp"].endswith("Z")
        assert report["algorithm"] == "OHMRAKEL42"
        assert report["horizon_hours"] == 24
        assert list(report["forecast_slots"].values()) == [24] * 4
        for value in ("hunter2", "abc123", "Berlin", "bat1", "latitude", "longitude"):
            assert value not in preview.text
        download = client.get(url, params={"download": True})
        assert download.content == preview.content
        assert (
            download.headers["content-disposition"] == f'attachment; filename="{identifier}.json"'
        )
        private = output / "private.json"
        path.rename(private)
        assert client.get(url).status_code == 404
        path.symlink_to(private)
        assert client.get(url).status_code == 404

    @pytest.mark.asyncio
    async def test_interrupted_forecast_read(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        configure(config_eos, SIMPLE_DEVICES)
        request = request_for(3600, SIMPLE_SOC)
        request.forecasts.total_load = None
        with (
            patch.object(
                PlanningRequest, "prediction", Mock(update_data=AsyncMock(side_effect=RuntimeError))
            ),
            pytest.raises(RuntimeError),
        ):
            await ems_world.run(
                start_datetime=START,
                mode=EnergyManagementMode.OPTIMIZATION,
                ohmrakel42_request=request,
            )
        output = config_eos.general.data_output_path
        assert output is not None
        (path,) = (output / "ems-reports").glob("*.json")
        assert json.loads(path.read_text())["forecast_slots"] == {
            "pvforecast_ac_power": 24,
            "loadforecast_power_w": None,
        }

    @pytest.mark.asyncio
    async def test_retention_and_storage_failure(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        output = config_eos.general.data_output_path
        assert output is not None
        directory = output / "ems-reports"
        directory.mkdir(parents=True)
        unrelated = directory / "other.json"
        unrelated.touch()
        with patch.object(PlanningRequest, "resolve", side_effect=RuntimeError("failed")):
            for _ in range(11):
                with pytest.raises(RuntimeError, match="failed"):
                    await ems_world.run(mode=EnergyManagementMode.OPTIMIZATION)
        assert unrelated.exists()
        assert len(list(directory.glob("*.json"))) == 11
        assert ems_world.stage() == EnergyManagementStage.IDLE
        error = RuntimeError("original")
        with (
            patch.object(PlanningRequest, "resolve", side_effect=error),
            patch.object(ems_module, "save_report", side_effect=OSError("full")),
            pytest.raises(RuntimeError) as caught,
        ):
            await ems_world.run(mode=EnergyManagementMode.OPTIMIZATION)
        assert caught.value is error
        assert not hasattr(error, "ems_report_id")

    @pytest.mark.asyncio
    async def test_no_report_for_recovered_or_invalid_runs(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        output = config_eos.general.data_output_path
        assert output is not None
        with patch.object(ems_world.prediction, "update_data", side_effect=RuntimeError):
            await ems_world.run(mode=EnergyManagementMode.PREDICTION)
        with (
            patch.object(PlanningRequest, "resolve", side_effect=ValueError),
            pytest.raises(ValueError),
        ):
            await ems_world.run(mode=EnergyManagementMode.OPTIMIZATION)
        assert not (output / "ems-reports").exists()
