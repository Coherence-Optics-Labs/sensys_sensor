from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QComboBox, QLabel, QGridLayout, QCheckBox,
)
from PyQt6.QtCore import Qt
import pyqtgraph as pg


class AcAnalyzerTab(QWidget):
    """
    Tato třída definuje POUZE vzhled (GUI komponenty) pro AC záložku.
    Veškerá logika, buffery a timery jsou v main_window.py.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QGridLayout(self)

        # Graf časového průběhu
        self.plot_ac_time = pg.PlotWidget()
        self.plot_ac_time.setTitle("AC Time-Domain")  # Titulek se aktualizuje
        self.plot_ac_time.setLabel('left', 'Magnetic Induction (Gauss)')
        self.plot_ac_time.setLabel('bottom', 'Time (s)')
        self.plot_ac_time.showGrid(x=True, y=True)
        self.curve_ac_time_x = self.plot_ac_time.plot(pen='r', name='Bx')
        self.curve_ac_time_y = self.plot_ac_time.plot(pen='g', name='By')
        self.curve_ac_time_z = self.plot_ac_time.plot(pen='b', name='Bz')
        self.curve_ac_time_b = self.plot_ac_time.plot(pen=pg.mkPen('m', width=2), name='B')
        layout.addWidget(self.plot_ac_time, 0, 0)

        # Checkboxy pro časový graf
        time_chk_layout = QHBoxLayout()
        self.chk_ac_time_x = QCheckBox("Bx")
        self.chk_ac_time_x.setChecked(True)
        self.chk_ac_time_y = QCheckBox("By")
        self.chk_ac_time_y.setChecked(True)
        self.chk_ac_time_z = QCheckBox("Bz")
        self.chk_ac_time_z.setChecked(True)
        self.chk_ac_time_b = QCheckBox("B (Total)")
        self.chk_ac_time_b.setChecked(False)
        time_chk_layout.addStretch()
        time_chk_layout.addWidget(QLabel("Show in time plot:"))
        time_chk_layout.addWidget(self.chk_ac_time_x)
        time_chk_layout.addWidget(self.chk_ac_time_y)
        time_chk_layout.addWidget(self.chk_ac_time_z)
        time_chk_layout.addWidget(self.chk_ac_time_b)
        time_chk_layout.addStretch()
        layout.addLayout(time_chk_layout, 1, 0)

        # Graf FFT
        self.plot_ac_fft = pg.PlotWidget()
        self.plot_ac_fft.setTitle("Frequency Spectrum (FFT)")  # Titulek se aktualizuje
        self.plot_ac_fft.setLabel('left', 'Amplitude (Gauss)')
        self.plot_ac_fft.setLabel('bottom', 'Frequency (Hz)')
        self.plot_ac_fft.showGrid(x=True, y=True)
        self.plot_ac_fft.setLogMode(x=False, y=True)
        self.curve_ac_fft_x = self.plot_ac_fft.plot(pen='r', name='FFT(Bx)')
        layout.addWidget(self.plot_ac_fft, 2, 0)

        # Ovládání pro FFT graf
        fft_control_layout = QHBoxLayout()
        self.ac_fft_source_combo = QComboBox()
        self.ac_fft_source_combo.addItems(["Bx", "By", "Bz"])
        fft_control_layout.addStretch()
        fft_control_layout.addWidget(QLabel("FFT Source:"))
        fft_control_layout.addWidget(self.ac_fft_source_combo)
        fft_control_layout.addStretch()
        layout.addLayout(fft_control_layout, 3, 0)

