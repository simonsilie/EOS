"""Local diagnostics for unexpected EMS failures."""

import platform
from contextvars import ContextVar
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from loguru import logger
from pydantic import ConfigDict

from akkudoktoreos.config.configabc import OHMRAKEL42_ALGORITHM_NAME
from akkudoktoreos.core.emsettings import EnergyManagementStage
from akkudoktoreos.core.pydantic import PydanticBaseModel
from akkudoktoreos.core.version import __version__
from akkudoktoreos.utils.datetimeutil import DateTime, to_datetime

if TYPE_CHECKING:
    from akkudoktoreos.core.ems import EnergyManagement

REPORT_LIMIT = 10
ForecastKey = Literal[
    "pvforecast_ac_power", "loadforecast_power_w", "elecprice_marketprice_wh", "feed_in_tariff_wh"
]
forecast_coverage: ContextVar[dict[ForecastKey, int | None] | None] = ContextVar(
    "forecast_coverage", default=None
)


class DiagnosticEvent(StrEnum):
    """Run events that can be shared without including raw log messages."""

    RUN_STARTED = "Starting energy management run."
    ACQUISITION_FAILED = "DATA_AQUISITION update failed."
    PREDICTION_STARTED = "Starting energy management prediction update."
    PREDICTION_FAILED = "FORECAST_RETRIEVAL update failed."
    OPTIMIZATION_STARTED = "Starting energy management optimization."
    OPTIMIZATION_FAILED = "Energy management optimization failed."
    DISPATCH_FAILED = "CONTROL_DISPATCH update failed."


class DiagnosticReport(PydanticBaseModel):
    """Fields permitted in a local EMS failure report."""

    model_config = ConfigDict(extra="forbid", frozen=True, use_enum_values=False)

    report_id: UUID
    timestamp: DateTime
    eos: str
    python: str
    os: str
    os_release: str
    operation: Literal["energy-management"] = "energy-management"
    stage: EnergyManagementStage
    error: str
    events: tuple[DiagnosticEvent, ...]
    algorithm: str | None = None
    horizon_hours: int | None = None
    interval_seconds: int | None = None
    forecast_slots: dict[ForecastKey, int | None] | None = None


def report_directory(output: Path | None) -> Path:
    """Locate the private report directory without creating it on reads."""
    if output is None:
        raise FileNotFoundError("No EOS output directory configured")
    directory = output / "ems-reports"
    if directory.is_symlink():
        raise OSError("Invalid EMS report directory")
    return directory


def _save(output: Path | None, report: DiagnosticReport) -> None:
    directory = report_directory(output)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{report.report_id}.json"
    stream = NamedTemporaryFile("w", dir=directory, encoding="utf-8", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(report.model_dump_json(mode="json", indent=2, exclude_none=True))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

    try:
        reports = []
        for entry in directory.glob("*.json"):
            if entry == path:
                continue
            try:
                identifier = UUID(entry.stem)
            except ValueError:
                continue
            if str(identifier) == entry.stem and not entry.is_symlink() and entry.is_file():
                reports.append(entry)
        reports.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for old in reports[REPORT_LIMIT - 1 :]:
            old.unlink()
    except OSError:
        logger.warning("Could not rotate EMS reports")


def save_report(ems: "EnergyManagement", exc: Exception, events: list[DiagnosticEvent]) -> UUID:
    """Validate the diagnostic report before creating a file."""
    stage = ems.stage()
    settings = ems.config.optimization if stage == EnergyManagementStage.OPTIMIZATION else None
    report = DiagnosticReport(
        report_id=uuid4(),
        timestamp=to_datetime(in_timezone="UTC"),
        eos=__version__,
        python=platform.python_version(),
        os=platform.system(),
        os_release=platform.release(),
        stage=stage,
        error=type(exc).__name__,
        events=tuple(events),
        algorithm=OHMRAKEL42_ALGORITHM_NAME if settings else None,
        horizon_hours=settings.horizon_hours if settings else None,
        interval_seconds=settings.interval_sec if settings else None,
        forecast_slots=forecast_coverage.get() if settings else None,
    )
    _save(ems.config.general.data_output_path, report)
    return report.report_id
