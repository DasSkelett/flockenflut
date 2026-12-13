# Pixelpings: Conway's Game of Life

Malt eine laufende Game-of-Life-Simulation als IPv6-Pings auf
<https://pixelpings.ffmuc.net/>.

Ein Ping = ein Pixel. Die Zieladresse kodiert Position und Farbe:

```
2001:678:ed0:1225:X:Y:RRGG:BB00

X      x, 0..1919   (Dezimalziffern im Hex-Block: 960 -> "960", nicht "3c0")
Y      y, 0..1079   (ebenfalls dezimal)
RRGG   Rot/Gruen als Hex
BB00   Blau als Hex, letztes Byte reserviert (00)
```

Beispiel: `(960,540)` in `#dc0067` ->
`2001:678:ed0:1225:960:540:dc00:6700`

## Installieren

```sh
python3 -m venv venv
. venv/bin/activate
pip install -r requirements.txt
```

`numpy` ist die einzige Abhaengigkeit. Das Senden funktioniert ohne root
ueber unprivilegierte ICMPv6-Ping-Sockets; falls die fehlen, wird auf das
`ping`-Programm zurueckgegriffen.

## Benutzen

```sh
# Vorschau: simuliert nur, sendet nichts (Standard)
./pixelpings_life.py

# Standardmuster (Triad) zentriert malen
./pixelpings_life.py --send

# Eigenes Rechteck, z. B. 100x80 px an (400,200)
./pixelpings_life.py --send --x 400 --y 200 --width 100 --height 80

# Groessere Zellen (3x3 statt 2x2)
./pixelpings_life.py --send --cell 3

# 3x2-Pulsar-Garten (fuellt fast das ganze 100x80-Rechteck)
./pixelpings_life.py --send --pattern garden

# Tempo: eine Generation alle 5 s (Standard), z. B. alle 2 s oder max. Tempo
./pixelpings_life.py --send --interval 2
./pixelpings_life.py --send --interval 0

# Kleines Muster in grossem Rechteck: groessere Zellen statt leerem Rand
./pixelpings_life.py --send --pattern pentadecathlon \
    --x 858 --y 356 --width 120 --height 40 --cell 4

# Beliebiges Muster aus einer RLE- oder ASCII-Datei
./pixelpings_life.py --send --rle mein-muster.rle

# Lokale Quellen und ihre /64s anzeigen
./pixelpings_life.py --list-sources

# Quellen testen, ohne zu malen
./pixelpings_life.py --probe
```

## Muster

| Muster | Zellen | Lebendig | Periode | Aenderungen/Gen | ca. s senden* |
|---|---|---:|---:|---:|---:|
| `triad` (Standard) | 29x26 | 78 | 120 | 82 Zellen = 327 px | 1,8 |
| `pulsar` | 15x15 | 48 | 3 | 43 Zellen = 171 px | 0,9 |
| `pentadecathlon` | 16x9 | 12 | 15 | 22 Zellen = 90 px | 0,5 |
| `figure-eight` | 10x10 | 18 | 8 | 17 Zellen = 66 px | 0,4 |
| `kok-galaxy` | 13x13 | 28 | 8 | 39 Zellen = 156 px | 0,9 |
| `tumbler` | 9x7 | 16 | 14 | 10 Zellen = 41 px | 0,2 |
| `queen-bee-shuttle` | 22x7 | 26 | 30 | 18 Zellen = 71 px | 0,4 |
| `copperhead` | 10x14 | 28 | 400 † | 27 Zellen = 107 px | 0,6 |
| `weekender` | 18x13 | 36 | 140 † | 45 Zellen = 181 px | 1,0 |
| `gosper-gun` | 36x9 | 36 | 60 | 46 Zellen = 182 px | 1,0 |
| `garden` | 49x32 | 288 | 3 | 256 Zellen = 1024 px | 5,7 |
| `glider-fleet` | 43x35 | 125 | 160 | 100 Zellen = 400 px | 2,2 |
| `soup` | volle Flaeche | ~30 % | keine | anfangs sehr hoch | -- |

\* reine Sendezeit bei 100x80 px, 2x2-Zellen und zwei /64s mit je 90 px/s.
Das Standardtempo ist langsamer: **1 Generation alle 5 s** (`--interval`).
Die Zellgroesse ist der groesste Hebel: 2x2 ist am effizientesten, 3x3 kostet
2,25-mal so viele Pings pro geaenderter Zelle. Mit `--interval 0` sendet das
Skript so schnell wie das Rate-Limit erlaubt.

† Raumschiff auf dem Torus: die Periode haengt von der Feldhoehe ab (Werte
gelten fuer 100x80 px).

`triad` kombiniert Pulsar (3), Figure Eight (8) und Pentadecathlon (15) zu
einer gemeinsamen Periode von 120 Generationen. Das Muster ist dauerhaft
periodisch (kein Aussterben, keine Gleiter, die das Feld verlassen).

`kok-galaxy`, `tumbler` und `queen-bee-shuttle` sind einzelne Oszillatoren mit
deutlich sichtbarer Bewegung: die Galaxie dreht und atmet, der Tumbler rollt
ueber, die Queen Bee pendelt zwischen zwei Blocks hin und her. Zusammen
haetten sie die Periode kgV(8, 14, 30) = 840 Generationen -- bei 5 s/Gen
fast 70 Minuten pro Zyklus. Fuer ein gemeinsames Bild also eher
`--interval 2` oder nur zwei davon kombinieren.

`--settle N` (Standard 120) legt fest, wie viele Generationen vor dem Malen
simuliert werden, um die Ausdehnung eines Musters zu bestimmen. Fuer
Oszillatoren und kleine Kombinationen reichen 120; Methusalems wie der
R-Pentomino brauchen ueber 1000 Generationen, bis sie sich beruhigt haben.
Mit `--rle` und `--settle 1200` werden solche Muster also nutzbar. `0`
schaltet die Simulation fuer normale Presets und RLE ab und nimmt nur die
Startzellen. `copperhead` und `weekender` verwenden unabhaengig davon immer
10 bzw. 7 Generationen, um die Schiffshuelle zu bestimmen; `gosper-gun` und
`glider-fleet` verwenden keine Settling-Simulation.

`copperhead` (c/10) und `weekender` (2c/7) sind Raumschiffe. Sie schalten
automatisch `--wrap` ein, laufen also oben aus dem Feld und unten wieder
herein; dadurch sind sie dauerhaft periodisch. Die Periode haengt von der
Feldhoehe ab (im 100x80-Standardfeld 400 bzw. 140 Generationen, im
120x54-Feld 270 bzw. 189). Auf dem Torus brauchen sie mindestens eine freie
Zelle Rand, sonst stoesst der umgewickelte Kopf an das eigene Heck; das
Skript bricht dann mit einem Hinweis auf die passende Zellgroesse ab.

`gosper-gun` ist der klassische Gleitergeschuetz-Gun (p30). Er laeuft ohne
Torus: die abgeschossenen Gleiter verlassen das Rechteck und verschwinden.
Weil der Gleiterstrom im festen Abstand laeuft, wiederholt sich das Bild im
Rechteck trotzdem alle 60 Generationen (nach einer kurzen Anlaufphase).

## Rechteck, Hintergrund und Musterroesse

Das Rechteck wird standardmaessig **komplett** gemalt: erst der Hintergrund,
dann die lebendigen Zellen. Alte Kunst innerhalb des Rechtecks wird dabei
ueberschrieben (kostet einmalig `width*height` Pings). Mit `--no-clear` wird
nur das Muster gesetzt und der Rest bleibt stehen; dann sieht man aber nur
die Aenderungen der Simulation, nicht das ganze Feld.

Die Muster haben ihre natuerliche Groesse. Ein Pentadecathlon braucht z. B.
16x9 Zellen (inkl. der Funken, die er im Lauf beruehrt) - in einem 120x40-
Rechteck mit `--cell 2` sind das nur 32x18 px, der Rest bleibt Hintergrund.
Das Skript weist darauf hin und nennt die passende Zellgroesse:

```
Hinweis: Muster braucht 16x9 Zellen = 32x18 px im 120x40-Rechteck.
         Mit --cell 4 fuellt es das Rechteck (64x36 px).
```

`--cell` vergroessert die Pixel pro Life-Zelle und damit das Muster, ohne
die Simulation zu veraendern. Zellen im Raster zu vervielfachen waere falsch,
weil das die Life-Regeln veraendert.

Die Empfehlung ist immer die groesste ganze Zellgroesse, bei der die Huelle
des Musters (inkl. Funken) noch ins Rechteck passt; bei Raumschiffen bleibt
zusaetzlich eine Zelle Rand zum Umwickeln. Das Skript rechnet das beim Start
aus und gibt es aus. Fuer das 120x54-Rechteck ergibt sich:

| Muster | Huelle | `--cell` | Groesse |
|---|---|---:|---|
| `triad` | 29x26 | 2 | 58x52 px |
| `garden` | 49x32 | -- | passt nicht (64 px Hoehe noetig bei `--cell 2`) |
| `pulsar` | 15x15 | 3 | 45x45 px |
| `pentadecathlon` | 16x9 | 6 | 96x54 px |
| `figure-eight` | 10x10 | 5 | 50x50 px |
| `glider-fleet` | 43x19 | 2 | 86x38 px |
| `kok-galaxy` | 13x13 | 4 | 52x52 px |
| `tumbler` | 9x7 | 7 | 63x49 px |
| `queen-bee-shuttle` | 22x7 | 5 | 110x35 px |
| `copperhead` | 10x14 | 3 | 30x42 px |
| `weekender` | 18x13 | 3 | 54x39 px |
| `gosper-gun` | 36x9 | 3 | 108x27 px |
| `soup` | 60x27 | 2 | 120x54 px |

Die Huelle von `glider-fleet` haengt von der Feldgroesse ab (es werden nur
Gleiter gesetzt, die hineinpassen); die uebrigen Werte sind fest.

Vor dem Malen liest das Skript den aktuellen Canvas (Snapshot aus
`/api/events`) und sendet nur Pixel, deren Farbe noch nicht stimmt. Das gilt
fuer das Erstbild und fuer `--refresh N`. Beispiel:

```
Erstbild: 563 von 576 Pixeln stimmen bereits, 13 zu malen.
```

Mit `--no-check` wird nicht verglichen, dann wird alles neu gesendet. Der
Snapshot ist ein PNG (ca. 2,5 MB); das Dekodieren dauert etwa 1-2 s und
passiert nur beim Start und bei jedem Refresh. Ohne erreichbaren Snapshot
malt das Skript wie bisher alles.

## Rate-Limit und Fairness

Die Seite erlaubt **100 Pixel/s pro /64** mit einem **Burst von 500**.
Das Skript:

- spiegelt pro /64 einen eigenen Token-Bucket,
- sendet standardmaessig nur **95 %** davon (`--safety`, Standard 0,95),
- startet **ohne Burst-Guthaben** und sendet hoechstens 20 Pixel am Stueck
  (`--burst`, Standard 20): Ein grosser Schwall geht verloren, sobald das
  Budget eines /64 gerade nicht voll ist -- und das ist es praktisch nie,
  weil sich alle Programme auf dem Rechner ein /64 teilen,
- sendet pro Generation nur die **geaenderten** Zellen (kein Vollbild),
- wartet standardmaessig **5 s pro Generation** (`--interval`, 0 = max. Tempo),
- verteilt die Arbeit auf alle lokalen /64s.

Nach einem Vollbild (Erstbild, `--refresh`) prueft das Skript kurz nach, ob
wirklich alles angekommen ist, und sendet fehlende Pixel nach:

```
Erstbild: 706 px in 7.4 s (95.1 px/s, 12 nachgesendet)
```

Der Server verwirft naemlich still, was ueber das Budget geht; eine
Rueckmeldung gibt es nicht. Bleibt eine Quelle tot, geben die uebrigen ihre
Pixel mit ab (`--health-check SEC`, Standard 30, 0 = aus).

Bitte nicht mehrere Instanzen im selben /64 parallel laufen lassen: Die
teilen sich denselben Bucket und wuerden zusammen das Limit ueberschreiten.

Mit mehreren Interfaces bzw. mehreren Praefixen auf einem Interface
vervielfacht sich das Budget. Das Skript erkennt globale IPv6-Adressen aus
`/proc/net/if_inet6` (Fallback: `ip -6 addr`) und nimmt pro /64 eine
Adresse. Die Praefixlaenge der Adresse ist egal -- auch `/128`-Adressen auf
einem Server werden genutzt; fuer das Rate-Limit zaehlt immer das /64 der
Adresse. Link-Local-Adressen (`fe80::/10`) zaehlen nicht. Manuell:

```sh
./pixelpings_life.py --send --source 2001:db8:1:2::123 --source 2001:db8:3:4::123
./pixelpings_life.py --send --iface eth0 --iface wlan0
```

## Gut zu wissen

- Ohne `--send` wird nur simuliert und die Adressen angezeigt.
- Beim Start wird das ganze Rechteck mit Hintergrund + Muster gemalt
  (Standard, kostet `width*height` Pings) und ueberschreibt damit ggf.
  vorhandene Kunst. `--no-clear` malt nur die lebendigen Zellen.
- Die Generationszeile zeigt die durchschnittliche `px/s`-Rate ueber das
  ganze `--interval` und separat die benoetigte Arbeitszeit (Simulation,
  Senden und ggf. Refresh/Snapshot). Dauert die Arbeit laenger als das
  Intervall, wird diese laengere Zeit als Nenner genommen; bei
  `--interval 0` zaehlt die Arbeitszeit. Erstbild und Schlusszeile haben
  eigene Zeiten.
- `--refresh N` prueft alle N Generationen das ganze Rechteck gegen den
  aktuellen Canvas und malt nur abweichende Pixel nach; so werden fremde
  Pixel im Feld geheilt, ohne unnoetig Verkehr zu erzeugen. Das bleibt eine
  Generationszahl: bei `--interval 4` liegen Refreshes etwa 4*N Sekunden
  auseinander. Die Reparatur prueft einmal nach und sendet fehlende Pixel
  erneut; eine weitere Vollbild-Abfrage nur zur Bestaetigung wird ausgelassen.
  Snapshot-Abfrage und rate-limitiertes Nachsenden dauern weiterhin so lange,
  wie noetig.
- Der Standardplatz ist die Bildmitte. Die Leinwand ist oft voll; mit
  `--x`/`--y` ein freies Plaetzchen suchen.
- Die Seite antwortet auf Pings, das Skript wartet aber nicht auf Antworten
  (der Ping zaehlt beim Empfaenger, nicht die Antwort). `--probe` testet
  die Quellen mit einer absichtlich ungueltigen Pixeladresse und malt dabei
  nichts. Es probiert nacheinander den Ping-Socket, `ping -I <adresse>` und
  `ping -I <interface>` und nennt in der Ausgabe, was geantwortet hat; erst
  wenn alle drei scheitern, gilt eine Quelle als nicht erreichbar. Laesst
  sich eine Quelladresse nicht binden, wird die Quelle mit Warnung
  uebersprungen statt das Programm abzubrechen.
- Das Adressformat wurde gegen die Live-Leinwand getestet (ein Pixel
  gesetzt, im Event-Stream gesehen und wieder auf die Originalfarbe
  zurueckgesetzt).
