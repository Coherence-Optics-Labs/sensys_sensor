import os
import csv
import struct
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
from queue import Queue
import time


class LoggingThread(QThread):
    """
    Vlákno, které běží na pozadí a stará se pouze o zápis dat na disk.
    Zabraňuje zamrzání GUI.

    *** UPRAVENO PRO SEGMENTACI (ROZDĚLENÍ) SOUBORŮ ***
    """
    loggingError = pyqtSignal(str)

    def __init__(self, data_queue, filepath, mode, parent=None):
        """
        Incializace.
        :param data_queue: Fronta (Queue) pro příjem dat z main_ac.py
        :param filepath: Celá *základní* cesta k souboru.
        :param mode: 'dc' (pomalé CSV) nebo 'ac' (rychlé binární)
        """
        super().__init__(parent)
        self.queue = data_queue
        self.filepath = filepath  # Původní název, např. "data/Log_AC.bin"
        self.mode = mode
        self.running = True

        # --- Nové vlastnosti pro segmentaci souborů ---
        # Rozdělí "data/Log_AC.bin" na "data/Log_AC" a ".bin"
        self.base_filepath_prefix, self.file_extension = os.path.splitext(self.filepath)

        # Limity (můžete si je upravit)
        # 5 mil. vzorků * 40 B/vzorek = 200,000,000 B (cca 200 MB)
        self.max_ac_samples_per_file = 5_000_000
        self.max_dc_lines_per_file = 500_000  # 500k řádků pro CSV

        self.current_file_object = None
        self.current_sample_count = 0
        self.current_file_index = 1  # Začínáme s _part_001

    def _open_new_file(self):
        """
        Pomocná metoda: Zavře starý soubor (pokud existuje)
        a otevře nový segmentovaný soubor.
        """
        if self.current_file_object:
            self.current_file_object.close()
            print(f"Segment file closed.")

        # Sestaví nový název, např. "data/Log_AC_part_001.bin"
        new_filepath = f"{self.base_filepath_prefix}_part_{self.current_file_index:03d}{self.file_extension}"
        print(f"Opening new log segment: {new_filepath}")

        # Otevřít podle režimu
        try:
            open_mode = 'wb' if self.mode == 'ac' else 'w'
            encoding = 'utf-8' if self.mode == 'dc' else None
            newline = '' if self.mode == 'dc' else None

            self.current_file_object = open(new_filepath, open_mode, encoding=encoding, newline=newline)
            self.current_sample_count = 0
            self.current_file_index += 1

            # Pokud je to CSV, zapíšeme do nového souboru hlavičku
            if self.mode == 'dc':
                writer = csv.writer(self.current_file_object)
                writer.writerow(['Timestamp', 'Bx_Gauss', 'By_Gauss', 'Bz_Gauss', 'B_Total_Gauss'])

        except Exception as e:
            self.loggingError.emit(f"Nelze otevřít nový soubor {new_filepath}: {e}")
            self.running = False  # Zastavit vlákno, pokud nelze zapisovat

    def run(self):
        """Hlavní smyčka vlákna."""
        try:
            # Zajistit, že složka 'data/' existuje
            os.makedirs(os.path.dirname(self.filepath), exist_ok=True)

            # Otevřít první soubor
            self._open_new_file()

            if self.mode == 'dc':
                self.run_dc_logger()
            else:
                self.run_ac_logger()

        except Exception as e:
            self.loggingError.emit(f"Chyba při zápisu: {e}")
        finally:
            # Zajistit, že i poslední soubor je správně uzavřen
            if self.current_file_object:
                self.current_file_object.close()
                print("Logging stopped, final file segment closed.")

    def run_dc_logger(self):
        """Zapisuje pomalá DC data (10 Hz) do CSV (s rotací souborů)."""
        writer = csv.writer(self.current_file_object)

        while self.running:
            data = self.queue.get()  # Čeká na data
            if data == "STOP":
                break

            # Zkontrolovat, zda není čas na nový soubor *před* zápisem
            if self.current_sample_count >= self.max_dc_lines_per_file:
                self._open_new_file()
                # Vytvořit nový 'writer' pro nový souborový objekt
                writer = csv.writer(self.current_file_object)

            # Očekáváme N-tici (timestamp, bx, by, bz, b_total)
            writer.writerow(data)
            self.current_sample_count += 1

    def run_ac_logger(self):
        """Zapisuje rychlá AC data (1000 Hz) binárně (s rotací souborů)."""
        sample_format = 'Qdddd'

        while self.running:
            data_batch = self.queue.get()  # Čeká na dávku dat
            if data_batch == "STOP":
                break

            batch_size = len(data_batch)

            # Zkontrolovat, zda není čas na nový soubor
            # (pokud by tato dávka přetekla limit A ZÁROVEŇ už v souboru něco je)
            if (self.current_sample_count + batch_size > self.max_ac_samples_per_file
                    and self.current_sample_count > 0):
                self._open_new_file()

            # Zapsat dávku do (potenciálně nového) souboru
            for data_point in data_batch:
                try:
                    packed_data = struct.pack(sample_format, *data_point)
                    self.current_file_object.write(packed_data)
                except (struct.error, TypeError) as e:
                    # Tento print je bezpečný z vlákna, ale lepší by byl emit
                    print(f"Chyba při balení dat: {e}, data: {data_point}")

            self.current_sample_count += batch_size

    def stop(self):
        """Pošle signál 'STOP' do fronty, aby se vlákno bezpečně ukončilo."""
        self.running = False
        self.queue.put("STOP")
