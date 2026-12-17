% SPDX-License-Identifier: Apache-2.0
(logging-page)=

# Logging

EOS automatically records important events and messages to help you understand what’s happening and
to troubleshoot problems.

## How Logging Works

- By default, logs are shown in your terminal (console).
- You can also save logs to a file for later review.
- Log files are rotated automatically to avoid becoming too large.

## Reviewing a failed energy-management run

When an unexpected exception aborts a run, look for `EMS diagnostic report` in the log.
The next value is the report ID. For API calls the same ID appears as `report_id` in the
500 response. Input rejections and errors that let the run continue do not create reports.

Open `ems-reports/<report_id>.json` under the EOS output directory, or use
`GET /v1/energy-management/reports/{report_id}` on your EOS server. Anyone with API access
and the ID can read the report. Add `?download=true` to save a copy.

The report contains the UTC time, software versions, operating system, failed stage,
exception type and selected run events. Optimization reports include the algorithm,
planning horizon and interval. For each forecast read, `forecast_slots` counts consecutive
usable intervals from the start of planning through the requested tail. A null value
means the read failed. An absent series was never reached.

EOS keeps the ten newest reports locally. It excludes raw log lines, exception messages,
credentials, location and forecast values. **Read the entire file before attaching it to
an issue.** EOS never uploads it automatically.

## Controlling Log Details

### 1. Command-Line Option

Set the amount of log detail shown on the console by using `--log-level` when starting EOS.

Example:

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        uv run python src/akkudoktoreos/server/eos.py --log-level DEBUG

  .. tab:: Linux

     .. code-block:: bash

        uv run python src/akkudoktoreos/server/eos.py --log-level DEBUG

```

Common levels:

- DEBUG (most detail)
- INFO (default)
- WARNING
- ERROR
- CRITICAL (least detail)

### 2. Configuration File

You can also set logging options in your EOS configuration file (EOS.config.json).

```Json
{
  "logging": {
    "console_level": "INFO",
    "file_level": "DEBUG"
  }
}
```

### 3. Environment Variable

You can also control the log level by setting the `EOS_LOGGING__CONSOLE_LEVEL` and the
`EOS_LOGGING__FILE_LEVEL` environment variables.

```bash
  EOS_LOGGING__CONSOLE_LEVEL="INFO"
  EOS_LOGGING__FILE_LEVEL="DEBUG"
```

## File Logging

If the `file_level` configuration is set, log records are written to a rotating log file. The log
file is in the data output directory and named `eos.log`. You may directly read the file or use
the `/v1/logging/log` endpoint to access the file log.

:::{admonition} Note
:class: note
The `/v1/logging/log` endpoint needs file logging to be enabled. Otherwise old or no logging
information is provided.
:::
