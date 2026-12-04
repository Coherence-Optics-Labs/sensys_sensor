import os
import csv
import struct
import numpy as np
import matplotlib.pyplot as plt
import tkinter as tk
from tkinter import filedialog
import time
from datetime import datetime
from scipy import signal  # Nový import pro FFT (detrend)
import re  # Nový import pro hledání segmentovaných souborů

# --- Konfigurace ---
DATA_DIR = "data"  # Adresář, kde hledat soubory
# Formát pro binární soubor (musí odpovídat logging_thread.py)
# 'Qdddd' = 1x unsigned long long (8B) + 4x double (8B each) = 40 bajtů
BINARY_SAMPLE_FORMAT = 'Qdddd'
BINARY_SAMPLE_SIZE = struct.calcsize(BINARY_SAMPLE_FORMAT)


def load_csv_data(filepaths):
    """
    Načte data z CSV souboru (DC režim).
    *** UPRAVENO: Nyní přijímá seznam souborů a spojí je. ***
    """
    timestamps = []
    bx_data = []
    by_data = []
    bz_data = []
    b_total_data = []
    total_rows = 0

    try:
        for filepath in filepaths:
            print(f"Loading CSV segment: {os.path.basename(filepath)}...")
            with open(filepath, 'r', newline='', encoding='utf-8') as f:
                reader = csv.reader(f)
                header = next(reader)  # Přeskočit hlavičku v každém souboru

                if total_rows == 0:  # Vytisknout hlavičku jen poprvé
                    print(f"CSV Header: {header}")

                for row in reader:
                    try:
                        timestamps.append(float(row[0]))
                        bx_data.append(float(row[1]))
                        by_data.append(float(row[2]))
                        bz_data.append(float(row[3]))
                        b_total_data.append(float(row[4]))
                        total_rows += 1
                    except (ValueError, IndexError) as e:
                        print(f"Skipping invalid row in CSV: {row} - Error: {e}")
                        continue

        if not timestamps:
            print("No valid data found in CSV files.")
            return None

        # --- Zbytek funkce je stejný ---
        timestamps_np = np.array(timestamps)
        start_time_unix = timestamps_np[0]

        try:
            time_vector_dt = [datetime.fromtimestamp(ts) for ts in timestamps_np]
        except Exception as e:
            print(f"Error converting timestamps to datetime objects: {e}")
            print("Falling back to relative time.")
            time_vector_dt = timestamps_np - start_time_unix

        data = {
            'time': time_vector_dt,
            'Bx': np.array(bx_data),
            'By': np.array(by_data),
            'Bz': np.array(bz_data),
            'B_total': np.array(b_total_data),
            'sample_rate': 10.0,
            'start_time_unix': start_time_unix
        }
        return data

    except FileNotFoundError:
        print(f"Error: File not found - {filepaths[0]}")
        return None
    except Exception as e:
        print(f"Error reading CSV file: {e}")
        return None


def load_binary_data(filepaths):
    """
    Načte data z binárního souboru (AC režim).
    *** UPRAVENO: Nyní přijímá seznam souborů a spojí je. ***
    """
    timestamps_us = []
    bx_data = []
    by_data = []
    bz_data = []
    b_total_data = []

    try:
        # Projít všechny soubory v seznamu
        for filepath in filepaths:
            print(f"Loading binary segment: {os.path.basename(filepath)}...")
            with open(filepath, 'rb') as f:
                while True:
                    chunk = f.read(BINARY_SAMPLE_SIZE)
                    if not chunk:
                        break  # Konec souboru
                    if len(chunk) != BINARY_SAMPLE_SIZE:
                        print(f"Warning: Incomplete data chunk at the end of file ({len(chunk)} bytes).")
                        break

                    try:
                        unpacked_data = struct.unpack(BINARY_SAMPLE_FORMAT, chunk)
                        timestamps_us.append(unpacked_data[0])
                        bx_data.append(unpacked_data[1])
                        by_data.append(unpacked_data[2])
                        bz_data.append(unpacked_data[3])
                        b_total_data.append(unpacked_data[4])
                    except struct.error as e:
                        print(f"Error unpacking data chunk: {e}")
                        continue

        # --- Konec smyčky přes soubory ---

        if not timestamps_us:
            print("No valid data found in binary file(s).")
            return None

        # --- Zbytek funkce je stejný, zpracuje spojená data ---
        timestamps_us_np = np.array(timestamps_us)
        timestamps_sec_float = timestamps_us_np / 1_000_000.0

        try:
            time_datetime_objects = [datetime.fromtimestamp(ts) for ts in timestamps_sec_float]
            start_time_unix = timestamps_sec_float[0]
        except Exception as e:
            print(f"Error converting timestamps to datetime: {e}")
            print("Falling back to relative time.")
            timestamps_sec = timestamps_us_np / 1_000_000.0
            time_datetime_objects = timestamps_sec - timestamps_sec[0]
            start_time_unix = None

        start_time_sensor_us = timestamps_us_np[0]

        data = {
            'time': time_datetime_objects,
            'Bx': np.array(bx_data),
            'By': np.array(by_data),
            'Bz': np.array(bz_data),
            'B_total': np.array(b_total_data),
            'sample_rate': 250.0,
            'start_time_sensor_us': start_time_sensor_us,
            'start_time_unix': start_time_unix
        }
        return data

    except FileNotFoundError:
        print(f"Error: File not found - {filepaths[0]}")
        return None
    except Exception as e:
        print(f"Error reading binary file: {e}")
        return None


def plot_data(data, filename, start_time_str=None, ax=None):
    """
    Vykreslí načtená data (časová doména).
    *** UPRAVENO: Může kreslit do existující osy (ax). ***
    """
    if data is None:
        return

    # Pokud není poskytnuta osa, vytvořit vlastní okno
    if ax is None:
        fig, ax = plt.subplots(figsize=(15, 7))
        is_standalone = True
    else:
        fig = ax.figure  # Získat "figure" z "axes"
        is_standalone = False

    time_vec = data['time']
    bx = data['Bx']
    by = data['By']
    bz = data['Bz']

    is_datetime_axis = False
    if time_vec and isinstance(time_vec[0], datetime):
        is_datetime_axis = True

    ax.plot(time_vec, bx, label='Bx', color='red', linewidth=0.8)
    ax.plot(time_vec, by, label='By', color='green', linewidth=0.8)
    ax.plot(time_vec, bz, label='Bz', color='blue', linewidth=0.8)

    if is_datetime_axis:
        ax.set_xlabel("Date and Time")
        fig.autofmt_xdate()  # Upravit formát data na ose
    else:
        ax.set_xlabel("Time (s)")

    ax.set_ylabel("Magnetic Induction (Gauss)")

    title = f"Logged Sensor Data (Time Domain)\n{os.path.basename(filename)}"
    if start_time_str:
        title = f"{title}\nRecorded: {start_time_str}"
    ax.set_title(title)

    ax.legend()
    ax.grid(True)

    # Zobrazit graf jen pokud je samostatný
    if is_standalone:
        plt.tight_layout()
        plt.show()


def plot_fft2(data, filename, ax=None):
    """
    Vykreslí FFT (frekvenční spektrum) pro Bx, By, Bz.
    *** UPRAVENO: Používá Welchovu metodu pro vyhlazení. ***
    """
    if data is None:
        return

    if ax is None:
        fig, ax = plt.subplots(figsize=(15, 7))
        is_standalone = True
    else:
        is_standalone = False

    fs = data.get('sample_rate')
    if not fs or fs <= 0:
        print("Cannot calculate FFT: Invalid sample rate.")
        return

    print("Calculating FFT using Welch's method...")

    for (channel, color) in [('Bx', 'red'), ('By', 'green'), ('Bz', 'blue')]:
        signal_data = data.get(channel)
        if signal_data is None:
            print(f"Skipping FFT for channel {channel}: No data.")
            continue

        N = len(signal_data)
        if N < 2:
            print(f"Skipping FFT for channel {channel}: Not enough data.")
            continue

        # --- PŮVODNÍ KÓD ---
        # detrended_signal = signal.detrend(signal_data)
        # yf = np.fft.fft(detrended_signal)
        # xf = np.fft.fftfreq(N, 1 / fs)
        # positive_mask = (xf >= 0)
        # xf_positive = xf[positive_mask]
        # yf_magnitude = 2.0 / N * np.abs(yf[positive_mask])
        # ax.plot(xf_positive, yf_magnitude, label=f'FFT({channel})', color=color, linewidth=0.8)

        # --- NOVÝ KÓD S WELCH ---

        # Délka segmentu (ovlivňuje rozlišení vs. vyhlazení)
        # Zvolíme např. 4096 vzorků, ale ne více, než máme dat
        nperseg_val = min(N, 4096)

        # 'detrend='linear'' nahrazuje ruční volání signal.detrend()
        # 'window='hann'' aplikuje okénkování
        # 'scaling='density'' počítá Power Spectral Density (PSD) v jednotkách Gauss^2 / Hz
        xf, yf_psd = signal.welch(
            signal_data,
            fs=fs,
            window='hann',
            nperseg=nperseg_val,
            noverlap=nperseg_val // 2,  # Standardní 50% překryv
            detrend='linear',
            scaling='density'
        )

        # Převedeme PSD (Gauss^2/Hz) na Amplitudovou Spektrální Hustotu (ASD) v (Gauss / sqrt(Hz))
        # Je to čitelnější a standardní pro analýzu šumu.
        yf_asd = np.sqrt(yf_psd)

        ax.plot(xf, yf_asd, label=f'ASD({channel})', color=color, linewidth=1.0)
        # --- KONEC NOVÉHO KÓDU ---

    ax.set_title(f"Frequency Spectrum (Welch's Method)\n{os.path.basename(filename)}")
    ax.set_xlabel("Frequency (Hz)")
    # Změna popisku osy Y, protože jednotky jsou nyní jiné!
    ax.set_ylabel("Amplitude Spectral Density (Gauss / $\sqrt{Hz}$)")
    ax.set_yscale('log')
    ax.legend()
    ax.grid(True, which="both", ls="--")

    if is_standalone:
        plt.tight_layout()
        plt.show()


def plot_fft(data, filename, ax=None):
    """
    Vykreslí FFT (frekvenční spektrum) pro Bx, By, Bz.
    *** UPRAVENO: Může kreslit do existující osy (ax). ***
    """
    if data is None:
        return

    # Pokud není poskytnuta osa, vytvořit vlastní okno
    if ax is None:
        fig, ax = plt.subplots(figsize=(15, 7))
        is_standalone = True
    else:
        is_standalone = False

    fs = data.get('sample_rate')
    if not fs or fs <= 0:
        print("Cannot calculate FFT: Invalid sample rate.")
        return

    print("Calculating FFT...")

    for (channel, color) in [('Bx', 'red'), ('By', 'green'), ('Bz', 'blue')]:
        signal_data = data.get(channel)
        if signal_data is None:
            print(f"Skipping FFT for channel {channel}: No data.")
            continue

        N = len(signal_data)
        if N < 2:
            print(f"Skipping FFT for channel {channel}: Not enough data.")
            continue

        detrended_signal = signal.detrend(signal_data)
        yf = np.fft.fft(detrended_signal)
        xf = np.fft.fftfreq(N, 1 / fs)

        positive_mask = (xf >= 0)
        xf_positive = xf[positive_mask]
        yf_magnitude = 2.0 / N * np.abs(yf[positive_mask])

        ax.plot(xf_positive, yf_magnitude, label=f'FFT({channel})', color=color, linewidth=0.8)

    ax.set_title(f"Frequency Spectrum (FFT)\n{os.path.basename(filename)}")
    ax.set_xlabel("Frequency (Hz)")
    ax.set_ylabel("Amplitude (Gauss)")
    ax.set_yscale('log')
    ax.legend()
    ax.grid(True, which="both", ls="--")

    # Zobrazit graf jen pokud je samostatný
    if is_standalone:
        plt.tight_layout()
        plt.show()


def plot_ac_analysis(data, filename, start_time_str=None):
    """
    *** UPRAVENÁ FUNKCE ***
    Vykreslí DVA SAMOSTATNÉ grafy (časová doména + FFT) pro AC data.
    Každý graf ve svém vlastním okně (Figure).
    """
    print("Generating AC analysis plots (in separate windows)...")

    # 2. Vytvořit Figure 2 (FFT)
    # Stejný princip pro plot_fft
    fig2, ax2 = plt.subplots(figsize=(15, 7))
    plot_fft(data, filename, ax=ax2)
    # fig2.tight_layout() # Upravíme layout pro druhé okno

    # 1. Vytvořit Figure 1 (časová doména)
    # Tím, že vytvoříme figuru a osu zde a předáme 'ax',
    # funkce plot_data interně nastaví is_standalone=False a nezavolá plt.show()
    fig1, ax1 = plt.subplots(figsize=(15, 7))
    plot_data(data, filename, start_time_str, ax=ax1)
    # fig1.tight_layout() # Upravíme layout pro první okno

    # 3. Zobrazit VŠECHNA vytvořená okna najednou
    # Toto je blokující volání, které zobrazí vše, co je připraveno.
    plt.show()


def find_all_file_segments(filepath):
    """
    *** NOVÁ FUNKCE ***
    Najde všechny segmenty souboru. Pokud soubor není segmentovaný,
    vrátí seznam obsahující jen tento jeden soubor.

    Příklad:
    Vstup: "data/Log_AC_part_001.bin"
    Vrátí: ["data/Log_AC_part_001.bin", "data/Log_AC_part_002.bin", ...]
    """

    # Regulární výraz pro hledání "_part_NNN"
    match = re.search(r'^(.*?)_part_(\d+)(\.[^.]+)$', filepath)

    if not match:
        # Toto není segmentovaný soubor, vrátit jen ten
        print("File is not segmented. Loading as single file.")
        return [filepath]

    base_prefix = match.group(1)  # "data/Log_AC"
    extension = match.group(3)  # ".bin"

    files_to_load = []
    part_num = 1

    while True:
        # Sestavit název dalšího souboru
        current_file_path = f"{base_prefix}_part_{part_num:03d}{extension}"

        if os.path.exists(current_file_path):
            files_to_load.append(current_file_path)
            part_num += 1
        else:
            # Další soubor v sekvenci neexistuje, končíme
            break

    print(f"Found {len(files_to_load)} file segments.")
    return files_to_load


def main():
    """Hlavní funkce skriptu."""
    root = tk.Tk()
    root.withdraw()

    initial_dir = os.path.join(os.getcwd(), DATA_DIR)
    if not os.path.exists(initial_dir):
        initial_dir = os.getcwd()

    filepath = filedialog.askopenfilename(
        title="Select Log File (.csv or .bin) - (vyberte _part_001)",
        initialdir=initial_dir,
        filetypes=(("Log files (*.csv, *.bin)", "*.csv *.bin"),
                   ("CSV files (*.csv)", "*.csv"),
                   ("Binary files (*.bin)", "*.bin"),
                   ("All files (*.*)", "*.*"))
    )

    if not filepath:
        print("No file selected. Exiting.")
        return

    print(f"Selected file: {filepath}")

    # --- ZMĚNA ZDE: Najít všechny segmenty ---
    try:
        all_files_to_load = find_all_file_segments(filepath)
    except Exception as e:
        print(f"Error finding file segments: {e}. Aborting.")
        return

    if not all_files_to_load:
        print("No files found to load.")
        return

    data = None

    # Zpracování podle typu souboru
    # (Používáme první soubor k detekci typu)
    file_ext = os.path.splitext(all_files_to_load[0])[1].lower()

    if file_ext == ".csv":
        print("Processing CSV files...")
        data = load_csv_data(all_files_to_load)

    elif file_ext == ".bin":
        print("Processing binary files...")
        data = load_binary_data(all_files_to_load)

        # *** ZMĚNA ZDE: Volání FFT se přesouvá níže ***
        # (Odsud odstraněno)

    else:
        print("Unsupported file type.")
        data = None

    # Zobrazení informací a grafu (ČASOVÁ DOMÉNA)
    if data:
        num_samples = len(data['time'])

        duration_seconds = 0
        if num_samples > 1:
            if isinstance(data['time'][0], datetime):
                duration_seconds = (data['time'][-1] - data['time'][0]).total_seconds()
            else:
                duration_seconds = data['time'][-1]

        start_time_str = None
        if 'start_time_unix' in data and data['start_time_unix'] is not None:
            try:
                dt_object = datetime.fromtimestamp(data['start_time_unix'])
                start_time_str = dt_object.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                print(f"Recording started (local time): {start_time_str}")
            except Exception as e:
                print(f"Could not parse start time: {e}")
        elif 'start_time_sensor_us' in data:
            start_time_str = f"Sensor Timestamp {data['start_time_sensor_us']} µs (not wall clock)"
            print(f"Recording started at: {start_time_str}")

        print(f"Successfully loaded {num_samples} samples (from {len(all_files_to_load)} segment(s)).")
        print(f"Total duration: {duration_seconds:.2f} seconds.")

        if duration_seconds > 0 and num_samples > 1:
            calculated_rate = (num_samples - 1) / duration_seconds
            print(f"Calculated sample rate: {calculated_rate:.2f} Hz")
        else:
            print(f"Assumed sample rate: {data['sample_rate']:.1f} Hz")

        # Pro titulek grafu použijeme název *základního* souboru (bez _part_NNN)
        base_title_name = re.sub(r'_part_(\d+)', '', os.path.basename(all_files_to_load[0]))

        # --- ZMĚNA ZDE: Rozhodnout, jaký graf zobrazit ---
        if data.get('sample_rate', 0) > 100:  # Předpoklad, že AC je > 10 Hz
            # Pro AC data (.bin) zavolat novou spojenou funkci
            plot_ac_analysis(data, base_title_name, start_time_str)
        else:
            # Pro DC data (.csv) zavolat původní funkci
            plot_data(data, base_title_name, start_time_str)


if __name__ == "__main__":
    main()
