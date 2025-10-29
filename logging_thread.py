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
    """
    loggingError = pyqtSignal(str)

    def __init__(self, data_queue, filepath, mode, parent=None):
        """
        Incializace.
        :param data_queue: Fronta (Queue) pro příjem dat z main_ac.py
        :param filepath: Celá cesta k souboru.
        :param mode: 'dc' (pomalé CSV) nebo 'ac' (rychlé binární)
        """
        super().__init__(parent)
        self.queue = data_queue
        self.filepath = filepath
        self.mode = mode
        self.running = True

    def run(self):
        """Hlavní smyčka vlákna."""
        try:
            # Zajistit, že složka 'data/' existuje
            os.makedirs(os.path.dirname(self.filepath), exist_ok=True)

            if self.mode == 'dc':
                self.run_dc_logger()
            else:
                self.run_ac_logger()

        except Exception as e:
            self.loggingError.emit(f"Chyba při zápisu: {e}")

    def run_dc_logger(self):
        """Zapisuje pomalá DC data (10 Hz) do CSV."""
        with open(self.filepath, 'w', newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            writer.writerow(['Timestamp', 'Bx_Gauss', 'By_Gauss', 'Bz_Gauss', 'B_Total_Gauss'])

            while self.running:
                data = self.queue.get()  # Čeká na data
                if data == "STOP":
                    break

                # Očekáváme N-tici (timestamp, bx, by, bz, b_total)
                writer.writerow(data)

    def run_ac_logger(self):
        """Zapisuje rychlá AC data (1000 Hz) binárně."""
        # Formát pro 1 vzorek: Q (timestamp_us) + 4x d (float64 Bx, By, Bz, B_total)
        # 'Qdddd' = 8 + 8 + 8 + 8 + 8 = 40 bajtů na vzorek
        sample_format = 'Qdddd'

        with open(self.filepath, 'wb') as f:
            while self.running:
                data_batch = self.queue.get()  # Čeká na dávku dat
                if data_batch == "STOP":
                    break

                # Očekáváme dávku (list) N-tic (ts, bx, by, bz, b_total)
                for data_point in data_batch:
                    try:
                        packed_data = struct.pack(sample_format, *data_point)
                        f.write(packed_data)
                    except (struct.error, TypeError) as e:
                        print(f"Chyba při balení dat: {e}, data: {data_point}")

    def stop(self):
        """Pošle signál 'STOP' do fronty, aby se vlákno bezpečně ukončilo."""
        self.running = False
        self.queue.put("STOP")
