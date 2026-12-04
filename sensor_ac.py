import serial
import serial.tools.list_ports
import time
import threading
from PyQt6.QtCore import QThread, pyqtSignal, QMutex, QWaitCondition
from scipy.signal import windows  # Tento import zde není potřeba, ale nevadí
import numpy as np  # Tento import zde není potřeba, ale nevadí

# --- Konfigurace ---
BAUD_RATE_INITIAL = 115200
# BAUD_RATE_HIGH_SPEED = 921600  # Nutné pro 1000 Hz
BAUD_RATE_HIGH_SPEED =  230400  # Nutné pro 250 Hz


class SensorThread(QThread):
    """
    Vlákno, které se stará o konfiguraci a čtení dat ze senzoru.
    Běží s vysokou prioritou, aby se zabránilo ztrátě vzorků.
    """
    # Signál emitující dávku nových dat (list N-tic (timestamp, Bx, By, Bz))
    newDataBatch = pyqtSignal(list)
    # Signál pro posílání zpráv do status baru
    statusMessage = pyqtSignal(str)
    # Signál oznamující chybu připojení
    connectionError = pyqtSignal(str)

    def __init__(self, port, parent=None):
        super().__init__(parent)
        self.port = port
        self.ser = None
        self.running = True

        # --- ZVÝŠENÍ PRIORITY VLÁKNA ---
        # Toto je klíčové, aby OS nezpomaloval čtení ze sériového portu,
        # i když je aplikace na pozadí.
        self.setPriority(QThread.Priority.TimeCriticalPriority)
        # ---------------------------------

        # Příkazy pro konfiguraci
        self.CMD_SET_BAUD = f'UART;0;{BAUD_RATE_HIGH_SPEED}\r\n'.encode()
        # self.CMD_SET_RATE = b'RATE;1000\r\n'
        self.CMD_SET_RATE = b'RATE;250\r\n'
        # self.CMD_SET_RATE = b'RAT}E;500\r\n'
        self.CMD_SET_FILTER_OFF = b'DOWNSAMPLE;0\r\n'
        self.CMD_SET_PROTOCOL = b'PROTOCOL;2\r\n'
        self.CMD_SET_DATA_TYPE = b'SENSYSDATA;4\r\n'
        self.CMD_START = b'START\r\n'
        self.CMD_STOP = b'STOP\r\n'

    def send_cmd(self, cmd_bytes, wait_time=0.1):
        """Odešle příkaz, počká a vyčistí odpověď."""
        if not self.ser or not self.ser.is_open:
            return
        self.ser.write(cmd_bytes)
        time.sleep(wait_time)
        self.ser.read_all()  # Ignorujeme odpovědi (ACK/NACK)

    def configure_sensor(self):
        """Nakonfiguruje senzor pro vysokorychlostní měření."""
        try:
            # Krok 1: Připojení na výchozí rychlosti
            self.statusMessage.emit(f"Connecting to {self.port} at {BAUD_RATE_INITIAL} baud...")
            self.ser = serial.Serial(self.port, BAUD_RATE_INITIAL, timeout=1)
            self.send_cmd(self.CMD_STOP)  # Pro jistotu zastavíme

            # Krok 2: Změna baud rate
            self.statusMessage.emit(f"Changing baud rate to {BAUD_RATE_HIGH_SPEED}...")
            self.ser.write(self.CMD_SET_BAUD)
            self.ser.close()
            time.sleep(0.5)

            # Krok 3: Znovuotevření portu na vysoké rychlosti
            self.statusMessage.emit(f"Re-connecting at {BAUD_RATE_HIGH_SPEED} baud...")
            self.ser = serial.Serial(self.port, BAUD_RATE_HIGH_SPEED, timeout=1)

            # Zvětšení bufferu na straně operačního systému (pokus o další stabilizaci)
            try:
                self.ser.set_buffer_size(rx_size=128 * 1024, tx_size=128)  # 128kB buffer
            except Exception as e:
                print(f"Warning: Could not set serial buffer size. {e}")

            # Krok 4: Odeslání zbytku konfigurace
            self.send_cmd(self.CMD_SET_RATE)
            self.send_cmd(self.CMD_SET_FILTER_OFF)
            self.send_cmd(self.CMD_SET_PROTOCOL)
            self.send_cmd(self.CMD_SET_DATA_TYPE)

            self.statusMessage.emit("Configuration complete. Starting stream...")
            return True
        except Exception as e:
            error_msg = f"Sensor configuration failed: {e}"
            self.connectionError.emit(error_msg)
            return False

    def run(self):
        """Hlavní smyčka vlákna pro čtení dat."""
        if not self.configure_sensor():
            return  # Konfigurace selhala, vlákno končí

        self.ser.flushInput()
        self.ser.write(self.CMD_START)

        data_batch = []
        # BATCH_SIZE = 50  # Sníženo pro častější odesílání (50ms)
        BATCH_SIZE = 25  # Sníženo pro častější odesílání (50ms)

        while self.running:
            try:
                # Čekání na data. readline() je blokující volání.
                line = self.ser.readline().decode('ascii').strip()

                if line.startswith('$PSEND'):
                    try:
                        parts = line.split(',')
                        if len(parts) >= 7:
                            # timestamp_us = int(parts[1])
                            absolute_timestamp_us = time.time_ns() // 1000
                            bx_tesla = float(parts[4])
                            by_tesla = float(parts[5])
                            bz_tesla = float(parts[6].split('*')[0])

                            # data_point = (timestamp_us, bx_tesla, by_tesla, bz_tesla)
                            data_point = (absolute_timestamp_us, bx_tesla, by_tesla, bz_tesla)
                            data_batch.append(data_point)

                    except (ValueError, IndexError, TypeError):
                        # Pokud selže int() nebo float() nebo parsování,
                        # tiše zahodit tento jeden poškozený řádek.
                        # print(f"Poškozená data: {line}") # (Odkomentovat pro ladění)
                        pass

                    if len(data_batch) >= BATCH_SIZE:
                        self.newDataBatch.emit(data_batch)
                        data_batch = []

            except (UnicodeDecodeError):
                # Ignorovat poškozené (ne-ASCII) bajty
                pass
            except serial.SerialException as e:
                # Závažná chyba portu (např. odpojení kabelu)
                self.connectionError.emit(f"Serial port error: {e}")
                self.running = False

        # Zastavení streamu a uzavření portu
        if self.ser and self.ser.is_open:
            try:
                self.ser.write(self.CMD_STOP)
                self.ser.close()
            except Exception as e:
                print(f"Error closing port: {e}")
        self.statusMessage.emit("Sensor disconnected.")

    def stop(self):
        """Signalizuje vláknu, aby se ukončilo."""
        self.running = False

