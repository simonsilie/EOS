"""Compare daily forecasts on a common local time axis."""

from itertools import pairwise
from typing import Optional, Union

import pandas as pd
import requests
from babel.numbers import format_decimal
from bokeh.embed import components
from bokeh.layouts import column
from bokeh.models import (
    BasicTicker,
    ColumnDataSource,
    CustomJS,
    CustomJSTickFormatter,
    LinearAxis,
    Range1d,
)
from bokeh.models.annotations import Label, Span, Title
from fasthtml.common import Input
from fasthtml.common import Label as FormLabel
from monsterui.franken import FT, Details, Div, Grid, NotStr, P, Strong, Summary

from akkudoktoreos.core.pydantic import PydanticDateTimeSeries
from akkudoktoreos.server.dash.bokeh import (
    Bokeh,
    bokey_apply_theme_to_plot,
    create_figure,
)
from akkudoktoreos.server.dash.components import Error
from akkudoktoreos.server.dash.translation import LANGUAGE
from akkudoktoreos.server.dash.translation import translate as tr
from akkudoktoreos.utils.datetimeutil import DateTime, to_datetime


def _day(overview: dict, day: DateTime, dark: bool) -> FT:
    start = day.int_timestamp * 1000
    end = day.add(days=1).int_timestamp * 1000
    window = Range1d(start=start, end=end)
    ink = "white" if dark else "black"
    marker = Span(dimension="height", line_color=ink, line_width=2)
    clock = Label(
        x=0,
        y=0,
        y_units="screen",
        text_color=ink,
        text_font_size="10pt",
        background_fill_color="#1e1e1e" if dark else "white",
    )
    select = CustomJS(
        args=dict(marker=marker, clock=clock, zone=overview["timezone"], windowRange=window),
        code="""
        if (cb_obj.x < windowRange.start || cb_obj.x >= windowRange.end) return;
        marker.location = clock.x = Math.round(cb_obj.x / 1000) * 1000;
        clock.text_align = cb_obj.x > (windowRange.start + windowRange.end)/2 ? "right" : "left";
        clock.text = new Intl.DateTimeFormat("en-GB", {
            timeZone: zone, hour: "2-digit", minute: "2-digit", timeZoneName: "shortOffset"
        }).format(clock.x);
        """,
    )
    formatter = CustomJSTickFormatter(
        args=dict(zone=overview["timezone"]),
        code="""
        return new Intl.DateTimeFormat("en-GB", {
            timeZone: zone, hour: "2-digit", minute: "2-digit"
        }).format(tick);
    """,
    )
    totals = []
    plots = []
    for key, title, color in (
        ("pv", tr("PV yield"), "#e9ac36" if dark else "#ae6c07"),
        ("load", tr("Household consumption"), "#62baf0" if dark else "#2576ac"),
        ("price", tr("Grid purchase price"), "#4ac6a3" if dark else "#087960"),
    ):
        series = overview.get(key) or {}
        points = series.get("price" if key == "price" else "forecast", [])
        # Raw samples mark interval starts. Never extend a bar across missing intervals.
        samples = [(t, v) for t, v in points if start <= t < end]
        times = [t for t, _ in samples]
        step = min([3_600_000, *(b - a for a, b in pairwise(times))])
        complete = len(times) * step == end - start and all(
            t == start + i * step for i, t in enumerate(times)
        )
        if key != "price":
            daily = next((row for row in series.get("daily", []) if row["day"] == start), None)
            complete = complete and bool(daily and daily["complete"])
            total = "—"
            if daily and times:
                total = (
                    format_decimal(daily["forecast_kwh"], "#,##0.00", locale=LANGUAGE.get())
                    + " kWh"
                )
                if not complete:
                    total += " (" + tr("partial") + ")"
            totals.append(Div(P(title, cls="text-sm"), Strong(total, cls="text-lg tabular-nums")))
        unit = series.get("unit", "ct/kWh") if key == "price" else "W"
        heading = f"{title} [{unit}]"
        if not complete:
            heading += " · " + (tr("Incomplete") if times else tr("No data"))
        chart_title = Title(text=heading)
        chart_title.update(offset=-48)
        plot = create_figure(
            title=chart_title,
            x_range=window,
            sizing_mode="stretch_width",
            height=164,
            tools="",
            toolbar_location=None,
            min_border_left=54,
            min_border_right=22,
        )
        plot.xaxis.ticker = [day.set(hour=h).int_timestamp * 1000 for h in (0, 6, 12, 18)] + [end]
        plot.yaxis.minor_tick_line_color = None
        plot.yaxis.ticker = BasicTicker(desired_num_ticks=4)
        if not times:
            plot.y_range = Range1d(start=0, end=1)
            plot.yaxis.visible = False
            plot.ygrid.visible = False
        plot.xaxis.formatter = formatter
        plot.vbar(
            x=[t + step / 2 for t in times],
            top=[v for _, v in samples],
            width=step * 0.94,
            color=color,
        )
        plot.add_layout(marker)
        plot.add_layout(clock)
        plot.js_on_event("tap", select)
        bokey_apply_theme_to_plot(plot, dark)
        plots.append(plot)
    script, div = components(column(*plots, sizing_mode="stretch_width"))
    return Div(Div(*totals, cls="flex flex-wrap gap-x-8 gap-y-1 mb-2"), NotStr(div), NotStr(script))


def WeatherTempAirHumidityForecast(
    predictions: pd.DataFrame, config: dict, date_time_tz: str, dark: bool
) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["weather"]["provider"]

    plot = create_figure(
        x_axis_type="datetime",
        title=tr("Air Temperature and Humidity Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Temperature [°C]"),
        sizing_mode="stretch_width",
        height=400,
    )
    # Add secondary y-axis for humidity
    plot.extra_y_ranges["humidity"] = Range1d(start=-5, end=105)
    y2_axis = LinearAxis(y_range_name="humidity", axis_label=tr("Relative Humidity [%]"))
    y2_axis.axis_label_text_color = "green"
    plot.add_layout(y2_axis, "left")

    plot.line(
        "date_time",
        "weather_temp_air",
        source=source,
        legend_label=tr("Air Temperature"),
        color="blue",
    )
    plot.line(
        "date_time",
        "weather_relative_humidity",
        source=source,
        legend_label=tr("Relative Humidity [%]"),
        color="green",
        y_range_name="humidity",
    )
    plot.toolbar.autohide = True
    bokey_apply_theme_to_plot(plot, dark)

    return Bokeh(plot)


def WeatherIrradianceForecast(
    predictions: pd.DataFrame, config: dict, date_time_tz: str, dark: bool
) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["weather"]["provider"]

    plot = create_figure(
        x_axis_type="datetime",
        title=tr("Irradiance Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Irradiance [W/m2]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.line(
        "date_time",
        "weather_ghi",
        source=source,
        legend_label=tr("Global Horizontal Irradiance"),
        color="red",
    )
    plot.line(
        "date_time",
        "weather_dni",
        source=source,
        legend_label=tr("Direct Normal Irradiance"),
        color="green",
    )
    plot.line(
        "date_time",
        "weather_dhi",
        source=source,
        legend_label=tr("Diffuse Horizontal Irradiance"),
        color="blue",
    )
    plot.toolbar.autohide = True
    bokey_apply_theme_to_plot(plot, dark)

    return Bokeh(plot)


def LoadForecast(predictions: pd.DataFrame, config: dict, date_time_tz: str, dark: bool) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["load"]["provider"]
    if provider == "LoadAkkudoktorAdjusted":
        year_energy = config["load"]["loadakkudoktor"]["loadakkudoktor_year_energy_kwh"]
        provider = f"{provider}, {year_energy} kWh"

    plot = create_figure(
        title=tr("Load Prediction ({provider})", provider=provider),
        x_axis_type="datetime",
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Load [W]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.line(
        "date_time",
        "loadforecast_power_w",
        source=source,
        legend_label=tr("Load forecast value (adjusted by measurement)"),
        color="red",
    )
    if "loadakkudoktor_mean_power_w" in predictions:
        plot.line(
            "date_time",
            "loadakkudoktor_mean_power_w",
            source=source,
            legend_label=tr("Load mean value"),
            color="blue",
        )
    if "loadakkudoktor_std_power_w" in predictions:
        # Add secondary y-axis for stddev
        stddev_min = predictions["loadakkudoktor_std_power_w"].min()
        stddev_max = predictions["loadakkudoktor_std_power_w"].max()
        plot.extra_y_ranges["stddev"] = Range1d(start=stddev_min - 5, end=stddev_max + 5)
        y2_axis = LinearAxis(y_range_name="stddev", axis_label=tr("Load Standard Deviation [W]"))
        y2_axis.axis_label_text_color = "green"
        plot.add_layout(y2_axis, "left")

        plot.line(
            "date_time",
            "loadakkudoktor_std_power_w",
            source=source,
            legend_label=tr("Load standard deviation"),
            color="green",
            y_range_name="stddev",
        )
    plot.toolbar.autohide = True
    bokey_apply_theme_to_plot(plot, dark)

    return Bokeh(plot)


def Prediction(eos_host: str, eos_port: Union[str, int], data: Optional[dict] = None) -> FT:
    """Show today and tomorrow in the location's time zone."""
    server = f"http://{eos_host}:{eos_port}"
    dark = bool(data and data.get("dark") == "true")
    try:
        result = requests.get(
            f"{server}/v1/prediction/overview",
            params={"past_days": 1, "future_days": 1},
            timeout=10,
        )
        result.raise_for_status()
        overview = result.json()
    except requests.RequestException as err:
        return Error(
            tr("Can not retrieve predictions from {server}: {err}", server=server, err=err)
        )

    today = to_datetime(overview["today"] / 1000, in_timezone=overview["timezone"])
    choices = []
    panels = []
    for offset, title in enumerate((tr("Today"), tr("Tomorrow"))):
        day = today.add(days=offset)
        date_label = to_datetime(day, as_string="DD.MM.", in_timezone=overview["timezone"])
        choices.append(
            FormLabel(
                Input(
                    type="radio",
                    name="prediction-day",
                    value=str(offset),
                    checked=offset == 0,
                    onchange="document.querySelectorAll('[data-forecast-day]').forEach(p => p.hidden = p.dataset.forecastDay !== this.value)",
                ),
                f"{title} {date_label}",
                cls="inline-flex items-center gap-2 cursor-pointer py-2",
            )
        )
        panels.append(
            Div(_day(overview, day, dark), data_forecast_day=str(offset), hidden=offset == 1)
        )
    return Div(
        Div(
            *choices,
            P(overview["timezone"], cls="text-sm"),
            cls="flex flex-wrap items-center gap-x-4 mb-2",
        ),
        *panels,
        Details(
            Summary(tr("Weather and forecast details"), cls="cursor-pointer font-semibold py-3"),
            _details(server, dark),
        ),
        cls="min-w-0",
    )


def _details(server: str, dark: bool) -> FT:
    try:
        result = requests.get(f"{server}/v1/config", timeout=10)
        result.raise_for_status()
    except requests.exceptions.HTTPError as err:
        detail = result.json()["detail"]
        return P(
            tr(
                "Can not retrieve configuration from {server}: {err}, {detail}",
                server=server,
                err=err,
                detail=detail,
            ),
            cls="text-center",
        )
    except requests.exceptions.RequestException as err:
        return Error(
            tr("Can not retrieve configuration from {value0}: {value1}", value0=server, value1=err)
        )
    config = result.json()

    prediction_requests = [
        ("weather_relative_humidity", "mean", "linear"),
        ("weather_temp_air", "mean", "linear"),
        ("weather_ghi", "mean", "linear"),
        ("weather_dni", "mean", "linear"),
        ("weather_dhi", "mean", "linear"),
        ("loadforecast_power_w", "first", "ffill"),
        ("loadakkudoktor_std_power_w", "first", "ffill"),
        ("loadakkudoktor_mean_power_w", "first", "ffill"),
    ]

    series_list = []

    try:
        result = requests.get(f"{server}/v1/prediction/keys", timeout=10)
        result.raise_for_status()
        available_keys = set(result.json())

        for options in prediction_requests:
            key = options[0]
            if key == "loadforecast_power_w" and not available_keys.intersection(
                {"loadakkudoktor_std_power_w", "loadakkudoktor_mean_power_w"}
            ):
                continue
            if key not in available_keys:
                continue
            resample_method = options[1]
            fill_method = options[2]

            params = {
                "key": key,
                "interval": "15 minutes",
                "processing": "resampled",
                "resample_method": resample_method,
                "fill_method": fill_method,
            }

            result = requests.get(
                f"{server}/v1/prediction/series",
                params=params,
                timeout=10,
            )
            # The provider may have changed since the keys were retrieved.
            if result.status_code == 404:
                continue
            result.raise_for_status()

            series = PydanticDateTimeSeries(**result.json()).to_series().rename(key)
            if not series.dropna().empty:
                series_list.append(series)

    except requests.exceptions.HTTPError as err:
        detail = result.json()["detail"]
        return Error(
            tr(
                "Can not retrieve predictions from {server}: {err}, {detail}",
                server=server,
                err=err,
                detail=detail,
            )
        )
    except Exception as err:
        return Error(
            tr("Can not retrieve predictions from {server}: {err}", server=server, err=err)
        )

    if not series_list:
        return P(tr("No prediction data available."), cls="text-center")

    predictions = pd.concat(series_list, axis=1).reset_index()
    predictions = predictions.rename(columns={"index": "date_time"})

    # Remove time offset from UTC to get naive local time and make bokeh plot in local time
    date_time_tz = predictions["date_time"].dt.tz
    predictions["date_time"] = pd.to_datetime(predictions["date_time"]).dt.tz_localize(None)

    plots = []
    for forecast, required_keys in (
        (WeatherTempAirHumidityForecast, {"weather_temp_air", "weather_relative_humidity"}),
        (WeatherIrradianceForecast, {"weather_ghi", "weather_dni", "weather_dhi"}),
        (LoadForecast, {"loadforecast_power_w"}),
    ):
        if required_keys.issubset(predictions.columns):
            plots.append(forecast(predictions, config, date_time_tz, dark))

    if not plots:
        return P(tr("No prediction data available."), cls="text-center")
    return Grid(*plots, cols_max=2)
