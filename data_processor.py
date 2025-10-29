import os
import csv
import struct
import numpy as np
import matplotlib.pyplot as plt
import tkinter as tk
from tkinter import filedialog
import time
from datetime import datetime  # Nový import

# --- Konfigurace ---
DATA_DIR = "data"  # Adresář, kde hledat soubory
# Formát pro binární soubor (musí odpovídat logging_thread.py)
# 'Qdddd' = 1x unsigned long long (8B) + 4x double (8B each) = 40 bajtů
BINARY_SAMPLE_FORMAT = 'Qdddd'
BINARY_SAMPLE_SIZE = struct.calcsize(BINARY_SAMPLE_FORMAT)


def load_csv_data(filepath):
    """Načte data z CSV souboru (DC režim)."""
    timestamps = []
    bx_data = []
    by_data = []
    bz_data = []
    b_total_data = []

    try:
        with open(filepath, 'r', newline='', encoding='utf-8') as f:
            reader = csv.reader(f)
            header = next(reader)  # Přeskočit hlavičku
            print(f"CSV Header: {header}")

            for row in reader:
                try:
                    # Předpokládáme formát: Timestamp (float), Bx, By, Bz, B_total
                    timestamps.append(float(row[0]))
                    bx_data.append(float(row[1]))
                    by_data.append(float(row[2]))
                    bz_data.append(float(row[3]))
                    b_total_data.append(float(row[4]))
                except (ValueError, IndexError) as e:
                    print(f"Skipping invalid row in CSV: {row} - Error: {e}")
                    continue

        if not timestamps:
            print("No valid data found in CSV.")
            return None

        # Převod na NumPy pole
        timestamps_np = np.array(timestamps)
        start_time_unix = timestamps_np[0]  # Uložit první Unix timestamp

        # NOVÁ ZMĚNA: Převod Unix timestampů na pole datetime objektů
        try:
            time_vector_dt = [datetime.fromtimestamp(ts) for ts in timestamps_np]
        except Exception as e:
            print(f"Error converting timestamps to datetime objects: {e}")
            print("Falling back to relative time.")
            # Fallback na relativní čas, pokud by konverze selhala
            time_vector_dt = timestamps_np - start_time_unix

        data = {
            'time': time_vector_dt,  # Změněno z time_relative na time_vector_dt
            'Bx': np.array(bx_data),
            'By': np.array(by_data),
            'Bz': np.array(bz_data),
            'B_total': np.array(b_total_data),
            'sample_rate': 10.0,  # Předpoklad pro DC
            'start_time_unix': start_time_unix  # Přidáno pro zobrazení data
        }
        return data

    except FileNotFoundError:
        print(f"Error: File not found - {filepath}")
        return None
    except Exception as e:
        print(f"Error reading CSV file: {e}")
        return None


def load_binary_data(filepath):
    """Načte data z binárního souboru (AC režim)."""
    timestamps_us = []
    bx_data = []
    by_data = []
    bz_data = []
    b_total_data = []

    try:
        with open(filepath, 'rb') as f:
            while True:
                chunk = f.read(BINARY_SAMPLE_SIZE)
                if not chunk:
                    break  # Konec souboru
                if len(chunk) != BINARY_SAMPLE_SIZE:
                    print(f"Warning: Incomplete data chunk at the end of file ({len(chunk)} bytes).")
                    break

                try:
                    # Rozbalit data podle formátu
                    unpacked_data = struct.unpack(BINARY_SAMPLE_FORMAT, chunk)
                    # (timestamp_us, Bx_G, By_G, Bz_G, B_G)
                    timestamps_us.append(unpacked_data[0])
                    bx_data.append(unpacked_data[1])
                    by_data.append(unpacked_data[2])
                    bz_data.append(unpacked_data[3])
                    b_total_data.append(unpacked_data[4])
                except struct.error as e:
                    print(f"Error unpacking data chunk: {e}")
                    continue

        if not timestamps_us:
            print("No valid data found in binary file.")
            return None

        # Převod na NumPy pole, čas v sekundách
        timestamps_us_np = np.array(timestamps_us)
        timestamps_sec = timestamps_us_np / 1_000_000.0  # Převod mikrosekund na sekundy

        start_time_sensor_us = timestamps_us_np[0]  # Uložit první timestamp senzoru
        time_relative = timestamps_sec - timestamps_sec[0]  # Čas od začátku měření

        data = {
            'time': time_relative,  # Zůstává relativní čas v sekundách
            'Bx': np.array(bx_data),
            'By': np.array(by_data),
            'Bz': np.array(bz_data),
            'B_total': np.array(b_total_data),
            'sample_rate': 1000.0,  # Předpoklad pro AC
            'start_time_sensor_us': start_time_sensor_us  # Přidáno pro informaci
        }
        return data

    except FileNotFoundError:
        print(f"Error: File not found - {filepath}")
        return None
    except Exception as e:
        print(f"Error reading binary file: {e}")
        return None


def plot_data(data, filename, start_time_str=None):
    """Vykreslí načtená data."""
    if data is None:
        return

    time_vec = data['time']
    bx = data['Bx']
    by = data['By']
    bz = data['Bz']
    # b_total = data['B_total'] # Můžeme přidat, pokud chceme

    # Zkontrolovat, zda je time_vec pole datetime objektů
    is_datetime_axis = isinstance(time_vec[0], datetime)

    plt.figure(figsize=(15, 7))  # Zvětšeno pro lepší čitelnost datumu

    plt.plot(time_vec, bx, label='Bx', color='red', linewidth=0.8)
    plt.plot(time_vec, by, label='By', color='green', linewidth=0.8)
    plt.plot(time_vec, bz, label='Bz', color='blue', linewidth=0.8)
    # plt.plot(time_vec, b_total, label='B Total', color='magenta', linewidth=1.0)

    # Nastavení popisku osy X podle typu dat
    if is_datetime_axis:
        plt.xlabel("Date and Time")
        # Automatické formátování a rotace popisků data
        plt.gcf().autofmt_xdate()
    else:
        plt.xlabel("Time (s)")

    plt.ylabel("Magnetic Induction (Gauss)")

    # Sestavení titulku
    title = f"Logged Sensor Data\n{os.path.basename(filename)}"
    if start_time_str:
        title = f"{title}\nRecorded: {start_time_str}"
    plt.title(title)

    plt.legend()
    plt.grid(True)
    plt.tight_layout()
    plt.show()


def main():
    """Hlavní funkce skriptu."""
    # Inicializace Tkinter pro dialog
    root = tk.Tk()
    root.withdraw()  # Skrýt hlavní okno Tkinteru

    # Nastavení počátečního adresáře
    initial_dir = os.path.join(os.getcwd(), DATA_DIR)
    if not os.path.exists(initial_dir):
        initial_dir = os.getcwd()  # Pokud 'data/' neexistuje, začít v aktuálním

    # Výběr souboru - upravené filetypes
    filepath = filedialog.askopenfilename(
        title="Select Log File (.csv or .bin)",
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

    # Zpracování podle typu souboru
    if filepath.lower().endswith(".csv"):
        print("Processing CSV file...")
        data = load_csv_data(filepath)
    elif filepath.lower().endswith(".bin"):
        print("Processing binary file...")
        data = load_binary_data(filepath)
    else:
        print("Unsupported file type.")
        data = None

    # Zobrazení informací a grafu
    if data:
        num_samples = len(data['time'])
        duration_seconds = (data['time'][-1] - data['time'][0]).total_seconds() if isinstance(data['time'][0], datetime) else data['time'][-1]

        start_time_str = None

        # Zjištění a formátování startovního času
        if 'start_time_unix' in data:
            try:
                # Použít datetime.fromtimestamp pro přesnost
                dt_object = datetime.fromtimestamp(data['start_time_unix'])
                start_time_str = dt_object.strftime("%Y-%m-%d %H:%M:%S")
                print(f"Recording started (local time): {start_time_str}")
            except Exception as e:
                print(f"Could not parse start time: {e}")
        elif 'start_time_sensor_us' in data:
            start_time_str = f"Sensor Timestamp {data['start_time_sensor_us']} µs (not wall clock)"
            print(f"Recording started at: {start_time_str}")

        print(f"Successfully loaded {num_samples} samples.")
        print(f"Total duration: {duration_seconds:.2f} seconds.")
        print(f"Detected sample rate: {data['sample_rate']:.1f} Hz (approx)")

        plot_data(data, filepath, start_time_str)


if __name__ == "__main__":
    main()

