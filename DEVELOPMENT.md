# Development handoff

## Setup and checks

The project is intentionally small: `pixelpings_life.py` is the active tool,
`README.md` is its user guide, and `requirements.txt` lists its sole runtime
dependency (`numpy`). The local `venv/` is not portable and is ignored; create
a fresh environment on a new machine:

```sh
python3 -m venv venv
. venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m py_compile pixelpings_life.py
```

Tests must not contact the Pixelpings service. Use mocks for source discovery,
senders, probes, HTTP, and time-dependent behavior. A preview invocation is
also safe because it sends nothing:

```sh
./pixelpings_life.py --pattern copperhead --width 120 --height 54 --cell 3
```

## Important behavior and decisions

- A destination encodes one pixel as
  `2001:678:ed0:1225:X:Y:RRGG:BB00`; X and Y are decimal text, color is hex.
- Rate limit is **100 px/s per /64** and burst 500. The client uses safety
  0.95, starts with zero assumed burst credit, and defaults to a 20-pixel
  local send burst. Never increase traffic above the configured limit.
- Different source addresses in the same /64 share one budget. Global local
  IPv6 addresses are eligible even if configured as `/128`; link-local
  addresses are not.
- The server may silently discard excess paints while still answering ICMP
  probes. A probe proves reachability, not paint acceptance. Full-frame
  initial paints and refreshes can compare against the live snapshot and
  repair missing pixels; ordinary generations do not get that full repair.
- Default generation interval is 5 seconds. Per-generation work duration
  starts at the simulation step and ends after sending/refresh repair; it
  excludes the wait until the next interval. Per-generation average `px/s`
  uses the full configured interval (or the longer work duration if it
  overruns; with interval zero, work duration). Initial-paint and final-total
  rates have separate scopes.
- `--refresh N` is every N generations, not every N seconds; at interval I
  the refresh cadence is roughly N*I seconds. Repairs no longer insert an
  unconditional 1.5-second sleep. Scheduled refreshes do one post-send
  snapshot/repair pass but skip the extra full snapshot that would only
  confirm the repair; initial painting keeps up to two repair passes.
- `copperhead` and `weekender` auto-wrap and require at least one free cell at
  the torus seam. `gosper-gun` is non-wrapping; its emitted gliders leave the
  finite rectangle. `--settle` controls envelope simulation for ordinary
  presets and RLE; those ship/gun/fleet presets use fixed or zero settling.
- `--cell` scales rendered cell pixels, not the Life grid. Keep the 120x54
  recommendations in README aligned with the computed envelopes.

## Operational findings and limitations

- Bind sender and probe sockets to the selected device (`SO_BINDTODEVICE`);
  `IPV6_UNICAST_IF` was unreliable on the tested host.
- Discovery reads `/proc/net/if_inet6` first, with `ip -6 -o addr` as fallback.
  Exercise both parsing paths with mocks; sandbox netlink restrictions make
  host inspection unreliable.
- SSE `/api/events` snapshot delivery has been observed to stop after roughly
  30 seconds without reconnect. This is a known limitation; do not treat a
  failed snapshot as proof the canvas is empty.
- Ordinary generation sends are not independently verified. The simulation
  advances its believed `displayed` state after each generation; if a send
  fails locally or the server silently drops it, that pixel may not be retried
  until it changes again. `--refresh N` is the current recovery mechanism.
- If every available source fails, there is no healthy alternate to take over;
  errors are reported, but a generation may still be incomplete. Avoid
  claiming delivery solely from the local sent count.
- Long `--settle` runs for patterns with escaping debris use a finite scratch
  grid. Check the calculated envelope and preview for unusual/methuselah RLE;
  a general “settled active core vs. escaped debris” policy is not implemented.
- Live measurements can be contaminated by other clients painting the same
  canvas and by other local instances sharing a /64. Any live test should be
  brief, explicitly requested, and coordinated to avoid competing traffic.
- The committed unit tests cover Life/preset periods, addressing, geometry,
  source parsing, pattern parsing, and sender failover. Numeric validation,
  non-divisible clear/refresh strips, toroidal fleet seams, and monitor
  shutdown have been manually checked but do not yet have dedicated tests.
  Add or extend tests when touching these areas.
