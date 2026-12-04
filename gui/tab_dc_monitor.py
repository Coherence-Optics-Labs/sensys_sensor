from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QGridLayout, QCheckBox, QSpinBox
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QFont
import pyqtgraph as pg


class DcMonitorTab(QWidget):
    """
    Tato třída definuje POUZE vzhled (GUI komponenty) pro DC záložku.
    Veškerá logika, buffery a timery jsou v main_window.py.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)

        # --- Velké labely pro aktuální hodnoty ---
        value_layout = QGridLayout()
        font = QFont("Arial", 24, QFont.Weight.Bold)

        self.label_dc_bx_val = QLabel("---")
        self.label_dc_bx_val.setFont(font)
        self.label_dc_bx_val.setStyleSheet("color: red;")
        self.label_dc_bx_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_by_val = QLabel("---")
        self.label_dc_by_val.setFont(font)
        self.label_dc_by_val.setStyleSheet("color: green;")
        self.label_dc_by_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_bz_val = QLabel("---")
        self.label_dc_bz_val.setFont(font)
        self.label_dc_bz_val.setStyleSheet("color: blue;")
        self.label_dc_bz_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.label_dc_b_val = QLabel("---")
        self.label_dc_b_val.setFont(font)
        self.label_dc_b_val.setStyleSheet("color: magenta;")  # Pevně purpurová
        self.label_dc_b_val.setAlignment(Qt.AlignmentFlag.AlignCenter)

        value_layout.addWidget(QLabel("Bx (Gauss)"), 0, 0, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("By (Gauss)"), 0, 1, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("Bz (Gauss)"), 0, 2, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(QLabel("B (Gauss)"), 0, 3, alignment=Qt.AlignmentFlag.AlignCenter)
        value_layout.addWidget(self.label_dc_bx_val, 1, 0)
        value_layout.addWidget(self.label_dc_by_val, 1, 1)
        value_layout.addWidget(self.label_dc_bz_val, 1, 2)
        value_layout.addWidget(self.label_dc_b_val, 1, 3)

        layout.addLayout(value_layout)

        # --- Graf pomalého průběhu ---
        self.plot_dc_time = pg.PlotWidget()
        self.plot_dc_time.setLabel('left', 'Magnetic Induction (Gauss)')
        self.plot_dc_time.setLabel('bottom', 'Time (s)')
        self.plot_dc_time.showGrid(x=True, y=True)
        self.plot_dc_time.setMinimumSize(QSize(0, 200))
        self.plot_dc_time.setMouseEnabled(x=False, y=True)

        self.curve_dc_time_x = self.plot_dc_time.plot(pen='r', name='Bx')
        self.curve_dc_time_y = self.plot_dc_time.plot(pen='g', name='By')
        self.curve_dc_time_z = self.plot_dc_time.plot(pen='b', name='Bz')
        self.curve_dc_time_b = self.plot_dc_time.plot(pen=pg.mkPen('m', width=2), name='B')

        layout.addWidget(self.plot_dc_time)

        # Ovládání pro DC graf
        dc_control_layout = QHBoxLayout()

        self.chk_dc_x = QCheckBox("Bx")
        self.chk_dc_x.setChecked(True)
        self.chk_dc_y = QCheckBox("By")
        self.chk_dc_y.setChecked(True)
        self.chk_dc_z = QCheckBox("Bz")
        self.chk_dc_z.setChecked(True)
        self.chk_dc_b = QCheckBox("B (Total)")
        self.chk_dc_b.setChecked(True)

        dc_control_layout.addStretch()
        dc_control_layout.addWidget(QLabel("Show in DC plot:"))
        dc_control_layout.addWidget(self.chk_dc_x)
        dc_control_layout.addWidget(self.chk_dc_y)
        dc_control_layout.addWidget(self.chk_dc_z)
        dc_control_layout.addWidget(self.chk_dc_b)
        dc_control_layout.addSpacing(20)

        dc_control_layout.addWidget(QLabel("Time Window (s):"))
        self.dc_time_window_spinbox = QSpinBox()
        self.dc_time_window_spinbox.setMinimum(10)
        self.dc_time_window_spinbox.setMaximum(300)
        self.dc_time_window_spinbox.setSuffix(" s")
        dc_control_layout.addWidget(self.dc_time_window_spinbox)
        dc_control_layout.addStretch()

        layout.addLayout(dc_control_layout)

