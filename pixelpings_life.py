#!/usr/bin/env python3
"""Conways Game of Life als IPv6-Ping-Kunst auf https://pixelpings.ffmuc.net/

Ein Ping = ein Pixel. Die Zieladresse kodiert x, y und Farbe:

    2001:678:ed0:1225:X:Y:RRGG:BB00

    X      x, 0..1919  -- als Dezimalziffern im Hex-Block ("960", nicht "3c0")
    Y      y, 0..1079  -- ebenfalls dezimal
    RRGG   Rot/Gruen als Hex
    BB00   Blau als Hex, letztes Byte bleibt 00

Beispiel: (960,540) in #dc0067  ->  2001:678:ed0:1225:960:540:dc00:6700

Das Skript simuliert Life in einem Rechteck (Standard 100x80 px) und sendet
pro Generation nur die Zellen, die sich aendern. Jede Zelle ist 2x2 Pixel
(groesser geht mit --cell). So bleibt der Verkehr weit unter dem Limit.

Die Seite erlaubt maximal 100 Pixel/s und einen Burst von 500 pro /64. Mit
mehreren lokalen IPv6-Adressen aus verschiedenen /64-Netzen (mehrere
Interfaces oder mehrere Praefixe auf einem Interface) vervielfacht sich das
Budget; das Skript erkennt sie automatisch und drosselt jede Quelle einzeln.
Bitte nicht mehrere Instanzen im selben /64 parallel laufen lassen -- die
teilen sich denselben Bucket. Standardmaessig sendet das Skript nur 95 % des
erlaubten Limits (mit --safety anpassbar).

Aufruf:
    ./pixelpings_life.py                          # nur Vorschau + Simulation
    ./pixelpings_life.py --send                   # Muster malen
    ./pixelpings_life.py --send --pattern garden  # 3x2 Pulsare
    ./pixelpings_life.py --send --rle mein.rle    # eigenes Muster
    ./pixelpings_life.py --list-sources           # lokale /64s anzeigen
    ./pixelpings_life.py --probe                  # Quellen testen (malt nicht)

Voraussetzungen: Python 3.9+, numpy. Fuer das Senden genuegt ein normaler
User (unprivilegierte ICMPv6-Ping-Sockets); sonst wird auf `ping` zurueck-
gegriffen.
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import math
import queue
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from dataclasses import dataclass

try:
    import numpy as np
except ImportError:  # pragma: no cover
    sys.exit(
        "Fehlendes Paket 'numpy'.\n"
        "  python3 -m venv .venv && . .venv/bin/activate\n"
        "  pip install -r requirements.txt"
    )

API = "https://pixelpings.ffmuc.net"
FALLBACK_PREFIX = "2001:678:ed0:1225"
FALLBACK_RATE = 100.0
FALLBACK_BURST = 500.0
# Der Server erlaubt 500 px Burst pro /64, aber ein so grosser Schwall geht
# verloren, sobald das Budget gerade nicht voll ist. Kleine Bursts reichen,
# um kurze Generationen sofort zu malen; alles andere wird gleichmaessig
# gesendet.
DEFAULT_BURST = 20.0
FALLBACK_W = 1920
FALLBACK_H = 1080
FALLBACK_BG = "0b1026"

# ---------------------------------------------------------------------------
# Muster (bewusst als ASCII, damit man sie direkt lesen und pruefen kann)
# ---------------------------------------------------------------------------

PULSAR = """\
..OOO...OOO..
.............
O....O.O....O
O....O.O....O
O....O.O....O
..OOO...OOO..
.............
..OOO...OOO..
O....O.O....O
O....O.O....O
O....O.O....O
.............
..OOO...OOO.."""

PENTADECATHLON = """\
..O....O..
OO.OOOO.OO
..O....O.."""

FIGURE_EIGHT = """\
OOO...
OOO...
OOO...
...OOO
...OOO
...OOO"""

GLIDER = """\
.O.
..O
OOO"""

# Kok's Galaxy: Periode 8, 28 Zellen, Ausdehnung 13x13 inkl. Funken.
KOK_GALAXY = """\
..O..O.O.
OO.O.OOO.
.O......O
OO.....O.
.........
.O.....OO
O......O.
.OOO.O.OO
.O.O..O.."""

# Tumbler: Periode 14, Ausdehnung 9x7.
TUMBLER = """\
.O.....O.
O.O...O.O
O..O.O..O
..O...O..
..OO.OO.."""

# Queen Bee Shuttle zwischen zwei Blocks: Periode 30, 22x7 Zellen.
QUEEN_BEE_SHUTTLE = """\
.........OO...........
.........O.O..........
....OO......O.........
OO.O..O..O..O.......OO
OO..OO......O.......OO
.........O.O..........
.........OO..........."""

# Copperhead: c/10-Raumschiff (8x12, 28 Zellen), laeuft nach oben.
COPPERHEAD = """\
.OO..OO.
...OO...
...OO...
O.O..O.O
O......O
........
O......O
.OO..OO.
..OOOO..
........
...OO...
...OO..."""

# Weekender: 2c/7-Raumschiff (16x11, 36 Zellen), laeuft nach oben.
WEEKENDER = """\
.O............O.
.O............O.
O.O..........O.O
.O............O.
.O............O.
..O...OOOO...O..
......OOOO......
..OOOO....OOOO..
................
....O......O....
.....OO..OO....."""

# Gosper Glider Gun: p30-Gun (36x9, 36 Zellen), schiesst Gleiter nach
# unten rechts. Die Gleiter verlassen das Rechteck und sterben am Rand.
GOSPER_GUN = """\
........................O...........
......................O.O...........
............OO......OO............OO
...........O...O....OO............OO
OO........O.....O...OO..............
OO........O...O.OO....O.O...........
..........O.....O.......O...........
...........O...O....................
............OO......................"""


def art_array(text: str) -> np.ndarray:
    """ASCII-Kunst ('O' oder '#') -> bool-Array."""
    rows = text.splitlines()
    width = max(len(r) for r in rows)
    grid = np.zeros((len(rows), width), dtype=bool)
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch in "O#*":
                grid[y, x] = True
    return grid


def paste(dst: np.ndarray, src: np.ndarray, ox: int, oy: int) -> None:
    h, w = src.shape
    if ox < 0 or oy < 0 or oy + h > dst.shape[0] or ox + w > dst.shape[1]:
        raise SystemExit(f"Fehler: Muster passt nicht an ({ox},{oy}) in "
                         f"{dst.shape[1]}x{dst.shape[0]} Zellen.")
    dst[oy:oy + h, ox:ox + w] |= src


def centered(shape: tuple[int, int], items: list[tuple[np.ndarray, int, int]],
             settle: int = 0) -> tuple[np.ndarray, int, int]:
    """Setzt Muster auf eine Scratch-Flaeche und zentriert den Zuschnitt.

    Mit settle=N > 0 werden vorher N Generationen simuliert; zentriert wird
    dann der gesamte Bereich, den die Oszillation je beruehrt (inkl. Funken),
    damit an den Raendern nichts abgeschnitten wird. Fuer Methusalems wie den
    R-Pentomino reichen die Standard-120 nicht -- dort --settle erhoehen.
    Liefert (Raster, Breite, Hoehe) des reservierten Bereichs in Zellen.
    """
    rows, cols = shape
    pad = 8
    ext_y = max((oy + art.shape[0] for art, ox, oy in items), default=0)
    ext_x = max((ox + art.shape[1] for art, ox, oy in items), default=0)
    scratch = np.zeros((max(rows, ext_y) + 2 * pad,
                        max(cols, ext_x) + 2 * pad), dtype=bool)
    for art, ox, oy in items:
        paste(scratch, art, ox + pad, oy + pad)
    area = scratch
    if settle > 0:
        life = Life(scratch, wrap=False)
        area = scratch.copy()
        for _ in range(settle):
            area |= life.step()
            ys, xs = np.nonzero(area)
            ey = int(ys.max() - ys.min() + 1)
            ex = int(xs.max() - xs.min() + 1)
            # Die Huelle waechst monoton: sobald sie das Raster sprengt,
            # kann sie nie wieder hineinpassen. Frueh abbrechen statt die
            # restlichen Generationen sinnlos zu simulieren.
            if ey > rows or ex > cols:
                raise SystemExit(
                    f"Fehler: Muster waechst in {settle} Generationen auf "
                    f"mindestens {ex}x{ey} Zellen; das Raster hat "
                    f"{cols}x{rows}. Mehr --width/--height, kleineres "
                    f"--cell oder kleineres --settle.")
    ys, xs = np.nonzero(area)
    if len(ys) == 0:
        return np.zeros(shape, dtype=bool), 0, 0
    y0, y1 = ys.min(), ys.max() + 1
    x0, x1 = xs.min(), xs.max() + 1
    ch, cw = int(y1 - y0), int(x1 - x0)
    if ch > rows or cw > cols:
        raise SystemExit(
            f"Fehler: Muster braucht {cw}x{ch} Zellen, das Raster ist aber nur "
            f"{cols}x{rows}. Mehr --width/--height oder kleineres --cell.")
    out = np.zeros(shape, dtype=bool)
    oy = (rows - ch) // 2
    ox = (cols - cw) // 2
    out[oy:oy + ch, ox:ox + cw] = scratch[y0:y1, x0:x1]
    return out, cw, ch


def build_preset(name: str, rows: int, cols: int, seed: int,
                 density: float, settle: int = 120
                 ) -> tuple[np.ndarray, bool, int, int]:
    """Liefert (Startraster, torus_noetig, Breite, Hoehe in Zellen)."""
    if name == "pulsar":
        grid, cw, ch = centered((rows, cols), [(art_array(PULSAR), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "pentadecathlon":
        grid, cw, ch = centered((rows, cols),
                                [(art_array(PENTADECATHLON), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "figure-eight":
        grid, cw, ch = centered((rows, cols), [(art_array(FIGURE_EIGHT), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "kok-galaxy":
        grid, cw, ch = centered((rows, cols), [(art_array(KOK_GALAXY), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "tumbler":
        grid, cw, ch = centered((rows, cols), [(art_array(TUMBLER), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "queen-bee-shuttle":
        grid, cw, ch = centered((rows, cols),
                                [(art_array(QUEEN_BEE_SHUTTLE), 0, 0)],
                                settle=settle)
        return grid, False, cw, ch
    if name == "copperhead":
        # Raumschiffe laufen weiter; zentriert wird die Huelle einer vollen
        # Periode (10 Gen, 1 Zelle nach oben), nicht nur der Startzustand.
        grid, cw, ch = centered((rows, cols), [(art_array(COPPERHEAD), 0, 0)],
                                settle=10)
        return grid, True, cw, ch
    if name == "weekender":
        grid, cw, ch = centered((rows, cols), [(art_array(WEEKENDER), 0, 0)],
                                settle=7)
        return grid, True, cw, ch
    if name == "gosper-gun":
        # Der Gun selbst ist p30; die Gleiter sollen aus dem Feld fliegen,
        # deshalb kein Torus und kein Settle (sonst zaehlen die Gleiter zur
        # Ausdehnung).
        grid, cw, ch = centered((rows, cols), [(art_array(GOSPER_GUN), 0, 0)],
                                settle=0)
        return grid, False, cw, ch
    if name == "garden":
        # 3x2 Pulsare; Pulsare brauchen 15x15 Zellen inkl. Funken, plus Luft.
        items = []
        for gy in range(2):
            for gx in range(3):
                items.append((art_array(PULSAR), gx * 17, gy * 17))
        grid, cw, ch = centered((rows, cols), items, settle=settle)
        return grid, False, cw, ch
    if name == "triad":
        # Pulsar (Periode 3), Figure Eight (8) und Pentadecathlon (15):
        # zusammen Periode kgV(3,8,15) = 120 Generationen.
        items = [
            (art_array(PULSAR), 2, 2),
            (art_array(FIGURE_EIGHT), 20, 4),
            (art_array(PENTADECATHLON), 2, 21),
        ]
        grid, cw, ch = centered((rows, cols), items, settle=settle)
        return grid, False, cw, ch
    if name == "glider-fleet":
        # Alle Gleiter in dieselbe Richtung, gleicher Abstand -> keine
        # Kollisionen, auch nicht auf dem Torus. Benoetigt --wrap.
        items = []
        for gy in range(0, 40, 8):
            for gx in range(0, 50, 10):
                # Eine freie Zelle zur Naht: ein Gleiter direkt an der Kante
                # wuerde auf dem Torus mit seinem Gegenueber kollidieren.
                if gx + 4 <= cols and gy + 4 <= rows:
                    items.append((art_array(GLIDER), gx, gy))
        grid, cw, ch = centered((rows, cols), items, settle=0)
        return grid, True, cw, ch
    if name == "soup":
        rng = np.random.default_rng(seed)
        return rng.random((rows, cols)) < density, False, cols, rows
    raise SystemExit(f"Unbekanntes Muster {name!r}.")


# ---------------------------------------------------------------------------
# RLE-Parser fuer --rle (Golly/LifeWiki-Format, B3/S23)
# ---------------------------------------------------------------------------

def parse_rle(text: str) -> np.ndarray:
    lines = [ln for ln in text.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    body_lines = lines
    for i, ln in enumerate(lines):
        if re.match(r"\s*x\s*=", ln):
            body_lines = lines[i + 1:]
            break
    body = re.sub(r"\s+", "", "".join(body_lines))
    cells: list[tuple[int, int]] = []
    x = y = 0
    num = ""
    for ch in body:
        if ch.isdigit():
            num += ch
        elif ch == "b":
            x += int(num or 1)
            num = ""
        elif ch == "o":
            n = int(num or 1)
            cells.extend((x + i, y) for i in range(n))
            x += n
            num = ""
        elif ch == "$":
            y += int(num or 1)
            x = 0
            num = ""
        elif ch == "!":
            break
        else:
            raise SystemExit(f"Fehler: unerwartetes Zeichen {ch!r} in RLE.")
    if not cells:
        raise SystemExit("Fehler: RLE-Muster ist leer.")
    max_x = max(cx for cx, _ in cells)
    max_y = max(cy for _, cy in cells)
    grid = np.zeros((max_y + 1, max_x + 1), dtype=bool)
    for cx, cy in cells:
        grid[cy, cx] = True
    return grid


def parse_ascii_pattern(text: str) -> np.ndarray:
    rows = [ln.rstrip("\n") for ln in text.splitlines()
            if ln.strip()]
    if not rows:
        raise SystemExit("Fehler: Musterdatei ist leer.")
    return art_array("\n".join(rows))


def load_pattern_file(path: str) -> np.ndarray:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise SystemExit(f"Fehler: kann {path!r} nicht lesen: {exc}") from exc
    # RLE auch ohne "x = ..."-Kopf erkennen: solche Dateien bestehen nur aus
    # Zaehlern, b/o/$, Zeilenumbruechen und !.
    if (re.search(r"^\s*x\s*=", text, re.MULTILINE)
            or re.fullmatch(r"[0-9bo$!\s]+", text)):
        return parse_rle(text)
    return parse_ascii_pattern(text)


# ---------------------------------------------------------------------------
# Canvas, Raster und Adressen
# ---------------------------------------------------------------------------

def prefix_from_cidr(cidr: str) -> str:
    """'2001:678:ed0:1225::/64' -> '2001:678:ed0:1225' (kompakt)."""
    net = cidr.split("/", 1)[0].strip()
    try:
        addr = ipaddress.IPv6Address(net)
    except ValueError as exc:
        raise SystemExit(f"Fehler: ungueltiges Praefix {cidr!r}.") from exc
    groups = addr.exploded.split(":")[:4]
    return ":".join(f"{int(g, 16):x}" for g in groups)


def pixel_addr(prefix: str, x: int, y: int, rgb: tuple[int, int, int]) -> str:
    """Baut die Zieladresse. x/y bewusst als Dezimalziffern, ungepolstert."""
    r, g, b = rgb
    return f"{prefix}:{x}:{y}:{r:02x}{g:02x}:{b:02x}00"


def parse_rgb(spec: str) -> tuple[int, int, int]:
    s = spec.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise SystemExit(f"Fehler: Farbe {spec!r} ist kein RRGGBB-Hexwert.")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


@dataclass
class Geometry:
    x: int
    y: int
    width: int
    height: int
    cell: int

    def __post_init__(self) -> None:
        if self.cell < 2:
            raise SystemExit("Fehler: --cell muss mindestens 2 sein "
                             "(sonst sind die Zellen nicht sichtbar).")
        self.cols = self.width // self.cell
        self.rows = self.height // self.cell
        if self.cols < 1 or self.rows < 1:
            raise SystemExit("Fehler: Rechteck ist kleiner als eine Zelle.")
        self.offx = self.x + (self.width - self.cols * self.cell) // 2
        self.offy = self.y + (self.height - self.rows * self.cell) // 2

    def pixels(self, col: int, row: int) -> list[tuple[int, int]]:
        x0 = self.offx + col * self.cell
        y0 = self.offy + row * self.cell
        return [(x0 + dx, y0 + dy)
                for dy in range(self.cell) for dx in range(self.cell)]


# ---------------------------------------------------------------------------
# Life-Simulation
# ---------------------------------------------------------------------------

class Life:
    def __init__(self, grid: np.ndarray, wrap: bool) -> None:
        self.grid = grid.astype(bool, copy=True)
        self.wrap = wrap

    def step(self) -> np.ndarray:
        g = self.grid
        if self.wrap:
            n = np.zeros_like(g, dtype=np.uint8)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx or dy:
                        n += np.roll(np.roll(g, dy, axis=0), dx, axis=1)
            new = (n == 3) | (g & (n == 2))
        else:
            p = np.pad(g.astype(np.uint8), 1)
            n = (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
                 + p[1:-1, :-2] + p[1:-1, 2:]
                 + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:])
            new = (n == 3) | (g & (n == 2))
        self.grid = new
        return new


# ---------------------------------------------------------------------------
# Lokale IPv6-Quellen finden
# ---------------------------------------------------------------------------

@dataclass
class Source:
    addr: str
    iface: str
    prefix: str
    deprecated: bool = False


def _sources_from_proc() -> list[Source]:
    found: list[Source] = []
    try:
        with open("/proc/net/if_inet6", "r", encoding="ascii") as fh:
            lines = fh.readlines()
    except OSError:
        return found
    for line in lines:
        parts = line.split()
        if len(parts) < 6:
            continue
        hexaddr, _idx, plen, scope, flags_s, ifname = parts[:6]
        # Nur globale Adressen (scope 00). Die Praefixlaenge ist egal: ein
        # Server hat oft /128-Adressen auf dem Interface, die trotzdem als
        # Quelle taugen. Fuer das Rate-Limit zaehlt ohnehin das /64.
        if scope != "00":
            continue
        flags = int(flags_s, 16)
        if flags & 0x08 or flags & 0x40:  # dadfailed / tentative
            continue
        try:
            addr = ipaddress.IPv6Address(int(hexaddr, 16))
        except ValueError:
            continue
        net = ipaddress.IPv6Network(f"{addr}/64", strict=False)
        found.append(Source(str(addr), ifname, prefix_from_cidr(str(net)),
                            deprecated=bool(flags & 0x20)))
    return found


def _sources_from_ip() -> list[Source]:
    if not shutil.which("ip"):
        return []
    try:
        out = subprocess.run(["ip", "-6", "-o", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found: list[Source] = []
    for line in out.splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+inet6\s+([0-9a-f:]+)/\d+", line)
        if not m:
            continue
        ifname, addr_s = m.group(1), m.group(2)
        addr = ipaddress.IPv6Address(addr_s)
        if addr.is_link_local:
            continue
        net = ipaddress.IPv6Network(f"{addr}/64", strict=False)
        found.append(Source(str(addr), ifname, prefix_from_cidr(str(net)),
                            deprecated=bool(re.search(r"\bdeprecated\b", line))))
    return found


def discover_sources(ifaces: list[str]) -> list[Source]:
    found = _sources_from_proc() or _sources_from_ip()
    if ifaces:
        wanted = set(ifaces)
        kept = [s for s in found if s.iface in wanted]
        if not kept and found:
            print("Hinweis: --iface " + ", ".join(sorted(wanted))
                  + " passt auf keine globale Adresse; gefunden wurden:")
            for s in found:
                print(f"  {s.addr:45s} {s.iface:10s} {s.prefix}")
            print("  (Interface-Namen pruefen: ip -6 addr)")
        found = kept
    # Ein Praefix reicht: pro /64 zaehlt genau ein Rate-Limit-Bucket.
    best: dict[str, Source] = {}
    for src in found:
        old = best.get(src.prefix)
        if old is None or (old.deprecated and not src.deprecated):
            best[src.prefix] = src
    return sorted(best.values(), key=lambda s: (s.deprecated, s.iface, s.addr))


# ---------------------------------------------------------------------------
# Sender: ein Token-Bucket pro /64, alle Quellen teilen sich die Arbeit
# ---------------------------------------------------------------------------

def bind_to_device(sock: socket.socket, iface: str) -> bool:
    """Bindet einen Socket ans Interface (Linux SO_BINDTODEVICE)."""
    if not iface or iface in ("?", ""):
        return False
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE,
                        iface.encode())
        return True
    except (OSError, AttributeError):
        return False


class Link:
    """Eine Quelle mit eigenem Rate-Limit."""

    def __init__(self, src: Source, prefix: str, rate: float, burst: float,
                 timeout: float) -> None:
        self.src = src
        self.prefix = prefix
        self.rate = rate
        self.burst = burst
        self.timeout = timeout
        # Bewusst ohne Startguthaben: das Server-Budget eines /64 teilen sich
        # alle Programme auf diesem Rechner (und alte Instanzen), wir wissen
        # also nicht, wie voll der Eimer dort gerade ist. Wer mit vollem Burst
        # startet, verliert still einen grossen Teil des ersten Bildes.
        self.tokens = 0.0
        self.last = time.monotonic()
        self.sent = 0
        self.healthy = True

    def _acquire(self) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.burst,
                              self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return
            time.sleep(min(0.05, max(0.001, (1.0 - self.tokens) / self.rate)))

    def close(self) -> None:
        pass

    def send(self, x: int, y: int, rgb: tuple[int, int, int]) -> None:
        raise NotImplementedError


class RawLink(Link):
    """Unprivilegierter ICMPv6-Ping-Socket (SOCK_DGRAM)."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM,
                                  socket.IPPROTO_ICMPV6)
        self.sock.bind((self.src.addr, 0))
        # Ohne Interface-Bindung entscheidet die Route, ueber welches
        # Interface das Paket geht -- bei mehreren Default-Routen kann das
        # die falsche sein, und die Quelladresse passt dann nicht mehr.
        self.dev_bound = bind_to_device(self.sock, self.src.iface)
        if not self.dev_bound and self.src.iface not in ("?", ""):
            print(f"Warnung: {self.src.iface} laesst sich nicht an den "
                  f"Socket binden (SO_BINDTODEVICE); Pings koennten ueber "
                  f"die falsche Route laufen.", flush=True)
        self.sock.setblocking(False)
        self.seq = 0
        self.since_drain = 0

    def _drain(self) -> None:
        try:
            while True:
                self.sock.recv(2048)
        except (BlockingIOError, OSError):
            pass

    def send(self, x: int, y: int, rgb: tuple[int, int, int]) -> None:
        self._acquire()
        self.seq = (self.seq + 1) & 0xFFFF
        pkt = (struct.pack("!BBHHH", 128, 0, 0, self.seq, self.seq)
               + b"pixelpings-life")
        dst = (pixel_addr(self.prefix, x, y, rgb), 0, 0, 0)
        deadline = time.monotonic() + 5.0
        while True:
            try:
                self.sock.sendto(pkt, dst)
                self.sent += 1
                self.since_drain += 1
                if self.since_drain >= 64:
                    self._drain()
                    self.since_drain = 0
                return
            except BlockingIOError:
                self._drain()
                time.sleep(0.002)
            except OSError as exc:
                # z. B. Netz kurz weg: nicht die ganze Kunst abbrechen.
                if exc.errno in (101, 113):  # ENETUNREACH, EHOSTUNREACH
                    if time.monotonic() >= deadline:
                        raise OSError(
                            f"Netz nicht erreichbar ({exc.strerror})"
                        ) from exc
                    time.sleep(0.05)
                    continue
                raise

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class PingLink(Link):
    """Fallback ohne Ping-Socket: ein `ping`-Prozess pro Pixel."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.binary = shutil.which("ping")
        if not self.binary:
            raise SystemExit("Fehler: weder ICMPv6-Socket noch 'ping' nutzbar.")

    def send(self, x: int, y: int, rgb: tuple[int, int, int]) -> None:
        self._acquire()
        addr = pixel_addr(self.prefix, x, y, rgb)
        cmd = [self.binary, "-6", "-c", "1", "-W",
               str(max(1, int(round(self.timeout)))), "-I", self.src.addr, addr]
        try:
            ok = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=self.timeout + 2).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        # Nur echte Antworten zaehlen: ein lokaler Fehler (z. B. falsches -I)
        # hat nichts gemalt und darf "sent" nicht hochzaehlen.
        if ok:
            self.sent += 1
            return
        raise OSError(f"ping fehlgeschlagen fuer {addr}")


def make_link(src: Source, prefix: str, rate: float, burst: float,
              timeout: float, no_raw: bool) -> Link:
    if not no_raw:
        try:
            return RawLink(src, prefix, rate, burst, timeout)
        except OSError:
            pass
    return PingLink(src, prefix, rate, burst, timeout)


class SenderPool:
    def __init__(self, links: list[Link]) -> None:
        self.links = links

    def send(self, pixels: list[tuple[int, int, tuple[int, int, int]]]
             ) -> tuple[int, float]:
        if not pixels:
            return 0, 0.0
        q: queue.Queue = queue.Queue()
        for item in pixels:
            q.put(item)
        results: list[int] = []
        errors: list[str] = []
        lock = threading.Lock()

        def worker(link: Link) -> None:
            n = 0
            fails = 0
            while True:
                # Tote Quelle: gar nicht erst Arbeit nehmen. Sonst landete
                # das Pixel hinter allen anderen wieder in der Queue und
                # ginge verloren, wenn die gesunden Links schon fertig sind.
                # Wenn alle als tot gelten, wird trotzdem gesendet (fail-open).
                if not link.healthy and any(o.healthy for o in self.links):
                    if q.empty():
                        break
                    time.sleep(0.05)
                    continue
                if not link.healthy:
                    link.healthy = True
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                try:
                    link.send(*item)
                    n += 1
                    fails = 0
                except Exception as exc:  # eine kaputte Quelle killt nicht alles
                    fails += 1
                    with lock:
                        if len(errors) < 3:
                            errors.append(f"{link.src.addr}: {exc}")
                    # Pixel nicht verschlucken: zurueck in die Queue, damit
                    # ein anderer Link es malt. Nach drei Fehlern gilt die
                    # Quelle als tot und nimmt keine neue Arbeit mehr an.
                    if any(o is not link and o.healthy for o in self.links):
                        if fails >= 3:
                            link.healthy = False
                        q.put(item)
            with lock:
                results.append(n)

        t0 = time.monotonic()
        threads = [threading.Thread(target=worker, args=(link,), daemon=True)
                   for link in self.links]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if errors:
            print("Warnung: Sender-Fehler: " + "; ".join(errors), flush=True)
        return sum(results), time.monotonic() - t0

    def close(self) -> None:
        for link in self.links:
            link.close()


class HealthMonitor(threading.Thread):
    """Prueft regelmaessig, ob eine Quelle noch antwortet.

    Ohne das nehmen tote Interfaces weiter ihren Anteil der Pixel an -- die
    Pakete verschwinden dann still, und das Bild bekommt Luecken. Ein paar
    Pings pro Minute pro Quelle sind dafuer voellig ausreichend.
    """

    def __init__(self, links: list[Link], prefix: str, timeout: float,
                 interval: float) -> None:
        super().__init__(daemon=True)
        self.links = links
        self.prefix = prefix
        self.timeout = timeout
        self.interval = interval
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.wait(self.interval):
            for link in self.links:
                if self._stop_event.is_set():
                    return
                ms, info = probe_source(link.src, self.prefix, self.timeout,
                                        tries=2)
                ok = ms is not None
                if ok == link.healthy:
                    continue
                link.healthy = ok
                if ok:
                    print(f"Quelle wieder erreichbar: {link.src.addr} "
                          f"({link.src.iface}) {ms:.1f} ms", flush=True)
                else:
                    print(f"Warnung: {link.src.addr} ({link.src.iface}) "
                          f"antwortet nicht mehr ({info}); ihre Pixel "
                          f"uebernehmen die anderen Quellen.", flush=True)


PROBE_SUFFIX = ":9999:9999:0000:0000"  # x/y ausserhalb -> wird nicht gemalt


def _probe_socket(src_addr: str, iface: str, dst: str, timeout: float,
                  tries: int) -> tuple[float | None, str]:
    """Unprivilegierter ICMPv6-Socket; misst die echte Antwortzeit."""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM,
                             socket.IPPROTO_ICMPV6)
        sock.bind((src_addr, 0))
        bound = bind_to_device(sock, iface)
        sock.settimeout(min(0.25, timeout))
        methode = "socket" + (f" + {iface}" if bound else "")
        fail = "socket: keine Antwort"
        for i in range(tries):
            pkt = (struct.pack("!BBHHH", 128, 0, 0, 0x5058 + i, 1)
                   + b"probe")
            t0 = time.monotonic()
            sock.sendto(pkt, (dst, 0, 0, 0))
            deadline = t0 + timeout
            while time.monotonic() < deadline:
                try:
                    data, _ = sock.recvfrom(2048)
                except socket.timeout:
                    break
                except OSError as exc:
                    return None, f"socket: {exc.strerror}"
                if data and data[0] == 129:
                    return (time.monotonic() - t0) * 1000.0, methode
        return None, fail
    except OSError as exc:
        return None, f"socket: {exc.strerror or exc}"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _probe_ping(source: str, dst: str, timeout: float
                ) -> tuple[float | None, str]:
    """System-ping mit -I (Adresse oder Interface)."""
    binary = shutil.which("ping")
    if not binary:
        return None, "ping nicht gefunden"
    try:
        t0 = time.monotonic()
        rc = subprocess.run(
            [binary, "-6", "-c", "1", "-W",
             str(max(1, int(round(timeout)))), "-I", source, dst],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=timeout + 2).returncode
        if rc == 0:
            return (time.monotonic() - t0) * 1000.0, f"ping -I {source}"
        return None, f"ping -I {source}: keine Antwort"
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"ping -I {source}: {exc}"


def probe_source(src: Source, prefix: str, timeout: float, tries: int = 3
                 ) -> tuple[float | None, str]:
    """Pingt eine absichtlich ungueltige Pixeladresse; malt also nichts.

    Liefert (ms, Methode) oder (None, Begruendung). Probiert zuerst den
    unprivilegierten Socket, dann das ping-Programm mit der Quelladresse und
    zuletzt mit dem Interface -- so wie man es auch von Hand testen wuerde.
    """
    dst_text = prefix + PROBE_SUFFIX
    ms, info = _probe_socket(src.addr, src.iface, dst_text, timeout, tries)
    if ms is not None:
        return ms, info
    reasons = [info]
    ms, info = _probe_ping(src.addr, dst_text, timeout)
    if ms is not None:
        return ms, info
    reasons.append(info)
    if src.iface and src.iface not in ("?", ""):
        ms, info = _probe_ping(src.iface, dst_text, timeout)
        if ms is not None:
            return ms, info + " (Quelladresse wird vom Kernel gewaehlt)"
        reasons.append(info)
    return None, "; ".join(reasons)


# ---------------------------------------------------------------------------
# Vorschau / Simulation
# ---------------------------------------------------------------------------

def ascii_frame(grid: np.ndarray) -> str:
    return "\n".join("".join("#" if v else "." for v in row) for row in grid)


def est_seconds(px: int, burst: float, n_links: int, rate: float) -> float:
    """Sendezeit inkl. der sofort verfuegbaren Bursts aller Quellen."""
    if rate <= 0 or n_links <= 0:
        return float("inf")
    return max(0.0, px - burst * n_links) / (rate * n_links)


def analyze(grid: np.ndarray, wrap: bool, gens: int) -> dict:
    """Simuliert ohne Netz und sammelt Aenderungen pro Generation."""
    life = Life(grid, wrap)
    seen = {zlib.crc32(life.grid.tobytes()): 0}
    diffs: list[int] = []
    prev = life.grid.copy()
    frames: list[np.ndarray] = [prev.copy()]
    frame_gens: list[int] = [0]
    period = None
    cycle_start = None
    for gen in range(1, gens + 1):
        nxt = life.step()
        diffs.append(int(np.count_nonzero(nxt != prev)))
        if len(frames) < 600:
            frames.append(nxt.copy())
            frame_gens.append(gen)
        else:
            frames[-1] = nxt.copy()
            frame_gens[-1] = gen
        prev = nxt
        key = zlib.crc32(nxt.tobytes())
        if key in seen and period is None:
            period = gen - seen[key]
            cycle_start = seen[key]
        seen[key] = gen
    return {"diffs": diffs, "frames": frames, "frame_gens": frame_gens,
            "period": period, "cycle_start": cycle_start,
            "alive": int(np.count_nonzero(grid))}


# ---------------------------------------------------------------------------
# Hauptprogramm
# ---------------------------------------------------------------------------

def fetch_config() -> dict:
    try:
        with urllib.request.urlopen(API + "/api/config", timeout=5) as resp:
            return json.load(resp)
    except Exception:
        return {}


def decode_png_rgb(png: bytes) -> np.ndarray:
    """Minimaler PNG-Decoder (8 Bit, RGB/RGBA, nicht interlaced)."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("kein PNG")
    w = h = bitdepth = colortype = interlace = None
    idat: list[bytes] = []
    pos = 8
    while pos < len(png):
        length = struct.unpack(">I", png[pos:pos + 4])[0]
        ctype = png[pos + 4:pos + 8]
        chunk = png[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            (w, h, bitdepth, colortype, _, _, interlace
             ) = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if bitdepth != 8 or colortype not in (2, 6) or interlace:
        raise ValueError("PNG-Format nicht unterstuetzt")
    bpp = 3 if colortype == 2 else 4
    stride = w * bpp
    raw = zlib.decompress(b"".join(idat))
    out = np.empty((h, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    pos = 0
    for y in range(h):
        ftype = raw[pos]
        pos += 1
        line = np.frombuffer(raw, dtype=np.uint8, count=stride, offset=pos)
        pos += stride
        if ftype == 0:
            cur = line
        elif ftype == 2:  # Up
            cur = (line.astype(np.uint16) + prev) & 0xFF
        elif ftype == 1:  # Sub
            cur = line.astype(np.uint16)
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 3:  # Average
            cur = line.astype(np.uint16)
            p = prev.astype(np.uint16)
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((int(left) + int(p[i])) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            cur = line.astype(np.uint16)
            p = prev.astype(np.uint16)
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = p[i]
                c = p[i - bpp] if i >= bpp else 0
                pp = int(a) + int(b) - int(c)
                pa = abs(pp - int(a))
                pb = abs(pp - int(b))
                pc = abs(pp - int(c))
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pred) & 0xFF
        else:
            raise ValueError(f"PNG-Filter {ftype} unbekannt")
        out[y] = cur.astype(np.uint8)
        prev = out[y]
    return out.reshape(h, w, bpp)[:, :, :3]


def fetch_canvas(timeout: float = 15.0) -> np.ndarray | None:
    """Holt den aktuellen Canvas als (h,w,3)-Array ueber den SSE-Snapshot."""
    req = urllib.request.Request(API + "/api/events",
                                 headers={"Accept": "text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            event = None
            for raw in resp:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("event:"):
                    event = line.split(":", 1)[1].strip()
                elif line.startswith("data:"):
                    data = line.split(":", 1)[1].strip()
                    if event == "snapshot" and data:
                        return decode_png_rgb(base64.b64decode(data))
    except Exception:
        return None
    return None


def only_needed(canvas: np.ndarray | None,
                pixels: list[tuple[int, int, tuple[int, int, int]]]
                ) -> list[tuple[int, int, tuple[int, int, int]]]:
    """Behaelt nur Pixel, deren Farbe auf dem Canvas noch nicht stimmt."""
    if canvas is None:
        return pixels
    height, width = canvas.shape[:2]
    out = []
    for x, y, rgb in pixels:
        if not (0 <= x < width and 0 <= y < height) \
                or tuple(int(v) for v in canvas[y, x]) != rgb:
            out.append((x, y, rgb))
    return out


def list_sources(sources: list[Source]) -> None:
    if not sources:
        print("Keine globalen IPv6-Adressen gefunden.")
        print("Tipp: --source 2001:... angeben oder IPv6 aktivieren.")
        return
    print(f"{'Adresse':45s} {'Interface':12s} /64")
    for s in sources:
        flag = "  (deprecated)" if s.deprecated else ""
        print(f"{s.addr:45s} {s.iface:12s} {s.prefix}{flag}")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Conways Game of Life als IPv6-Ping-Kunst "
                    "(pixelpings.ffmuc.net).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("--send", action="store_true",
                    help="wirklich Pings schicken (sonst nur Vorschau)")
    ap.add_argument("--pattern", default="triad",
                    choices=["triad", "garden", "pulsar", "pentadecathlon",
                             "figure-eight", "glider-fleet", "kok-galaxy",
                             "tumbler", "queen-bee-shuttle", "copperhead",
                             "weekender", "gosper-gun", "soup"],
                    help="eingebautes Muster")
    ap.add_argument("--settle", type=int, default=120, metavar="N",
                    help="Generationen simulieren, um die Ausdehnung eines "
                         "Musters zu bestimmen (0 = nur Startzellen; fuer "
                         "Methusalems wie R-Pentomino erhoehen). "
                         "Raumschiffe (copperhead, weekender) und "
                         "gosper-gun/glider-fleet haben feste Werte.")
    ap.add_argument("--rle", metavar="DATEI",
                    help="eigenes Muster aus RLE- oder ASCII-Datei")
    ap.add_argument("--seed", type=int, default=1,
                    help="Zufallsseed fuer --pattern soup")
    ap.add_argument("--density", type=float, default=0.30,
                    help="Startdichte fuer --pattern soup")
    ap.add_argument("--x", type=int, default=None,
                    help="linke Kante des Rechtecks (Default: zentriert)")
    ap.add_argument("--y", type=int, default=None,
                    help="obere Kante des Rechtecks (Default: zentriert)")
    ap.add_argument("--width", type=int, default=100,
                    help="Breite des Rechtecks in Pixeln")
    ap.add_argument("--height", type=int, default=80,
                    help="Hoehe des Rechtecks in Pixeln")
    ap.add_argument("--cell", type=int, default=2,
                    help="Kantengroesse einer Life-Zelle in Pixeln (>=2)")
    ap.add_argument("--color", default="dc0067", metavar="RRGGBB",
                    help="Farbe lebender Zellen")
    ap.add_argument("--bg", default=None, metavar="RRGGBB",
                    help="Hintergrundfarbe (Default: aus /api/config)")
    ap.add_argument("--wrap", action="store_true",
                    help="toroidal statt fester Rand")
    ap.add_argument("--clear", dest="clear", action="store_true",
                    default=True,
                    help="beim Start das ganze Rechteck mit --bg fuellen "
                         "(Standard; kostet width*height Pings)")
    ap.add_argument("--no-clear", dest="clear", action="store_false",
                    default=argparse.SUPPRESS,
                    help="beim Start nur lebendige Zellen malen (aeltere "
                         "Pixel im Rechteck bleiben stehen)")
    ap.add_argument("--refresh", type=int, default=0, metavar="N",
                    help="alle N Generationen das Rechteck gegen den Canvas "
                         "pruefen und nur abweichende Pixel malen "
                         "(0 = nie; heilt fremde Pixel im Feld)")
    ap.add_argument("--check", dest="check", action="store_true", default=True,
                    help="vor dem Malen den Canvas-Snapshot laden und nur "
                         "fehlende Pixel senden (Standard)")
    ap.add_argument("--no-check", dest="check", action="store_false",
                    default=argparse.SUPPRESS,
                    help="vor dem Malen nicht pruefen (alles neu senden)")
    ap.add_argument("--generations", type=int, default=None, metavar="N",
                    help="nach N Generationen aufhoeren (Default: Vorschau 130, "
                         "sonst unendlich)")
    ap.add_argument("--preview-every", type=int, default=10, metavar="N",
                    help="im Vorschau-Modus jedes N-te Bild zeigen")
    ap.add_argument("--interval", type=float, default=5.0, metavar="SEC",
                    help="Mindestabstand zwischen zwei Generationen in "
                         "Sekunden (0 = so schnell wie das Rate-Limit erlaubt)")
    ap.add_argument("--source", action="append", default=[], metavar="ADDR",
                    help="lokale IPv6-Quelle (mehrfach; sonst automatisch)")
    ap.add_argument("--iface", action="append", default=[], metavar="NAME",
                    help="nur Quellen dieses Interfaces nutzen (mehrfach)")
    ap.add_argument("--list-sources", action="store_true",
                    help="lokale Quellen anzeigen und beenden")
    ap.add_argument("--probe", action="store_true",
                    help="Quellen mit einer ungueltigen Pixeladresse testen "
                         "(malt nichts) und beenden")
    ap.add_argument("--no-verify", action="store_true",
                    help="Quellen vor dem Senden nicht testen")
    ap.add_argument("--no-raw", action="store_true",
                    help="immer das 'ping'-Programm statt Ping-Sockets nutzen")
    ap.add_argument("--rate", type=float, default=None,
                    help="Pixel/s pro /64 (wird auf das Serverlimit gedeckelt)")
    ap.add_argument("--burst", type=float, default=None,
                    help="so viele Pixel darf eine /64 sofort senden "
                         f"(Default {DEFAULT_BURST:g}; der Server erlaubt "
                         f"{FALLBACK_BURST:g}, groessere Schwaelle gehen "
                         "bei belegtem Budget verloren)")
    ap.add_argument("--safety", type=float, default=0.95,
                    help="Sicherheitsabstand zum Serverlimit")
    ap.add_argument("--timeout", type=float, default=1.0,
                    help="Ping-Timeout in Sekunden")
    ap.add_argument("--health-check", type=float, default=30.0, metavar="SEC",
                    help="alle SEC Sekunden pruefen, ob die Quellen noch "
                         "antworten (0 = aus); tote Quellen geben ihre Pixel "
                         "an die uebrigen ab")
    ap.add_argument("--prefix", default=None,
                    help="Ziel-Praefix (Default: aus /api/config)")
    args = ap.parse_args()

    for name in ("interval", "timeout", "health_check", "safety", "density"):
        if not math.isfinite(getattr(args, name)):
            raise SystemExit(f"Fehler: --{name.replace('_', '-')} muss "
                             "eine endliche Zahl sein.")
    for name in ("rate", "burst"):
        value = getattr(args, name)
        if value is not None and not math.isfinite(value):
            raise SystemExit(f"Fehler: --{name} muss eine endliche Zahl sein.")

    if not 0.0 < args.safety <= 1.0:
        raise SystemExit("Fehler: --safety muss in (0,1] liegen.")

    if not 0.0 <= args.density <= 1.0:
        raise SystemExit("Fehler: --density muss zwischen 0 und 1 liegen.")

    if args.interval < 0:
        raise SystemExit("Fehler: --interval darf nicht negativ sein.")

    if args.settle < 0:
        raise SystemExit("Fehler: --settle darf nicht negativ sein.")
    if args.timeout <= 0:
        raise SystemExit("Fehler: --timeout muss groesser als 0 sein.")
    if args.burst is not None and args.burst < 0:
        raise SystemExit("Fehler: --burst darf nicht negativ sein.")
    if args.rate is not None and args.rate <= 0:
        raise SystemExit("Fehler: --rate muss groesser als 0 sein.")
    if args.generations is not None and args.generations < 0:
        raise SystemExit("Fehler: --generations darf nicht negativ sein.")
    if args.refresh < 0:
        raise SystemExit("Fehler: --refresh darf nicht negativ sein.")
    if args.health_check < 0:
        raise SystemExit("Fehler: --health-check darf nicht negativ sein.")
    if args.width < 1 or args.height < 1:
        raise SystemExit("Fehler: --width/--height muessen mindestens 1 px "
                         "sein.")
    if args.preview_every < 1:
        raise SystemExit("Fehler: --preview-every muss mindestens 1 sein.")

    cfg = fetch_config()
    if cfg.get("fadeSeconds"):
        print("Warnung: Die Seite hat Fading aktiv; das Muster verblasst "
              "ggf. zwischen den Generationen. --refresh N hilft.")
    if cfg.get("demo"):
        print("Hinweis: Die Seite meldet Demo-Modus; Pings malen evtl. nicht.")
    dest_prefix = (prefix_from_cidr(args.prefix) if args.prefix
                   else prefix_from_cidr(cfg["prefix"]) if cfg.get("prefix")
                   else FALLBACK_PREFIX)
    max_rate = float(cfg.get("rate") or FALLBACK_RATE)
    max_burst = float(cfg.get("burst") or FALLBACK_BURST)
    canvas_w = int(cfg.get("width") or FALLBACK_W)
    canvas_h = int(cfg.get("height") or FALLBACK_H)
    bg = parse_rgb(args.bg or ("#" + str(cfg.get("background")
                                   or FALLBACK_BG)))
    alive_rgb = parse_rgb(args.color)

    rate = max_rate if args.rate is None else args.rate
    burst = DEFAULT_BURST if args.burst is None else args.burst
    if rate <= 0:
        raise SystemExit("Fehler: --rate muss > 0 sein.")
    if rate > max_rate:
        print(f"Hinweis: {rate:g}/s > Serverlimit {max_rate:g}/s "
              f"-> auf {max_rate:g}/s gedeckelt.")
        rate = max_rate
    if burst > max_burst:
        print(f"Hinweis: Burst {burst:g} > Serverlimit {max_burst:g} "
              f"-> auf {max_burst:g} gedeckelt.")
        burst = max_burst
    rate *= args.safety
    burst *= args.safety
    burst = max(1.0, burst)

    # Quellen
    if args.source:
        sources = []
        seen_prefixes = set()
        for text in args.source:
            try:
                addr = ipaddress.IPv6Address(text)
            except ValueError as exc:
                raise SystemExit(f"Fehler: ungueltige Quelle {text!r}.")
            pfx = prefix_from_cidr(
                str(ipaddress.IPv6Network(f"{addr}/64", strict=False)))
            if pfx in seen_prefixes:
                print(f"Hinweis: {addr} liegt im schon genutzten /64 {pfx}; "
                      f"wird ignoriert (ein Bucket pro /64).")
                continue
            seen_prefixes.add(pfx)
            sources.append(Source(str(addr), "?", pfx))
    else:
        sources = discover_sources(args.iface)

    if args.list_sources:
        list_sources(sources)
        return 0

    if args.probe:
        if not sources:
            raise SystemExit("Keine Quellen zum Testen gefunden.")
        ok = 0
        for src in sources:
            ms, info = probe_source(src, dest_prefix, args.timeout)
            if ms is None:
                print(f"  {src.addr} ({src.iface}, {src.prefix}): "
                      f"keine Antwort -- {info}")
            else:
                ok += 1
                print(f"  {src.addr} ({src.iface}, {src.prefix}): "
                      f"Antwort in {ms:.1f} ms ({info})")
        print(f"{ok}/{len(sources)} Quellen erreichbar (nichts gemalt).")
        return 0 if ok else 2

    # Geometrie
    x0 = args.x if args.x is not None else (canvas_w - args.width) // 2
    y0 = args.y if args.y is not None else (canvas_h - args.height) // 2
    if x0 < 0 or y0 < 0 or x0 + args.width > canvas_w \
            or y0 + args.height > canvas_h:
        raise SystemExit(
            f"Fehler: Rechteck {args.width}x{args.height} an ({x0},{y0}) "
            f"passt nicht auf {canvas_w}x{canvas_h}.")
    geom = Geometry(x0, y0, args.width, args.height, args.cell)

    # Muster
    auto_wrap = False
    if args.rle:
        art = load_pattern_file(args.rle)
        grid, used_w, used_h = centered((geom.rows, geom.cols), [(art, 0, 0)],
                                        settle=args.settle)
        pattern_name = f"RLE {args.rle}"
    else:
        grid, auto_wrap, used_w, used_h = build_preset(
            args.pattern, geom.rows, geom.cols, args.seed, args.density,
            settle=args.settle)
        pattern_name = args.pattern
    wrap = args.wrap or auto_wrap
    if auto_wrap and not args.wrap:
        print(f"Hinweis: {pattern_name} nutzt automatisch --wrap (Torus).")
    # Raumschiffe brauchen auf dem Torus etwas Luft: sonst stoesst der
    # umgewickelte Kopf an das eigene Heck und das Muster zerfaellt.
    tight_ship = (not args.rle
                  and args.pattern in ("copperhead", "weekender"))
    if tight_ship and (geom.cols < used_w + 1 or geom.rows < used_h + 1):
        max_cell = max(2, min(geom.width // (used_w + 1),
                              geom.height // (used_h + 1)))
        raise SystemExit(
            f"Fehler: {pattern_name} braucht auf dem Torus mindestens eine "
            f"freie Zelle Rand: Huelle {used_w}x{used_h} Zellen, Raster "
            f"{geom.cols}x{geom.rows} (--cell {geom.cell}). "
            f"Nimm --cell {max_cell} oder ein groesseres Rechteck.")
    if used_w and used_h and (used_w * geom.cell < geom.width * 0.75
                              or used_h * geom.cell < geom.height * 0.75):
        # Zellen im Raster vergroessern waere falsch (aendert die Life-Regeln);
        # stattdessen groessere Pixel pro Zelle.
        fit_cell = min(geom.width // used_w, geom.height // used_h)
        if tight_ship:
            fit_cell = min(fit_cell, geom.width // (used_w + 1),
                           geom.height // (used_h + 1))
        hint = (f"Hinweis: Muster braucht {used_w}x{used_h} Zellen = "
                f"{used_w * geom.cell}x{used_h * geom.cell} px im "
                f"{geom.width}x{geom.height}-Rechteck.")
        if fit_cell > geom.cell:
            if tight_ship:
                hint += (f" Mit --cell {fit_cell} bleibt genug Rand zum "
                         f"Umwickeln ({used_w * fit_cell}x"
                         f"{used_h * fit_cell} px).")
            else:
                hint += (f" Mit --cell {fit_cell} fuellt es das Rechteck "
                         f"({used_w * fit_cell}x{used_h * fit_cell} px).")
        print(hint)

    gens_default = 130 if not args.send else 0
    gens = gens_default if args.generations is None else args.generations
    if not args.send and gens <= 0:
        gens = 130

    alive = int(np.count_nonzero(grid))
    if alive == 0:
        raise SystemExit("Fehler: Das Muster ist leer.")
    n_links = max(1, len(sources))
    total_rate = rate * n_links
    full_px = geom.width * geom.height
    # --clear malt das ganze Rechteck, also inklusive der lebendigen Pixel.
    initial_px = full_px if args.clear else alive * geom.cell * geom.cell

    print(f"Ziel:   {dest_prefix}:X:Y:RRGG:BB00   "
          f"({canvas_w}x{canvas_h}, Hintergrund #{bg[0]:02x}{bg[1]:02x}"
          f"{bg[2]:02x})")
    print(f"Rechteck: {geom.width}x{geom.height} px an ({geom.x},{geom.y}), "
          f"Zellen {geom.cols}x{geom.rows} à {geom.cell}x{geom.cell} px")
    print(f"Muster: {pattern_name}   lebendig: {alive} Zellen"
          + ("   toroidal" if wrap else ""))
    if sources:
        print(f"Quellen: {len(sources)} /64 -> {total_rate:.1f} px/s gesamt "
              f"(Burst {burst:g} pro /64)")
        for s in sources:
            print(f"  - {s.addr:45s} {s.iface:10s} {s.prefix}")
    else:
        print("Quellen: keine gefunden (Vorschau rechnet mit 1 /64).")

    if not args.send:
        result = analyze(grid, wrap, max(1, gens))
        diffs = result["diffs"]
        frames = result["frames"]
        frame_gens = result["frame_gens"]
        period = result["period"]
        avg = sum(diffs) / len(diffs) if diffs else 0.0
        print(f"Periode: "
              + (f"{period} Generationen" if period else "keine (<= "
                 f"{len(diffs)})"))
        print(f"Aenderungen: Ø {avg:.1f} Zellen/Gen = "
              f"Ø {avg * geom.cell * geom.cell:.0f} px/Gen")
        if total_rate > 0:
            print(f"Geschaetzt: Erstbild "
                  f"{est_seconds(initial_px, burst, n_links, rate):.1f} s, "
                  f"dann Ø {avg * geom.cell * geom.cell / total_rate:.2f} s/Gen")
        print(f"Erstbild: max. {initial_px} Pings"
              + (" (inkl. Hintergrund)" if args.clear else " (nur Zellen)")
              + ("; bereits passende Pixel werden uebersprungen"
                 if args.check else ""))
        print()

        show: list[int] = []
        start = result["cycle_start"] or 0
        if period and period <= 16 and start + period < len(frames):
            show = list(range(start, start + period + 1))
        else:
            step = max(1, args.preview_every)
            show = list(range(0, len(frames), step))
            if len(frames) - 1 not in show:
                show.append(len(frames) - 1)
        for idx in show:
            print(f"--- Generation {frame_gens[idx]} "
                  f"({int(np.count_nonzero(frames[idx]))} lebendig) ---")
            print(ascii_frame(frames[idx]))
            if idx != show[-1] and diffs and idx < len(diffs):
                print(f"    -> {diffs[idx]} Zellen aendern sich "
                      f"({diffs[idx] * geom.cell * geom.cell} px)")
            print()
        sample = np.argwhere(grid)
        if len(sample):
            for r, c in sample[:3]:
                px = geom.offx + int(c) * geom.cell
                py = geom.offy + int(r) * geom.cell
                print(f"  {pixel_addr(dest_prefix, px, py, alive_rgb)}  "
                      f"-> ({px},{py})")
        if args.clear:
            print(f"  {pixel_addr(dest_prefix, geom.offx, geom.offy, bg)}  "
                  f"-> Hintergrund")
        print("\nVorschau - nichts gesendet. Mit --send geht es los.")
        return 0

    # ---- Senden ----
    if not sources:
        print("Hinweis: globale IPv6-Adressen jeder Praefixlaenge (/64, /128, "
              "...) werden genutzt; nur Link-Local zaehlt nicht.")
        raise SystemExit("Keine IPv6-Quelle gefunden. Pruefe `ip -6 addr`, "
                         "nutze --source ADDR oder aktiviere IPv6.")

    if not args.no_verify:
        good = []
        for src in sources:
            ms, info = probe_source(src, dest_prefix, args.timeout)
            if ms is None:
                print(f"Warnung: {src.addr} ({src.iface}) antwortet nicht "
                      f"({info}); Quelle wird uebersprungen. Mit --no-verify "
                      f"trotzdem senden.")
            else:
                print(f"Quelle ok: {src.addr} ({src.iface}) {ms:.1f} ms "
                      f"({info})")
                good.append(src)
        if not good:
            raise SystemExit("Keine Quelle erreichbar. Bei reinem "
                             "IPv4-Internet oder gefilterten ICMP-Antworten: "
                             "--no-verify nutzen.")
        sources = good
        total_rate = rate * len(sources)

    links: list[Link] = []
    try:
        for src in sources:
            try:
                links.append(make_link(src, dest_prefix, rate, burst,
                                       args.timeout, args.no_raw))
            except OSError as exc:
                print(f"Warnung: Quelle {src.addr} ({src.iface}) laesst sich "
                      f"nicht nutzen: {exc}; wird uebersprungen.", flush=True)
    except SystemExit:
        for link in links:
            link.close()
        raise
    if not links:
        raise SystemExit("Keine Quelle nutzbar. Tipp: --probe zeigt Details, "
                         "--source ADDR waehlt eine andere Adresse.")
    total_rate = rate * len(links)
    pool = SenderPool(links)
    monitor = HealthMonitor(links, dest_prefix, args.timeout,
                            args.health_check) if args.health_check > 0 else None
    if monitor:
        monitor.start()

    def cells_to_pixels(cells: list[tuple[int, int, bool]]
                        ) -> list[tuple[int, int, tuple[int, int, int]]]:
        random.shuffle(cells)
        out: list[tuple[int, int, tuple[int, int, int]]] = []
        for col, row, on in cells:
            rgb = alive_rgb if on else bg
            out.extend((px, py, rgb) for px, py in geom.pixels(col, row))
        return out

    def full_cells(g: np.ndarray) -> list[tuple[int, int, bool]]:
        return [(c, r, bool(g[r, c])) for r in range(geom.rows)
                for c in range(geom.cols)]

    def frame_pixels(g: np.ndarray) -> list[tuple[int, int, tuple[int, int, int]]]:
        """Alle Pixel des Rechtecks: Zellen plus unteilbare Randstreifen.

        Breite/Hoehe sind nicht immer durch --cell teilbar (z. B. 54 px bei
        cell 4). Die Reststreifen muessen trotzdem mit --bg gefuellt werden,
        sonst bleibt dort alte Kunst stehen.
        """
        pixels = cells_to_pixels(full_cells(g))
        x0, y0 = geom.offx, geom.offy
        x1, y1 = x0 + geom.cols * geom.cell, y0 + geom.rows * geom.cell
        for y in range(geom.y, geom.y + geom.height):
            for x in range(geom.x, geom.x + geom.width):
                if not (x0 <= x < x1 and y0 <= y < y1):
                    pixels.append((x, y, bg))
        return pixels

    def diff_cells(old: np.ndarray, new: np.ndarray
                   ) -> list[tuple[int, int, bool]]:
        return [(int(c), int(r), bool(new[r, c]))
                for r, c in np.argwhere(old != new)]

    life = Life(grid, wrap)
    displayed = np.zeros_like(grid)

    print(f"\nStarte mit {len(links)} Quelle(n), {total_rate:.1f} px/s, "
          f"1 Generation alle {args.interval:g} s. (Strg-C bricht ab)\n",
          flush=True)
    def paint(pixels: list[tuple[int, int, tuple[int, int, int]]],
              label: str, repair: bool = False,
              repair_rounds: int = 2) -> tuple[int, float, int]:
        """Sendet Pixel und ergaenzt, was der Server still verworfen hat.

        Was ueber das /64-Budget geht, verschwindet ohne Fehlermeldung. Nach
        einer Vollbemalung wird deshalb kurz nachgesehen und nur das
        nachgesendet, was noch fehlt.
        """
        sent, send_dt = pool.send(pixels)
        repaired = 0
        todo = pixels
        rounds = repair_rounds if repair and args.check and sent else 0
        for _ in range(rounds):
            # Die Snapshot-Abfrage gibt dem Server Zeit, das Paket zu
            # verarbeiten. Keine weitere feste Pause: jede Sekunde hier
            # wuerde auch die Life-Simulation anhalten.
            canvas = fetch_canvas()
            if canvas is None:
                break
            todo = only_needed(canvas, todo)
            if not todo:
                break
            extra, extra_dt = pool.send(todo)
            if not extra:
                break
            sent += extra
            send_dt += extra_dt
            repaired += extra
            print(f"{label}: {len(todo)} Pixel fehlten noch, nachgesendet.",
                  flush=True)
        # Nur die Sendezeit zurueckgeben; Snapshot-Pausen zaehlen nicht als
        # Pixeltempo, sonst waere die px/s-Anzeige immer zu niedrig.
        return sent, send_dt, repaired

    t_start = time.monotonic()
    total_px = 0
    gen = 0
    last_period = None
    seen: dict[int, int] = {}
    try:
        # Erstbild
        if args.clear:
            first = frame_pixels(grid)
        else:
            first = cells_to_pixels([(c, r, True) for r, c in
                                     np.argwhere(grid)])
        wanted = len(first)
        if args.check and first:
            canvas = fetch_canvas()
            if canvas is None:
                print("Hinweis: Canvas-Snapshot nicht lesbar; male alles.",
                      flush=True)
            else:
                first = only_needed(canvas, first)
                print(f"Erstbild: {wanted - len(first)} von {wanted} Pixeln "
                      f"stimmen bereits, {len(first)} zu malen.", flush=True)
        sent, dt, repaired = paint(first, "Erstbild", repair=True)
        total_px += sent
        displayed = grid.copy()
        if not sent:
            print("Erstbild: nichts zu tun.", flush=True)
        elif dt >= 0.5:
            print(f"Erstbild: {sent} px in {dt:.1f} s "
                  f"({sent / dt:.1f} px/s"
                  + (f", {repaired} nachgesendet" if repaired else "") + ")",
                  flush=True)
        else:
            # Kleine Bilder passen in den Burst und sind sofort fertig; eine
            # px/s-Zahl waere hier nur die Burst-Spitze, nicht das Dauerlimit.
            print(f"Erstbild: {sent} px (Burst, {dt:.2f} s)", flush=True)
        seen[zlib.crc32(grid.tobytes())] = 0

        while gens == 0 or gen < gens:
            gen_t0 = time.monotonic()
            gen += 1
            nxt = life.step()
            cells = diff_cells(displayed, nxt)
            if args.refresh and gen % args.refresh == 0:
                pixels = frame_pixels(nxt)
                label = "refresh"
                if args.check and pixels:
                    canvas = fetch_canvas()
                    if canvas is not None:
                        before = len(pixels)
                        pixels = only_needed(canvas, pixels)
                        label = f"refresh ({before - len(pixels)} ok)"
            else:
                pixels = cells_to_pixels(cells) if cells else []
                label = f"{len(cells):4d} Zellen"
            sent = 0
            if pixels:
                refresh = bool(args.refresh and gen % args.refresh == 0)
                sent, _send_dt, _repaired = paint(
                    pixels, f"Gen {gen}", repair=refresh,
                    # Nach einer Refresh-Reparatur nicht noch einmal den
                    # kompletten Canvas laden, nur um die Reparatur zu
                    # bestaetigen. Der naechste Refresh vergleicht erneut.
                    repair_rounds=1 if refresh else 2)
                total_px += sent
            else:
                label = "keine Aenderung"
            work_dt = max(time.monotonic() - gen_t0, 1e-9)
            # Durchschnitt ueber das volle Generationstempo: bei normalem
            # Betrieb das konfigurierte Intervall, bei Ueberlast die laengere
            # Arbeitszeit. Mit interval=0 zaehlt nur die Arbeitszeit.
            average_period = max(args.interval, work_dt)
            avg_rate = sent / average_period
            print(f"Gen {gen:5d}  {label:18s} {sent:5d} px  "
                  f"{avg_rate:5.1f} px/s (Durchschnitt) - "
                  f"benoetigte {work_dt:.2f}s", flush=True)
            displayed = nxt

            key = zlib.crc32(nxt.tobytes())
            if key in seen:
                period = gen - seen[key]
                if period > 0 and period != last_period:
                    print(f"          Periode erkannt: {period} Generationen")
                    last_period = period
            seen[key] = gen
            if len(seen) > 20000:
                seen.clear()
                seen[key] = gen

            rest = args.interval - (time.monotonic() - gen_t0)
            if rest > 0 and (gens == 0 or gen < gens):
                time.sleep(rest)
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
    finally:
        if monitor:
            monitor.stop()
            monitor.join(timeout=2.0)
        pool.close()

    dt_all = time.monotonic() - t_start
    print(f"\nFertig: {gen} Generationen, {total_px} Pings in {dt_all:.1f} s "
          f"({total_px / dt_all if dt_all else 0:.1f} px/s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
