from pathlib import Path
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog, QMessageBox


def analyze_iq(iq, sample_rate):
    z = np.asarray(iq, dtype=np.complex64)
    if z.size < 32:
        raise ValueError("Недостаточно IQ-отсчётов.")
    amp = np.abs(z)
    # Envelope smoothing suppresses carrier/sample-level ripple without hiding pulse edges.
    smooth_n = max(1, int(sample_rate * 2e-6))
    if smooth_n > 1:
        kernel = np.ones(smooth_n, dtype=np.float32) / smooth_n
        env = np.convolve(amp, kernel, mode="same")
    else:
        env = amp
    floor = float(np.percentile(env, 20))
    peak = float(np.percentile(env, 99.5))
    threshold = floor + max((peak-floor)*0.30, np.finfo(np.float32).eps)
    active = env > threshold
    edges = np.diff(np.r_[False, active, False].astype(np.int8))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    widths = (ends-starts)/sample_rate
    centers = (starts+ends)/(2*sample_rate)
    periods = np.diff(centers)
    # Phase is shown as wrapped instantaneous complex phase; absolute transmitter phase
    # cannot be recovered from a non-coherent receiver reference.
    phase = np.angle(z)
    return {
        "envelope": env, "phase": phase, "threshold": threshold,
        "peak": float(np.max(env)), "rms": float(np.sqrt(np.mean(amp**2))),
        "floor": floor, "starts": starts, "ends": ends,
        "widths": widths, "periods": periods, "centers": centers,
    }


class SignalAnalysisWindow(QMainWindow):
    def __init__(self, iq, sample_rate, center_hz, source_path="", parent=None):
        super().__init__(parent)
        self.iq = np.asarray(iq, dtype=np.complex64)
        self.sample_rate = float(sample_rate)
        self.center_hz = float(center_hz)
        self.source_path = str(source_path)
        self.setWindowTitle("HackRF — временной анализ сигнала")
        self.resize(1100, 780)
        root = QWidget()
        layout = QVBoxLayout(root)
        self.setCentralWidget(root)
        self.metrics = QLabel()
        self.metrics.setWordWrap(True)
        layout.addWidget(self.metrics)
        self.amp_plot = pg.PlotWidget()
        self.amp_plot.setBackground("#18232d")
        self.amp_plot.showGrid(x=True, y=True, alpha=.25)
        self.amp_plot.setLabel("bottom", "Время", units="с")
        self.amp_plot.setLabel("left", "Амплитуда IQ")
        layout.addWidget(self.amp_plot, 2)
        self.phase_plot = pg.PlotWidget()
        self.phase_plot.setBackground("#18232d")
        self.phase_plot.showGrid(x=True, y=True, alpha=.25)
        self.phase_plot.setLabel("bottom", "Время", units="с")
        self.phase_plot.setLabel("left", "Фаза", units="рад")
        layout.addWidget(self.phase_plot, 1)
        buttons = QHBoxLayout()
        save = QPushButton("Сохранить анализ…")
        save.clicked.connect(self.save_analysis)
        buttons.addWidget(save)
        open_button = QPushButton("Открыть анализ…")
        open_button.clicked.connect(self.open_analysis)
        buttons.addWidget(open_button)
        layout.addLayout(buttons)
        self.render()

    def render(self):
        result = analyze_iq(self.iq, self.sample_rate)
        n = len(self.iq)
        stride = max(1, n // 20000)
        t = np.arange(0, n, stride, dtype=np.float64) / self.sample_rate
        self.amp_plot.clear()
        self.phase_plot.clear()
        self.amp_plot.plot(t, result["envelope"][::stride], pen=pg.mkPen(205, 210, 218, 210, width=1))
        self.amp_plot.addItem(pg.InfiniteLine(result["threshold"], angle=0, pen=pg.mkPen("#e5b65c", style=Qt.PenStyle.DashLine)))
        self.phase_plot.plot(t, result["phase"][::stride], pen=pg.mkPen(120, 185, 225, 190, width=1))
        widths, periods = result["widths"], result["periods"]
        avg_width = f"{np.mean(widths)*1e6:.3f} мкс" if len(widths) else "не определена"
        avg_period = f"{np.mean(periods)*1e3:.3f} мс" if len(periods) else "не определён"
        jitter = f"{np.std(periods)*1e6:.3f} мкс" if len(periods) else "—"
        self.metrics.setText(
            f"Центр полосы: {self.center_hz/1e6:.6f} МГц · Sample rate: {self.sample_rate/1e6:.3f} МГц · "
            f"Время захвата: {n/self.sample_rate:.4f} с · Отсчётов: {n:,}\n"
            f"Амплитуда: RMS {result['rms']:.4g}, пик {result['peak']:.4g}, шумовой фон {result['floor']:.4g}\n"
            f"Импульсов обнаружено: {len(widths)} · Средняя длительность: {avg_width} · "
            f"Средний период повторения: {avg_period} · Разброс периода: {jitter}\n"
            f"Фаза показана во времени в диапазоне ±π. Её абсолютное значение зависит от опорного генератора и тракта приёма."
        )

    def save_analysis(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить анализ", "signal_analysis.npz", "Анализ IQ (*.npz)")
        if not path:
            return
        try:
            np.savez_compressed(path, iq=self.iq, sample_rate=self.sample_rate,
                                center_hz=self.center_hz, source_path=self.source_path)
            QMessageBox.information(self, "Сохранение", "IQ-данные и параметры анализа сохранены. Файл можно открыть позже.")
        except Exception as exc:
            QMessageBox.critical(self, "Сохранение", str(exc))

    def open_analysis(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть анализ", "", "Анализ IQ (*.npz)")
        if not path:
            return
        try:
            with np.load(path, allow_pickle=False) as data:
                self.iq = data["iq"].astype(np.complex64)
                self.sample_rate = float(data["sample_rate"])
                self.center_hz = float(data["center_hz"])
                self.source_path = str(data["source_path"]) if "source_path" in data else ""
            self.setWindowTitle("HackRF — " + Path(path).name)
            self.render()
        except Exception as exc:
            QMessageBox.critical(self, "Открытие анализа", str(exc))
