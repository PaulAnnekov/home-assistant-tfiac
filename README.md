# TFIAC for Home Assistant

[![Tests](https://github.com/paulannekov/home-assistant-tfiac/actions/workflows/tests.yml/badge.svg)](https://github.com/paulannekov/home-assistant-tfiac/actions/workflows/tests.yml)
[![HACS validation](https://github.com/paulannekov/home-assistant-tfiac/actions/workflows/hacs.yml/badge.svg)](https://github.com/paulannekov/home-assistant-tfiac/actions/workflows/hacs.yml)

A local, dependency-free Home Assistant integration for Wi-Fi air conditioners
using the TFIAC UDP/XML protocol. One config entry automatically discovers and
manages multiple AC units.

## Requirements

- Home Assistant 2026.11.0 or newer.
- Home Assistant and the AC units must be reachable on the same IPv4 LAN.
- UDP port 7777 and IPv4 broadcast traffic must be allowed between them.

The integration is local-only. It uses no cloud service, account, credentials,
analytics, or external runtime dependency.

## Installation with HACS

Until this repository is included in the HACS default catalog:

1. Open HACS → Integrations.
2. Open the menu and select **Custom repositories**.
3. Add `https://github.com/paulannekov/home-assistant-tfiac` with category
   **Integration**.
4. Find **TFIAC**, install the latest release, and restart Home Assistant.
5. Open Settings → Devices & services → Add integration → **TFIAC**.
6. Confirm the discovered device list and create the **TFIAC network** entry.

Discovery scans every enabled IPv4 broadcast address. Newly found AC units are
added automatically. Identity comes from `DeviceName`, so DHCP address changes do
not change devices, entity IDs, or unique IDs.

## Entities

Each AC is represented as one Home Assistant device with:

- one climate entity with power, Heat/Auto/Dry/Fan/Cool modes, 61–88 °F target,
  Auto/Low/Medium/High fan, and Off/Horizontal/Vertical/Both swing;
- an outdoor-temperature sensor exposing the device-reported Fahrenheit value;
- a diagnostic error-code sensor preserving the firmware's raw code;
- capability-gated switches for Eco, Turbo, Display, Health, Anti-mildew, and
  Beep.

All commands are read back from the AC before Home Assistant updates cached state.
The tested firmware briefly reports its previous state after acknowledging a
command, so confirmation is polled within a bounded five-second window. Optional
entities are restored from persisted capability metadata when an AC is offline.

The outdoor-temperature field is exposed without interpretation. Some devices may
report implausible or changing values when no usable outdoor probe is present.

## Screenshots

Device page with climate controls, optional switches, diagnostics, and recent
activity:

![TFIAC device page](docs/screenshots/device-page.png)

Climate control:

![TFIAC climate control](docs/screenshots/climate-control.png)

## Troubleshooting

If no devices are found:

- confirm that Home Assistant can route to the AC's subnet;
- confirm UDP port 7777 is not blocked by host, container, VLAN, or Wi-Fi client
  isolation rules;
- verify IPv4 broadcast is available to the Home Assistant container—host
  networking is the simplest Docker setup;
- check that the AC answers a directed subnet broadcast or `255.255.255.255`;
- reserve the AC's DHCP address only for easier diagnostics; it is not required
  for identity stability.

Enable debug logging for `custom_components.tfiac` when reporting a problem. Do
not publish unrelated network data in an issue.

## Development

Use Python 3.14:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff format --check custom_components tests scripts
.venv/bin/ruff check custom_components tests scripts
.venv/bin/pytest --cov=custom_components.tfiac --cov-report=term-missing --cov-fail-under=95
```

The opt-in live harness supports read-only discovery/query and an explicit
exercise-and-restore mode; see [live validation](docs/live-validation.md).

## Attribution and license

The protocol work builds on Fredrik Erlandsson and Pablo Mellado's GPL-licensed
[`pytfiac`](https://github.com/fredrike/pytfiac) project. This successor replaces
its obsolete dependency chain with a standard-library asyncio implementation and
modern Home Assistant config-entry/entity architecture.

Copyright © 2026 Paul Annekov. Licensed under the GNU General Public License
version 3; see [LICENSE](LICENSE).
