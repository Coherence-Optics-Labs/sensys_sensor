# SENSYS FGM3D Magnetic Field Analyzer

Desktopová aplikace v Pythonu (PyQt6 + pyqtgraph) pro řízení, živou AC/DC vizualizaci, spektrální analýzu a záznam dat z 3osé magnetické fluxgate sondy **SENSYS FGM3D/100** připojené přes 24bitový převodník **SENSYS TDS/TDD**.

Součástí je vestavěný **virtuální senzor (`VIRTUAL`)**, který mluví autentickým protokolem SENSYS TDS — aplikaci tak lze plně testovat i bez připojeného hardwaru.

![AC Analyzer](docs/screenshots/ac_analyzer.png)

---

## Hlavní funkce

* **Spolehlivá komunikace s převodníkem SENSYS TDS/TDD:**
  * Ověřování `ACK` / `NACK` u každého příkazu a automatická obnova spojení (`RESET` sekvence dle manuálu TDS kap. 9.10 při neznámé rychlosti UART).
  * Validace NMEA-0183 XOR kontrolního součtu (`*CHK`) u všech datových vět `$PSEND`.
  * Dekódování hardwarových chybových rámců `$PSENE` (ztráta vzorků ADC, vlhkost, chyby napájení) a detekce ztracených vzorků podle hardwarového timestampu.
  * Volitelná vzorkovací frekvence **200 / 250 / 500 / 1000 Hz** s automatickým přepnutím odpovídající rychlosti UART (`230400` / `460800` / `921600` baud).
* **Tři přehledné záložky:**
  * **AC Analyzer:** živý časový průběh, průměrované FFT spektrum (s korekcí koherentního zisku Hannova okna), volba okna `512–4096`, interaktivní kurzor a živý výpis **Top 3 frekvenčních špiček**.
  * **DC Monitor:** velké digitální hodnoty `Bx, By, Bz, |B|` s přesným blokovým průměrováním na **10 Hz** (potlačuje 50 Hz síťové rušení), pomalý trend a varování **OVERRANGE** při překročení rozsahu FGM3D/100 (±1,0 G / ±100 µT).
  * **Log Viewer:** rychlé načítání velkých segmentovaných záznamů (`.bin`, `.csv`, `*_meta.json`), přepínač osy X (**Real Time (Clock)** / **Elapsed (s)**), spektrum **Welch ASD** i **FFT Amplitude** a zobrazení uložených poznámek.
* **Bezestrátové logování:**
  * Samostatné zapisovací vlákno na pozadí s vyprázdněním fronty při zastavení, periodickým `flush()`, automatickým dělením souborů (`_part_001`, …) a ochranou proti přepsání.
  * Průvodní soubor `*_meta.json` se vzorkovací frekvencí, časem startu/konce, modelem sondy a volitelnou poznámkou uživatele.
* **Jednotky a vzhled:**
  * Přepínání zobrazovaných jednotek v reálném čase: **`Gauss` / `mG` / `µG` / `µT` / `nT`** (data se ukládají vždy jednotně v `Gauss`).
  * Nezávislé nastavení barvy grafů (`Graph Theme: Dark / Light`) a motivu celého okna přes pravé tlačítko (`System (Fusion)` / `Dark` / `Light` / vlastní `.css`).

---

## Náhledy rozhraní

| DC Monitor | Log Viewer |
| :---: | :---: |
| ![DC Monitor](docs/screenshots/dc_monitor.png) | ![Log Viewer](docs/screenshots/log_viewer.png) |

---

## Rychlý start (ze zdrojového kódu)

Vyžaduje **Python 3.11+** (Windows).

```powershell
# 1. Vytvoření a aktivace virtuálního prostředí
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Instalace závislostí
pip install -r requirements.txt

# 3. Spuštění aplikace
python main.py
```

**Test bez připojené USB sondy:** ponech v poli `Port` vybraný **`VIRTUAL (FGM3D/100 Test)`** a klikni na **Connect**. Virtuální senzor generuje realistické zemské pole (~0,49 G) se síťovým rušením 50 Hz, 3. harmonickou 150 Hz a vibrací 17 Hz.

Pro samostatné spuštění prohlížeče záznamů:
```powershell
python tools/data_processor.py
```

---

## Sestavení `.exe` pro distribuci

Aplikaci lze zabalit do samostatného spustitelného programu pro Windows pomocí **PyInstaller** (uživatelé na cílových PC pak nepotřebují mít nainstalovaný Python):

```powershell
# Instalace PyInstaller (jednorázově do .venv)
pip install -r requirements-build.txt

# Sestavení distribuční složky (doporučeno: rychlý start, méně falešných hlášení antivirů)
.\build_exe.ps1

# Nebo sestavení jediného souboru SensysAnalyzer.exe
.\build_exe.ps1 -OneFile
```

Výsledek najdeš ve složce `dist/`:
* Výchozí režim (`-OneDir`): složka `dist\SensysAnalyzer\` (lze zazipovat a rozdat kolegům; spouští se `SensysAnalyzer.exe`).
* Režim `-OneFile`: jediný soubor `dist\SensysAnalyzer.exe`.

---

## Dokumentace

* **[Uživatelský manuál (CZ)](docs/USER_MANUAL.md)** — podrobný návod k zapojení, ovládání, formátům dat a řešení problémů.
* [Manuál převodníku SENSYS TDS/TDD (V1.02, EN)](docs/231222_Manual_TDS_V0102_EN.pdf)
* [Manuál magnetické sondy SENSYS FGM3D/100 (V2.01, EN)](docs/Manual_FGM3D100_v0201_EN.pdf)

---

## Struktura projektu

```text
sensys_sensor/
├── main.py                     # Hlavní vstupní bod aplikace
├── config.py                   # Centrální konfigurace (frekvence, baud rate, limity FGM3D/100, jednotky)
├── requirements.txt            # Runtime závislosti
├── requirements-build.txt      # Závislosti pro sestavení .exe (PyInstaller)
├── sensys_analyzer.spec        # Konfigurace PyInstalleru
├── build_exe.ps1               # Skript pro sestavení distribučního .exe
├── core/
│   ├── protocol.py             # NMEA $PSEND / $PSENE parser, XOR checksum, dekodér chybových bitů
│   ├── virtual_sensor.py       # Virtuální emulátor SENSYS TDS + FGM3D/100
│   ├── sensor_worker.py        # Čtecí QThread (ACK/NACK handshake, RESET obnova, časové zarovnání)
│   ├── signal_processing.py    # RingBuffer3D, blokové DC průměrování, FFT, Welch ASD, detekce špiček
│   └── data_logger.py          # Bezestrátový zápis .bin / .csv + metadata _meta.json
├── gui/
│   ├── main_window.py          # Hlavní okno, stavová diagnostika, nastavení a správa vláken
│   ├── tab_ac_analyzer.py      # Záložka AC Analyzer (časový průběh + FFT)
│   ├── tab_dc_monitor.py       # Záložka DC Monitor (číselné hodnoty + pomalý trend)
│   ├── plot_helpers.py         # Interaktivní zaměřovací kurzor (PlotCrosshair)
│   └── themes.py               # Přepínání Fusion palety (System / Dark / Light)
├── tools/
│   └── data_processor.py       # LogViewerWidget + rychlý vektorizovaný loader záznamů
├── docs/                       # Uživatelský manuál, screenshoty a PDF manuály výrobce
├── img/                        # Ikona aplikace (icon.ico)
└── tests/
    └── test_core.py            # Jednotkové a end-to-end integrační testy
```

---

## Automatické testy

```powershell
python -m unittest discover -s tests -v
```
