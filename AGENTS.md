# Agent instructions

## Project

`pixelpings_life.py` simulates Conway's Game of Life and paints cells on
pixelpings.ffmuc.net using IPv6 echo requests. One request paints one pixel.
Read `DEVELOPMENT.md` before changing packet sending, rate limiting, canvas
repair, or source discovery; read `README.md` for user-facing behavior.

## Safety and networking

- Never send test traffic to the live service as part of routine tests.
- Preserve the per-/64 rate limit and default `--safety 0.95`; never infer
  that an echo response means a paint was accepted.
- Keep tests offline, deterministic, and runnable without root or `ping`.
- Do not run multiple live instances against the same /64. They share the
  same server-side budget.
- Never commit, push, or perform destructive git operations unless asked.

## Development

- Python comments and user-facing messages are in German; follow nearby style.
- `numpy` is the only runtime dependency. Prefer standard-library `unittest`
  for tests.
- Run `python3 -m unittest discover -s tests -v` and
  `python3 -m py_compile pixelpings_life.py` after relevant changes.
- Keep `README.md` and the preset geometry/cell-size table synchronized with
  actual simulation results.
