# Protocol validation

The dependency-free protocol client and restoration harness were validated against
a representative TFIAC unit over UDP port 7777.

Read-only discovery and direct status queries returned a consistent device
identity. The reversible validation recorded the initial controllable state,
confirmed each mutation from a fresh status query, and restored that state in a
`finally` block.

The validation covers HVAC mode, target temperature, fan mode, swing mode, and
Eco, Turbo, Display, Health, Anti-mildew, and Beep switches. The final query
matched the initial power, core controls, and option values.

Some firmware reports its previous state briefly after acknowledging a command.
The client therefore polls for confirmation within a bounded five-second window
instead of treating the first unchanged status response as a failure.

Outdoor-temperature telemetry is exposed exactly as reported by the device and is
not interpreted by the integration.
