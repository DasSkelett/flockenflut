#!/usr/bin/env python3
"""
Malt ein kleines Haus aus Schneeflocken auf https://christmas.ffmuc.net/

Eine Adresse = eine Flocke:

    2001:678:ed0:1224:ee:XX:YY:SF

    XX  x-Position, 00..ff  (links -> rechts)
    YY  y-Position, 00..ff  (oben  -> unten, ff liegt bei 92 % der Bildhöhe)
    S   Groesse, 0..f       (0 = winzig ... f = riesig)
    F   Form: 0-3 Pulverschnee, 4-7 Stern, 8-b Eiskristall,
        c-d Plaettchen, e roter Stern, f Tannengruen

Ohne --send wird nur gezeigt, was passieren wuerde. Mit --send werden die
Pings abgeschickt, gedrosselt auf die Fair-Use-Grenze der Seite
(standardmaessig 3 Flocken/s pro /64, kurzzeitig bis zu 10).

Beispiel:
    ./flocken_haus.py              # Vorschau
    ./flocken_haus.py --send       # Haus in den Schnee pingen
    ./flocken_haus.py --send --preset small
    ./flocken_haus.py --send --text 'FFMUC.' --color rot,gruen,eis
    ./flocken_haus.py --send --text 'FFMUC.' --descend
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass

API = "https://christmas.ffmuc.net"
FALLBACK_PREFIX = "2001:678:ed0:1224"
FALLBACK_RATE = 3.0
FALLBACK_BURST = 10

# Zeichen -> (Form-Nibble, Bedeutung). Die Groesse kommt aus --size.
PARTS = {
    "R": (0xE, "roter Stern"),
    "W": (0x1, "Pulverschnee"),
    "O": (0xC, "Plaettchen"),
    "D": (0xF, "Tannengruen"),
}

# Alle 16 Form-Nibbles und wie sie auf der Seite aussehen.
FORMS = {
    0x0: "Pulverschnee", 0x1: "Pulverschnee",
    0x2: "Pulverschnee", 0x3: "Pulverschnee",
    0x4: "Stern", 0x5: "Stern", 0x6: "Stern", 0x7: "Stern",
    0x8: "Eiskristall", 0x9: "Eiskristall",
    0xA: "Eiskristall", 0xB: "Eiskristall",
    0xC: "Plaettchen", 0xD: "Plaettchen",
    0xE: "roter Stern",
    0xF: "Tannengruen",
}

# Namen fuer --color -> Form-Nibble (Mehrzahl = links->rechts Verlauf).
COLOR_NAMES = {
    "rot": 0xE, "red": 0xE,
    "pulver": 0x1, "weiss": 0x1, "white": 0x1,
    "stern": 0x5, "star": 0x5,
    "eis": 0x9, "ice": 0x9,
    "platte": 0xC, "plate": 0xC,
    "tanne": 0xF, "gruen": 0xF, "green": 0xF,
}

# Winzige 3x5-Schrift fuer --text. '#' = Flocke, '.' = leer.
FONT = {
    "A": [".#.", "#.#", "###", "#.#", "#.#"],
    "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": [".##", "#..", "#..", "#..", ".##"],
    "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"],
    "F": ["###", "#..", "##.", "#..", "#.."],
    "G": [".##", "#..", "#.#", "#.#", ".##"],
    "H": ["#.#", "#.#", "###", "#.#", "#.#"],
    "I": ["###", ".#.", ".#.", ".#.", "###"],
    "J": ["..#", "..#", "..#", "#.#", ".#."],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"],
    "L": ["#..", "#..", "#..", "#..", "###"],
    "M": ["#.#", "###", "#.#", "#.#", "#.#"],
    "N": ["##.", "#.#", "#.#", "#.#", "#.#"],
    "O": [".#.", "#.#", "#.#", "#.#", ".#."],
    "P": ["##.", "#.#", "##.", "#..", "#.."],
    "Q": [".#.", "#.#", "#.#", "##.", ".##"],
    "R": ["##.", "#.#", "##.", "#.#", "#.#"],
    "S": [".##", "#..", ".#.", "..#", "##."],
    "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "U": ["#.#", "#.#", "#.#", "#.#", "###"],
    "V": ["#.#", "#.#", "#.#", "#.#", ".#."],
    "W": ["#.#", "#.#", "#.#", "###", "#.#"],
    "X": ["#.#", "#.#", ".#.", "#.#", "#.#"],
    "Y": ["#.#", "#.#", ".#.", ".#.", ".#."],
    "Z": ["###", "..#", ".#.", "#..", "###"],
    "<": ["..#", ".#.", "#..", ".#.", "..#"],
    ">": ["#..", ".#.", "..#", ".#.", "#.."],
    ".": ["...", "...", "...", "...", ".#."],
    "-": ["...", "...", "###", "...", "..."],
    "0": ["###", "#.#", "#.#", "#.#", "###"],
    "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["##.", "..#", ".#.", "#..", "###"],
    "3": ["##.", "..#", ".#.", "..#", "##."],
    "4": ["#.#", "#.#", "###", "..#", "..#"],
    "5": ["###", "#..", "##.", "..#", "##."],
    "6": [".##", "#..", "##.", "#.#", ".#."],
    "7": ["###", "..#", ".#.", ".#.", ".#."],
    "8": [".#.", "#.#", ".#.", "#.#", ".#."],
    "9": [".#.", "#.#", ".##", "..#", "##."],
}


# (step_x, step_y) sind Abstaende in Adress-Einheiten. Ein x-Schritt ist
# 1280/255 px, ein y-Schritt nur 720*0.92/255 px breit; so werden die
# Rasterpunkte auf dem Schirm ungefaehr quadratisch.
PRESETS = {
    # 5x5, 12 Flocken: 10 davon gehen als Burst sofort raus, die letzten
    # beiden nach 0,3/0,7 s. Damit steht das Haus (fast) gleichzeitig im Bild.
    "mini": """\
  R
 R R
R   R
W   W
WWDWW""",
    # 7x8, 44 Flocken
    "small": """\
   R
  RRR
 RRRRR
RRRRRRR
WOWWWOW
WOWWWOW
WWWDWWW
WWWDWWW""",
    # 9x10, 70 Flocken
    "big": """\
    R
   RRR
  RRRRR
 RRRRRRR
RRRRRRRRR
WOWWWWWOW
WOWWWWWOW
WWWWWDWWW
WWWWWDWWW
WWWWWDWWW""",
}

# Abstaende je Preset, damit alle Haeuser gut ins Bild passen.
PRESET_STEPS = {
    "mini": (12, 18),   # ~60 x 47 px
    "small": (10, 16),  # ~50 x 42 px
    "big": (9, 14),     # ~45 x 36 px
}

DEFAULT_PRESET = "mini"


@dataclass
class Flake:
    x: int
    y: int
    style: int
    glyph: str


def fetch_config() -> dict:
    """Holt Prefix und Fair-Use-Werte; bei Fehlern gelten die Defaults."""
    try:
        with urllib.request.urlopen(API + "/api/config", timeout=4) as r:
            return json.load(r)
    except Exception:
        return {}


def prefix_from_cidr(cidr: str) -> str:
    """'2001:678:ed0:1224::/64' -> '2001:678:ed0:1224'."""
    net = cidr.split("/", 1)[0].strip()
    if "::" in net:
        head, tail = net.split("::", 1)
        h = [g for g in head.split(":") if g]
        t = [g for g in tail.split(":") if g]
        groups = h + ["0"] * (8 - len(h) - len(t)) + t
    else:
        groups = net.split(":")
    return ":".join(groups[:4])


def address(prefix: str, x: int, y: int, style: int) -> str:
    return f"{prefix}:ee:{x:02x}:{y:02x}:{style:02x}"


def build_art(art: list[str], size: int, step_x: int, step_y: int,
              x_center: float, y_center: float) -> list[Flake]:
    cols = max(len(row) for row in art)
    art = [row.ljust(cols) for row in art]

    span_x = (cols - 1) * step_x
    span_y = (len(art) - 1) * step_y
    x0 = round(x_center - span_x / 2)
    y0 = round(y_center - span_y / 2)

    if x0 < 0 or x0 + span_x > 255:
        raise SystemExit(f"Fehler: x-Bereich {x0}..{x0 + span_x} passt nicht in 00..ff.")
    if y0 < 0 or y0 + span_y > 255:
        raise SystemExit(f"Fehler: y-Bereich {y0}..{y0 + span_y} passt nicht in 00..ff.")

    flakes: list[Flake] = []
    for row, line in enumerate(art):
        for col, glyph in enumerate(line):
            if glyph == " ":
                continue
            if glyph not in PARTS:
                raise SystemExit(f"Unbekanntes Zeichen {glyph!r} im Preset.")
            form, _ = PARTS[glyph]
            flakes.append(Flake(
                x=x0 + col * step_x,
                y=y0 + row * step_y,
                style=(size << 4) | form,
                glyph=glyph,
            ))
    return flakes


def build_house(preset: str, size: int, step_x: int, step_y: int,
                x_center: float, y_center: float) -> list[Flake]:
    return build_art(PRESETS[preset].splitlines(), size, step_x, step_y,
                     x_center, y_center)


def build_text(text: str, size: int, step_x: int, step_y: int,
               x_center: float, y_center: float
               ) -> tuple[list[list[Flake]], list[str], list[str]]:
    """Baut pro Buchstabe eine eigene Flockengruppe (fuer je einen Burst)."""
    glyphs: list[list[str] | None] = []
    for ch in text.upper():
        if ch == " ":
            glyphs.append(None)
        elif ch in FONT:
            glyphs.append(FONT[ch])
        else:
            raise SystemExit(f"Fehler: Zeichen {ch!r} fehlt in der Schrift "
                             f"(erlaubt: A-Z, 0-9, <, >, ., -, Leerzeichen).")

    width = sum((3 if g else 2) + 2 for g in glyphs) - 2
    span_x = (width - 1) * step_x
    span_y = 4 * step_y
    x0 = round(x_center - span_x / 2)
    y0 = round(y_center - span_y / 2)
    if x0 < 0 or x0 + span_x > 255:
        raise SystemExit(f"Fehler: x-Bereich {x0}..{x0 + span_x} passt nicht in 00..ff.")
    if y0 < 0 or y0 + span_y > 255:
        raise SystemExit(f"Fehler: y-Bereich {y0}..{y0 + span_y} passt nicht in 00..ff.")

    form, _ = PARTS["R"]
    groups: list[list[Flake]] = []
    labels: list[str] = []
    art = [[" "] * width for _ in range(5)]
    col = 0
    for ch, glyph in zip([c.upper() for c in text], glyphs):
        group: list[Flake] = []
        if glyph is not None:
            for r in range(5):
                for c in range(3):
                    if glyph[r][c] == "#":
                        art[r][col + c] = "#"
                        group.append(Flake(
                            x=x0 + (col + c) * step_x,
                            y=y0 + r * step_y,
                            style=(size << 4) | form,
                            glyph="R",
                        ))
            labels.append(ch)
        else:
            labels.append(" ")
        groups.append(group)
        col += (3 if glyph else 2) + 2
    return groups, labels, ["".join(row) for row in art]


def parse_colors(spec: str) -> list[int]:
    """'rot,gruen' oder 'e,f' -> Liste von Form-Nibbles (links->rechts)."""
    forms: list[int] = []
    for token in spec.replace(";", ",").split(","):
        token = token.strip().lower()
        if not token:
            continue
        if token in COLOR_NAMES:
            forms.append(COLOR_NAMES[token])
        elif len(token) == 1 and token in "0123456789abcdef":
            forms.append(int(token, 16))
        else:
            raise SystemExit(
                f"Fehler: unbekannte Farbe {token!r} "
                f"(erlaubt: {', '.join(sorted(COLOR_NAMES))} oder 0-f).")
    if not forms:
        raise SystemExit("Fehler: --color braucht mindestens eine Farbe.")
    return forms


def recolor(groups: list[list[Flake]], forms: list[int]) -> None:
    """Setzt die Form (Farbe) aller Flocken; mehrere Farben = Verlauf."""
    flakes = [f for group in groups for f in group]
    if not flakes:
        return
    x_min = min(f.x for f in flakes)
    x_max = max(f.x for f in flakes)
    span = x_max - x_min
    for f in flakes:
        if len(forms) == 1 or span == 0:
            form = forms[0]
        else:
            idx = round((f.x - x_min) / span * (len(forms) - 1))
            form = forms[idx]
        f.style = (f.style & 0xF0) | form


# Adress-y, ab dem das untere Viertel des Bildes beginnt: y=255 liegt bei
# 92 % der Hoehe (Site: (ev.y/255)*REF_H*0.92), also ist 75 % => y = 207.
BOTTOM_LIMIT = int(0.75 * 255 / 0.92)  # 207, knapp oberhalb des unteren Viertels
TOP_MARGIN = 2
REF_H = 720
Y_SPAN_PX = REF_H * 0.92  # y=255 landet bei 92 % der Hoehe


def fall_speed(size: int) -> float:
    """Fallgeschwindigkeit in Adress-y pro Sekunde (Mittelwert der Streuung)."""
    radius = 2 + size * 0.75
    px_per_s = 26 + 4.5 * radius
    return px_per_s / (Y_SPAN_PX / 255)


def group_send_starts(groups: list[list[Flake]], rate: float,
                      burst: float) -> list[float | None]:
    """Simuliert den Token-Bucket und liefert die Startzeit je Zeichengruppe."""
    tokens = float(burst)
    t = 0.0
    starts: list[float | None] = []
    for group in groups:
        if not group:
            starts.append(None)
            continue
        need = min(len(group), burst)
        if tokens < need:
            t += (need - tokens) / rate
            tokens = need
        starts.append(t)
        tokens -= need
        extra = len(group) - need
        if extra > 0:
            t += extra / rate
            tokens = 0.0
    return starts


def descend_groups(groups: list[list[Flake]], rate: float, burst: float,
                   size: int) -> float:
    """Versetzt Buchstaben so, dass sie nach dem Fall gleich hoch haengen.

    Frueh gesendete Zeichen ruecken nach oben, spaetere nach unten. Der
    Versatz richtet sich nach dem echten Sendeabstand (Token-Bucket) und der
    Fallgeschwindigkeit, nicht nach der Zeichenzahl: wenige Zeichen bleiben
    nah beieinander, viele nutzen die volle Hoehe. Oben wird bei Bedarf bis
    TOP_MARGIN ausgereizt, unten bleibt alles oberhalb des unteren Viertels.
    """
    order = [i for i, group in enumerate(groups) if group]
    n = len(order)
    if n < 2:
        return 0.0

    starts = group_send_starts(groups, rate, burst)
    t0 = starts[order[0]]
    fall = fall_speed(size)
    raw = {i: fall * (starts[i] - t0) for i in order}
    if max(raw.values()) <= 0:
        return 0.0

    def geometry(k: float) -> tuple[int, int]:
        lo = min(min(f.y for f in groups[i]) + k * raw[i] for i in order)
        hi = max(max(f.y for f in groups[i]) + k * raw[i] for i in order)
        return int(lo), int(hi)

    k = 1.0
    room = BOTTOM_LIMIT - TOP_MARGIN
    lo, hi = geometry(k)
    if hi - lo > room:
        # Zu viel Versatz fuer das Bild: gleichmaessig zusammendruecken.
        a, b = 0.0, 1.0
        for _ in range(40):
            m = (a + b) / 2
            ml, mh = geometry(m)
            if mh - ml <= room:
                a = m
            else:
                b = m
        k = a

    lo, _ = geometry(k)
    anchor = TOP_MARGIN - lo
    for i in order:
        gy_lo = min(f.y for f in groups[i])
        gy_hi = max(f.y for f in groups[i])
        dy = round(k * raw[i] + anchor)
        dy = max(dy, TOP_MARGIN - gy_lo)
        dy = min(dy, BOTTOM_LIMIT - gy_hi)
        for f in groups[i]:
            f.y += dy
    return k * fall * (starts[order[-1]] - t0) / (n - 1)


def estimate_seconds(groups: list[list[Flake]], rate: float, burst: float) -> float:
    """Sendezeit, wenn jeder Buchstabe seinen eigenen Burst bekommt."""
    tokens = burst
    total = 0.0
    for group in groups:
        need = min(len(group), burst)
        if tokens < need:
            total += (need - tokens) / rate
            tokens = need
        tokens -= need
        extra = len(group) - need
        if extra > 0:
            total += extra / rate
            tokens = 0.0
    return total


def describe(prefix: str, groups: list[list[Flake]], rate: float, burst: float,
             label: str) -> None:
    flakes = [f for group in groups for f in group]
    counts: dict[int, int] = {}
    for f in flakes:
        form = f.style & 0xF
        counts[form] = counts.get(form, 0) + 1
    print(label + ":")
    for form in sorted(counts):
        print(f"  {form:x} x {counts[form]:2d}  {FORMS.get(form, '?')}")
    send_time = estimate_seconds(groups, rate, burst)
    if len(groups) == 1:
        print(f"\n{len(flakes)} Flocken: die ersten {min(len(flakes), int(burst))} "
              f"sofort (Burst), danach {rate:g}/s "
              f"=> ca. {send_time:.1f} s Sendezeit.")
    else:
        print(f"\n{len(groups)} Zeichen, je ein eigener Burst "
              f"=> ca. {send_time:.1f} s insgesamt bei {rate:g}/s.")
    print("Erste Adresse:", address(prefix, flakes[0].x, flakes[0].y, flakes[0].style))
    print()


def ping_once(addr: str, timeout: int) -> bool:
    """Sendet genau einen ICMP-Ping. True = Antwort erhalten."""
    if shutil.which("ping"):
        cmd = ["ping", "-6", "-c", "1", "-W", str(timeout), "-q", addr]
    elif shutil.which("ping6"):
        cmd = ["ping6", "-c", "1", addr]
    else:
        raise SystemExit("Fehler: weder 'ping' noch 'ping6' gefunden.")
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,
                              timeout=timeout + 2).returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        return False


def _text_argv(argv: list[str]) -> list[str]:
    """Erlaubt --text '-FFMUC': formt das Argument zu --text=-FFMUC um."""
    fixed: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] == "--text" and i + 1 < len(argv):
            fixed.append("--text=" + argv[i + 1])
            i += 2
        else:
            fixed.append(argv[i])
            i += 1
    return fixed


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Malt ein Haus aus Schneeflocken (IPv6-Pings).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("--preset", choices=sorted(PRESETS), default=DEFAULT_PRESET,
                    help="Hausgroesse (ignoriert bei --text)")
    ap.add_argument("--text", metavar="WORT",
                    help="statt eines Hauses ein Wort malen (A-Z, 0-9, <, >, ., -), z. B. FFMUC")
    ap.add_argument("--descend", action="store_true",
                    help="Text-Buchstaben nach Sendeabstand versetzen "
                         "(frueh hoch, spaet tief), damit sie durch das "
                         "Fallen gleichzeitig auf gleicher Hoehe landen; "
                         "wenige Zeichen ruecken nur wenig auseinander")
    ap.add_argument("--color", metavar="FARBEN", default=None,
                    help="Farbe(n) fuer den Text/Haus, kommasepariert, "
                         "z. B. rot oder rot,gruen,eis (links->rechts Verlauf)")
    ap.add_argument("--send", action="store_true",
                    help="wirklich pingen (sonst nur Vorschau)")
    ap.add_argument("--size", type=lambda s: int(s, 16), default=0xF,
                    choices=range(0x10), metavar="0-f",
                    help="Flockengroesse (0 winzig ... f riesig)")
    ap.add_argument("--step-x", type=int, default=None, metavar="N",
                    help="Abstand der Rasterpunkte in x-Einheiten (Default je Preset)")
    ap.add_argument("--step-y", type=int, default=None, metavar="N",
                    help="Abstand der Rasterpunkte in y-Einheiten (Default je Preset)")
    ap.add_argument("--x-center", type=float, default=127.5, metavar="X",
                    help="Mitte des Hauses (0..255)")
    ap.add_argument("--y-center", type=float, default=120.0, metavar="Y",
                    help="Mitte des Hauses (0..255)")
    ap.add_argument("--rate", type=float, default=None,
                    help="Flocken pro Sekunde (wird auf die Server-Grenze gedeckelt)")
    ap.add_argument("--burst", type=int, default=None,
                    help="kurzzeitiger Burst (wird gedeckelt)")
    ap.add_argument("--timeout", type=int, default=2, metavar="S",
                    help="Ping-Timeout in Sekunden")
    ap.add_argument("--prefix", default=None,
                    help="Netz-Prefix (Default: aus /api/config)")
    args = ap.parse_args(_text_argv(sys.argv[1:]))

    cfg = fetch_config()
    prefix = args.prefix
    if not prefix:
        prefix = prefix_from_cidr(cfg["prefix"]) if cfg.get("prefix") else FALLBACK_PREFIX
    max_rate = float(cfg.get("rate") or 0) or FALLBACK_RATE
    max_burst = float(cfg.get("burst") or 0) or FALLBACK_BURST
    rate = max_rate if args.rate is None else args.rate
    burst = max_burst if args.burst is None else float(args.burst)
    if rate <= 0:
        raise SystemExit("Fehler: --rate muss > 0 sein.")
    if rate > max_rate:
        print(f"Hinweis: {rate:g}/s ist mehr als die Seite erlaubt "
              f"({max_rate:g}/s) — ich drossle auf {max_rate:g}/s.")
        rate = max_rate
    if burst > max_burst:
        print(f"Hinweis: Burst {burst:g} > erlaubt ({max_burst:g}) — gedeckelt.")
        burst = max_burst
    burst = max(1.0, burst)

    if args.text:
        step_x = 9 if args.step_x is None else args.step_x
        step_y = 15 if args.step_y is None else args.step_y
        groups, labels, text_art = build_text(
            args.text, args.size, step_x, step_y,
            args.x_center, args.y_center)
        label = f"Text {args.text.upper()}"
    else:
        step_x, step_y = PRESET_STEPS[args.preset]
        if args.step_x is not None:
            step_x = args.step_x
        if args.step_y is not None:
            step_y = args.step_y
        groups = [build_house(args.preset, args.size, step_x, step_y,
                              args.x_center, args.y_center)]
        labels = [args.preset]
        text_art = None
        label = "Haus"

    flakes = [f for group in groups for f in group]
    if args.descend:
        slope = descend_groups(groups, rate, burst, args.size)
        if slope:
            print(f"Absenkung: {slope:.1f} y-Einheiten pro Zeichen "
                  f"(oben ab {TOP_MARGIN}, unten max. {BOTTOM_LIMIT}).")
        elif args.text:
            print("Hinweis: --descend braucht mindestens zwei Zeichen "
                  "mit Flocken; nichts versetzt.")
    if args.color:
        recolor(groups, parse_colors(args.color))
    print(f"Netz: {prefix}::/64   {label} "
          f"({len(flakes)} Flocken)   Groesse: {args.size:x}")
    describe(prefix, groups, rate, burst, label)
    if text_art:
        for row in text_art:
            print("  " + row)
        print()

    if not args.send:
        print("Vorschau — nichts gesendet. Mit --send geht es los.")
        i = 0
        for group in groups:
            for f in group:
                i += 1
                print(f"  {i:2d}. {address(prefix, f.x, f.y, f.style)}  "
                      f"({f.glyph} {f.x:02x}:{f.y:02x})")
        return 0

    print(f"Sende {len(flakes)} Flocken ... (Strg-C bricht ab)\n")
    tokens = float(burst)
    last = time.monotonic()
    ok = 0
    sent = 0
    t_start = last

    def refill() -> None:
        nonlocal tokens, last
        now = time.monotonic()
        tokens = min(burst, tokens + (now - last) * rate)
        last = now

    try:
        for group, name in zip(groups, labels):
            if not group:
                continue
            # Warten, bis der Burst fuer den ganzen Buchstaben reicht:
            # so erscheint jedes Zeichen auf einmal statt als Rinnsal.
            need = min(len(group), burst)
            refill()
            if tokens < need:
                time.sleep((need - tokens) / rate)
                tokens = need
                last = time.monotonic()
            if len(groups) > 1:
                print(f"-- {name} ({len(group)} Flocken) --", flush=True)
            for f in group:
                refill()
                if tokens < 1.0:
                    time.sleep((1.0 - tokens) / rate)
                    tokens = 1.0
                    last = time.monotonic()
                tokens -= 1.0
                sent += 1

                addr = address(prefix, f.x, f.y, f.style)
                good = ping_once(addr, args.timeout)
                ok += good
                mark = "ok" if good else "??"
                print(f"  [{sent:2d}/{len(flakes)}] {addr}  {mark}  "
                      f"({f.glyph} {f.x:02x}:{f.y:02x})", flush=True)
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        return 130

    dt = time.monotonic() - t_start
    print(f"\nFertig: {len(flakes)} Pings in {dt:.1f} s "
          f"({ok} Antworten). Schau auf https://christmas.ffmuc.net/ "
          f"bzw. den Livestream.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
