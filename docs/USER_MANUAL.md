# Uživatelský manuál — SENSYS FGM3D Magnetic Field Analyzer

Tento návod popisuje bezpečné zapojení sondy, obsluhu aplikace, ukládání a prohlížení dat i řešení nejčastějších potíží.

---

## 1. Připojení hardwaru a bezpečnostní zásady

Aplikace je určena pro 3osou magnetickou sondu **SENSYS FGM3D/100** připojenou přes 24bitový převodník **SENSYS TDS/TDD** a USB-RS232 převodník (např. FTDI).

> **Důležitá upozornění z manuálů výrobce:**
> * **Nikdy nepřipojujte ani neodpojujte sondu FGM3D od převodníku TDS pod napětím** (napájení TDS je 24–48 V DC).
> * **Měřicí rozsah FGM3D/100 je ±100 000 nT (±100 µT = ±1,0 Gauss).** Přesnost je garantována pouze uvnitř tohoto rozsahu; analogový výstup saturuje přibližně kolem ±1,4 G.
> * **Nepřibližujte sondu k silným magnetům.** Pole vyšší než 3× rozsah může mírně zmagnetovat prvky uvnitř sondy a vyžadovat rekalibraci u výrobce.
> * K uchycení sondy používejte pouze **nemagnetické šrouby** (plast, mosaz).
> * Pro nejpřesnější měření nechte sondu po zapnutí několik minut teplotně ustálit.

---

## 2. První spuštění a test bez hardwaru

1. Spusťte aplikaci (`SensysAnalyzer.exe` nebo `python main.py`).
2. V panelu **Connection Settings** vyberte port:
   * Pro reálnou sondu zvolte příslušný **COM port** (pokud jste USB připojili až po spuštění aplikace, klikněte na **Refresh**).
   * Pro vyzkoušení bez hardwaru zvolte **`VIRTUAL (FGM3D/100 Test)`**.
3. Vyberte požadovanou vzorkovací frekvenci (**Sample Rate**):
   * `200 Hz` / `250 Hz` (výchozí, 230 400 baud) — doporučeno pro běžné AC/DC měření a dlouhé záznamy.
   * `500 Hz` (460 800 baud) nebo `1000 Hz` (921 600 baud) — pro analýzu vyšších frekvencí až do 250 / 500 Hz (vyžaduje kvalitní USB-RS232 převodník).
4. Klikněte na **Connect**. Aplikace automaticky vyjedná komunikaci s převodníkem TDS, ověří příkazy (`ACK`) a spustí stream.

---

## 3. Ovládání horního panelu a vzhled

### Connection Settings
* **Port / Refresh:** seznam dostupných COM portů + vestavěný virtuální senzor.
* **Sample Rate:** vzorkovací frekvence převodníku (lze měnit pouze v odpojeném stavu).
* **Connect / Disconnect:** připojení a čisté ukončení streamu (při odpojení se nejprve bezpečně dokončí případné logování a uvolní se COM port).
* **Auto-connect:** po zaškrtnutí se aplikace při příštím startu automaticky připojí k naposledy použitému portu.

### Display Settings
* **Graph Theme (`Dark` / `Light`):** mění pozadí a kontrast křivek v grafech ve všech třech záložkách.
* **Units (`Gauss` / `mG` / `µG` / `µT` / `nT`):** okamžitě přepočítává všechny zobrazené hodnoty, osy, kurzory i limity. Přepočet:
  * `1 Gauss = 1 000 mG = 1 000 000 µG = 100 µT = 100 000 nT`.
  * *Poznámka:* data ukládaná do logů jsou vždy konzistentně v `Gauss`, aby přepnutí jednotek za běhu nerozhodilo záznam.
* **FFT Window (`512` / `1024` / `2048` / `4096`):** počet vzorků pro jeden výpočet FFT.
  * Menší okno = rychlejší reakce na změny, hrubší frekvenční krok `Δf`.
  * Větší okno = jemnější frekvenční rozlišení (`Δf = fs / N`), ale delší plnění bufferu.
* **FFT X-Range:** rychlé přiblížení frekvenční osy (`Full`, `Low 0–50 Hz`, `Mains 40–60 Hz`, `Mid`, `High`).

### Motiv celého okna (pravé tlačítko myši)
Kliknutím **pravým tlačítkem myši** do horní části okna otevřete nabídku motivů celého rozhraní:
* **UI Theme: System (Fusion)** — přebírá světlý/tmavý styl systému Windows.
* **UI Theme: Dark** — tmavý motiv celého rozhraní.
* **UI Theme: Light** — světlý motiv celého rozhraní.
* **Load Custom .css...** — načtení vlastního Qt stylesheetu (`.css` / `.qss`).

---

## 4. Popis záložek

### AC Analyzer
![AC Analyzer](screenshots/ac_analyzer.png)

* **Horní graf (Time-Domain):** zobrazuje poslední 2 sekundy plné vzorkovací frekvence pro osy `Bx`, `By`, `Bz` a celkovou indukci `B (Total)`.
* **Skrytí / zobrazení os:** jednotlivé křivky lze vypínat buď checkboxy pod grafem, nebo **přímo kliknutím na položku v legendě uvnitř grafu**.
* **Spodní graf (FFT):** logaritmické amplitudové spektrum vybrané osy (`FFT Source`) s exponenciálním vyhlazováním.
* **Kurzor a Top Peaks:** najetím myší do grafu se zobrazí zaměřovací kříž s přesnými souřadnicemi vlevo pod grafem. Pod FFT grafem jsou automaticky vypsány **Top 3 dominantní frekvenční špičky** v aktuálně zobrazeném rozsahu.

### DC Monitor
![DC Monitor](screenshots/dc_monitor.png)

* **Číselné ukazatele:** průměrovaná indukce `Bx, By, Bz, |B|` s frekvencí **10 Hz** (přesné blokové průměrování po 100 ms = 5 celých period 50 Hz sítě, čímž přirozeně potlačuje síťové rušení).
* **Indikace překročení rozsahu:** pokud některá osa překročí garantovaný rozsah FGM3D/100 (`±1,0 G` / `±100 µT`), hodnota i indikátor ve stavové liště se červeně zvýrazní.
* **Pomalý graf:** trend v nastavitelném časovém okně **10–300 s** (`Time Window`).

### Log Viewer
![Log Viewer](screenshots/log_viewer.png)

* **Open Log...:** otevře nahraný soubor (`.bin`, `.csv` nebo `*_meta.json`) a automaticky spojí všechny jeho segmenty (`_part_001`, `_part_002`, …).
* **Load Last Recording:** jedním kliknutím načte záznam, který jste právě dotočili.
* **Time Axis:**
  * `Real Time (Clock)` — osa X zobrazuje skutečný lokální čas (při oddálení i datum), ideální pro dlouhé záznamy.
  * `Elapsed (s)` — osa X zobrazuje sekundy od začátku záznamu.
* **Spectrum:** přepínání mezi vyhlazenou spektrální hustotou **Welch ASD** (`jednotka / √Hz`) a **FFT Amplitude**.
* **Notes:** pokud byla při nahrávání vyplněna poznámka, zobrazí se kurzívou přímo nad horním grafem.

---

## 5. Záznam dat (Data Logging) a formáty souborů

V panelu **Data Logging**:
1. Nastavte **Base Name** a přes **Folder / Name...** vyberte cílovou složku (výchozí je `./data`).
2. Volitelně vyplňte **Notes** (např. poloha sondy, popis experimentu).
3. Nechte zaškrtnuté **Append timestamp** — k názvu se automaticky přidá datum a čas (`_YYYYMMDD_HHMMSS`), takže nikdy omylem nepřepíšete starší měření.
4. Zvolte režim:
   * **DC (`10 Hz, .csv`)** — textový CSV soubor (`Timestamp, Bx_Gauss, By_Gauss, Bz_Gauss, B_Total_Gauss`), rotuje po 500 000 řádcích.
   * **AC (`200–1000 Hz, .bin`)** — rychlý binární soubor, rotuje po 5 000 000 vzorcích (~200 MB).
5. Klikněte na **Start Logging**. Po kliknutí na **Stop Logging** aplikace bezpečně dopíše zbytek fronty na disk a uzavře soubory.

### Průvodní soubor `*_meta.json`
Ke každému záznamu se automaticky uloží malý čitelný JSON soubor obsahující skutečnou vzorkovací frekvenci, čas startu a konce, model sondy, port, seznam segmentů a vaši poznámku.

### Načtení `.bin` souboru ve vlastním Python skriptu
Binární záznam má jednoduchou little-endian strukturu `<Qdddd` (40 bajtů na vzorek: `uint64 timestamp_us`, `float64 Bx, By, Bz, B_total` v Gauss):

```python
import numpy as np

dtype = np.dtype([
    ("timestamp_us", "<u8"),
    ("Bx", "<f8"),
    ("By", "<f8"),
    ("Bz", "<f8"),
    ("B_total", "<f8"),
])
data = np.fromfile("data/sensys_data_20261204_140000_part_001.bin", dtype=dtype)
t_sec = (data["timestamp_us"] - data["timestamp_us"][0]) / 1e6
```

---

## 6. Stavová lišta a řešení potíží (Troubleshooting)

Ve spodní liště běží živá diagnostika spojení:

| Indikátor | Význam | Co dělat při problému |
| :--- | :--- | :--- |
| **`Rate: X / Y Hz`** | Skutečně přijaté vs. nastavené vzorky/s | Pokud je `X` výrazně nižší než `Y`, snižte `Sample Rate` (např. na `250 Hz`) nebo zkontrolujte USB-RS232 převodník. |
| **`Dropped: N`** | Počet ztracených vzorků (zjištěno z HW timestampu) | Zkontrolujte kabeláž, odpojte zbytečné USB huby, případně snižte rychlost z 1000 Hz na 500/250 Hz. |
| **`CRC Err: N`** | Počet rámců s chybným NMEA kontrolním součtem | Rušení na sériové lince nebo špatný kontakt/stínění RS232 kabelu. |
| **`Range: OK / OVERRANGE`** | Kontrola rozsahu FGM3D/100 (`±1,0 G`) | Sonda je příliš blízko silného magnetu/zdroje pole — oddalte ji. |
| **`HW: OK / HW ERR`** | Hardwarová chyba hlášená převodníkem (`$PSENE`) | Převodník hlásí poruchu (např. `Flood Sensor`, `Power Supply Error`, `ADC1 Data Loss`) — zkontrolujte napájení a stav TDS. |
| **`Log: ...`** | Počet zapsaných vzorků a číslo segmentu (`#1`) | Při chybě zápisu zkontrolujte volné místo a oprávnění v cílové složce. |

### Časté chyby připojení
* **`No response (ACK) from SENSYS TDS on COMx`:**
  * Zkontrolujte napájení TDS (24–48 V DC) a správný COM port ve Správci zařízení Windows.
  * Ověřte zapojení RS232 vodičů (`TX` ↔ `RX`, `GND`) podle manuálu TDS kap. 6.
  * Aplikace při selhání automaticky zkouší jak cílovou rychlost, tak `115200 baud` a oficiální `RESET` sekvenci.
* **Port nelze otevřít (`PermissionError` / `Access is denied`):**
  * COM port drží jiný program (např. TeraTerm, jiná instance aplikace). Zavřete jej a zkuste znovu.
