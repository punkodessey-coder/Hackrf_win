import sys
import csv
import time
import threading
import tempfile
import os
import wave
import json
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import *

from . import hackrf
from .formats import iq_to_wav, wav_to_iq


class Bus(QObject):
    sweep_batch = Signal(object)
    device = Signal(bool, str)
    log = Signal(str)


class BandViewBox(pg.ViewBox):
    """Shift-drag selects a band live; Ctrl-drag changes only the amplitude scale."""
    def __init__(self, selection_callback, clear_callback):
        super().__init__()
        self.selection_callback = selection_callback
        self.clear_callback = clear_callback
        self._band_drag = False
        self._start_x = None
        self._ctrl_drag = False
        self._last_y = None
        self.user_y_zoomed = False

    def mouseDragEvent(self, ev, axis=None):
        mods = ev.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if ev.button() == Qt.MouseButton.LeftButton and shift:
            if ev.isStart():
                self._band_drag = True
                self._start_x = self.mapSceneToView(ev.buttonDownScenePos()).x()
                self.clear_callback()
            if self._band_drag:
                current_x = self.mapSceneToView(ev.scenePos()).x()
                lo, hi = sorted((self._start_x, current_x))
                self.selection_callback(lo, hi, ev.isFinish())
                if ev.isFinish():
                    self._band_drag = False
                ev.accept()
                return
        if ev.button() == Qt.MouseButton.LeftButton and ctrl:
            if ev.isStart():
                self._ctrl_drag = True
                self._last_y = ev.scenePos().y()
            if self._ctrl_drag:
                dy = ev.scenePos().y() - self._last_y
                self._last_y = ev.scenePos().y()
                factor = float(np.clip(np.exp(dy * 0.008), 0.65, 1.5))
                self.scaleBy(y=factor, x=1.0, center=self.mapSceneToView(ev.scenePos()))
                self.user_y_zoomed = True
                if ev.isFinish():
                    self._ctrl_drag = False
                ev.accept()
                return
        super().mouseDragEvent(ev, axis=axis)


class TxWindow(QMainWindow):
    def __init__(self, log):
        super().__init__()
        self.log = log
        self.proc = None
        self.tmp = None
        self.setWindowTitle("HackRF Spectrum Studio — Signal Transmitter")
        self.resize(520, 400)
        w = QWidget()
        f = QFormLayout(w)
        self.setCentralWidget(w)
        self.file = QLineEdit()
        b = QPushButton("Browse…")
        b.clicked.connect(self.pick)
        row = QHBoxLayout()
        row.addWidget(self.file)
        row.addWidget(b)
        h = QWidget()
        h.setLayout(row)
        f.addRow("IQ file", h)
        self.freq = QDoubleSpinBox()
        self.freq.setRange(1, 6000)
        self.freq.setDecimals(6)
        self.freq.setValue(433.92)
        self.freq.setSuffix(" MHz")
        self.rate = QComboBox()
        for x in (2, 4, 8, 10, 12, 16, 20):
            self.rate.addItem(f"{x} MS/s", x * 1000000)
        self.gain = QSpinBox()
        self.gain.setRange(0, 47)
        self.gain.setValue(0)
        self.confirm = QCheckBox(
            "I am authorized to transmit and use a shielded test setup / dummy load."
        )
        f.addRow("Center frequency", self.freq)
        f.addRow("Sample rate", self.rate)
        f.addRow("TX VGA gain", self.gain)
        f.addRow(self.confirm)
        start = QPushButton("START TRANSMISSION")
        start.clicked.connect(self.start)
        stop = QPushButton("STOP")
        stop.clicked.connect(self.stop)
        f.addRow(start)
        f.addRow(stop)
        note = QLabel(
            "HackRF is half-duplex. Do not transmit into public networks "
            "or use this application to cause interference."
        )
        note.setWordWrap(True)
        f.addRow(note)

    def pick(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Select IQ file", "", "IQ (*.bin *.pcm *.wav)"
        )
        if p:
            self.file.setText(p)

    def start(self):
        if not self.confirm.isChecked():
            QMessageBox.warning(
                self, "Confirmation",
                "Confirm lawful use and a shielded test setup."
            )
            return
        src = Path(self.file.text())
        if not src.is_file():
            QMessageBox.warning(self, "File", "Select an existing IQ file.")
            return
        if self.proc and self.proc.poll() is None:
            return
        try:
            if src.suffix.lower() == ".wav":
                fd, name = tempfile.mkstemp(suffix=".bin")
                os.close(fd)
                rate = wav_to_iq(src, Path(name))
                self.tmp = Path(name)
                src = self.tmp
                if rate != self.rate.currentData():
                    raise ValueError(
                        f"WAV sample rate is {rate}; select matching rate."
                    )
            if QMessageBox.question(
                self, "Final confirmation",
                "Transmit only into a dummy load or shielded test enclosure. Start now?"
            ) != QMessageBox.StandardButton.Yes:
                return
            self.proc = hackrf.transmit(
                int(self.freq.value() * 1e6), self.rate.currentData(),
                src, self.gain.value()
            )
            self.log("TX started.")
        except Exception as e:
            QMessageBox.critical(self, "TX", str(e))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.log("TX stopped.")

    def closeEvent(self, e):
        self.stop()
        e.accept()


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("HackRF Spectrum Studio")
        self.resize(1280, 820)
        self.bus = Bus()
        self.bus.sweep_batch.connect(self.parse_lines)
        self.bus.device.connect(self.set_device)
        self.bus.log.connect(self.write_log)
        self.sweep_proc = None
        self.x = []
        self.y = []
        self.accumulated = []
        self.test_mode = False
        self.test_phase = 0.0
        self.tx = TxWindow(self.write_log)

        c = QWidget()
        self.setCentralWidget(c)
        v = QVBoxLayout(c)

        top = QHBoxLayout()
        self.status = QLabel("● USB: checking…")
        top.addWidget(self.status)
        self.info = QLabel("Поиск HackRF…")
        self.info.setWordWrap(True)
        top.addWidget(self.info, 1)
        tx = QPushButton("Open transmitter window")
        tx.clicked.connect(self.open_transmitter)
        top.addWidget(tx)
        v.addLayout(top)

        spectrum_box = QGroupBox("Спектр — выбранный диапазон")
        controls = QHBoxLayout(spectrum_box)
        self.source = QComboBox()
        self.source.addItem("HackRF One", "hackrf")
        self.source.addItem("Тестовое устройство", "test")
        controls.addWidget(QLabel("Источник"))
        controls.addWidget(self.source)
        self.lo = QDoubleSpinBox()
        self.lo.setRange(1, 5999)
        self.lo.setDecimals(3)
        self.lo.setValue(1)
        self.hi = QDoubleSpinBox()
        self.hi.setRange(2, 6000)
        self.hi.setDecimals(3)
        self.hi.setValue(6000)
        self.bin = QSpinBox()
        self.bin.setRange(2445, 50000000)
        self.bin.setValue(100000)
        self.accumulation = QComboBox()
        for seconds in (0.25, 0.5, 1, 2, 5, 10):
            self.accumulation.addItem(f"{seconds:g} с", seconds)
        self.accumulation.setCurrentIndex(2)
        controls.addWidget(QLabel("Накопление"))
        controls.addWidget(self.accumulation)
        self.scan = QPushButton("Получить спектр")
        self.scan.clicked.connect(self.toggle_sweep)
        for label, widget in (
            ("Начало, МГц", self.lo),
            ("Конец, МГц", self.hi),
            ("Шаг, Hz", self.bin),
        ):
            controls.addWidget(QLabel(label))
            controls.addWidget(widget)
        controls.addWidget(self.scan)
        v.addWidget(spectrum_box)

        self.viewbox = BandViewBox(self.update_band_selection, self.clear_band_selection)
        self.plot = pg.PlotWidget(viewBox=self.viewbox)
        self.plot.setBackground("#18232d")
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setLabel("bottom", "Частота", units="МГц")
        self.plot.setLabel("left", "Уровень относительно шума", units="дБ")
        self.curve = self.plot.plot(
            [], [], pen=pg.mkPen(190, 195, 202, 150, width=1.35),
            antialias=True, connect="finite"
        )
        self.zero_curve = self.plot.plot([], [], pen=None)
        self.fill = pg.FillBetweenItem(
            self.curve, self.zero_curve, brush=pg.mkBrush(185, 190, 198, 24)
        )
        self.plot.addItem(self.fill)
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setClipToView(True)
        self.plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.setLimits(xMin=0, xMax=6000, minXRange=0.01, maxXRange=6000)
        self.plot.setYRange(0, 40, padding=0)
        self.plot.scene().sigMouseMoved.connect(self.spectrum_hover)
        self.tooltip_timer = QTimer(self)
        self.tooltip_timer.setSingleShot(True)
        self.region = pg.LinearRegionItem(
            [100, 110], brush=pg.mkBrush(70, 160, 255, 65),
            pen=pg.mkPen("#8bc5ff", width=1)
        )
        self.region.setZValue(10)
        self.region.hide()
        self.plot.addItem(self.region)
        self.plot.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.plot.customContextMenuRequested.connect(self.menu)
        v.addWidget(self.plot, 1)

        actions = QHBoxLayout()
        self.selection = QLabel(
            "Полоса не выбрана. Зажми Shift и выдели диапазон левой кнопкой мыши."
        )
        actions.addWidget(self.selection, 1)
        self.record_button = QPushButton("Записать выбранную полосу…")
        self.record_button.setEnabled(False)
        self.record_button.clicked.connect(self.record_band)
        actions.addWidget(self.record_button)
        v.addLayout(actions)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        v.addWidget(self.log)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_device)
        self.timer.start(5000)
        self.test_timer = QTimer(self)
        self.test_timer.setInterval(150)
        self.test_timer.timeout.connect(self.generate_test_spectrum)
        self.accumulation_timer = QTimer(self)
        self.accumulation_timer.setInterval(100)
        self.accumulation_timer.timeout.connect(self.refresh_accumulated)
        self.check_device()

    def write_log(self, s):
        self.log.appendPlainText(time.strftime("%H:%M:%S ") + s)

    def check_device(self):
        def run():
            try:
                ok, detail = hackrf.device_info()
            except Exception as e:
                ok, detail = False, str(e)
            self.bus.device.emit(ok, detail[:900])
        threading.Thread(target=run, daemon=True).start()

    def set_device(self, ok, detail):
        if self.test_mode:
            self.status.setText("● Тестовый источник активен")
            self.status.setStyleSheet("color:#55b9ee")
        elif ok:
            self.status.setText("● HackRF One подключён по USB")
            self.status.setStyleSheet("color:#2a7")
        else:
            self.status.setText("● HackRF One не найден в USB")
            self.status.setStyleSheet("color:#d44")
        self.info.setText(detail.replace("\\n", " | ")[:900])

    def toggle_sweep(self):
        if self.test_timer.isActive() or (self.sweep_proc and self.sweep_proc.poll() is None):
            self.stop_spectrum()
            return
        if self.hi.value() <= self.lo.value():
            QMessageBox.warning(self, "Диапазон", "Верхняя частота должна быть выше нижней.")
            return
        self.x, self.y, self.accumulated = [], [], []
        self.curve.setData([], [])
        self.zero_curve.setData([], [])
        self.plot.setXRange(self.lo.value(), self.hi.value(), padding=0)
        self.plot.setYRange(0, 40, padding=0)
        self.viewbox.user_y_zoomed = False
        self.test_mode = self.source.currentData() == "test"
        self.scan.setText("Остановить спектр")
        if self.test_mode:
            self.status.setText("● Тестовый источник активен")
            self.status.setStyleSheet("color:#55b9ee")
            self.write_log("Test spectrum started.")
            self.test_timer.start()
        else:
            try:
                self.sweep_proc = hackrf.sweep(
                    self.lo.value(), self.hi.value(), self.bin.value()
                )
                proc = self.sweep_proc
                def read_output():
                    batch, last_emit = [], time.monotonic()
                    try:
                        for line in proc.stdout:
                            batch.append(line.rstrip())
                            now = time.monotonic()
                            if now - last_emit >= 0.15:
                                self.bus.sweep_batch.emit(batch)
                                batch, last_emit = [], now
                        if batch:
                            self.bus.sweep_batch.emit(batch)
                        code = proc.wait()
                        self.bus.log.emit(f"Sweep process ended (code {code}).")
                    except Exception as exc:
                        self.bus.log.emit("Sweep read error: " + str(exc))
                    self.bus.log.emit("Spectrum reader finished.")
                threading.Thread(target=read_output, daemon=True).start()
                self.write_log(
                    f"Spectrum requested: {self.lo.value():.3f}–{self.hi.value():.3f} MHz."
                )
            except Exception as e:
                self.sweep_proc = None
                self.scan.setText("Получить спектр")
                QMessageBox.critical(self, "Спектр", str(e))
                return
        self.accumulation_timer.start()

    def stop_spectrum(self):
        self.test_timer.stop()
        self.accumulation_timer.stop()
        if self.sweep_proc and self.sweep_proc.poll() is None:
            self.sweep_proc.terminate()
        self.sweep_proc = None
        was_test = self.test_mode
        self.test_mode = False
        self.scan.setText("Получить спектр")
        if was_test:
            self.status.setText("● Тестовый источник остановлен")
            self.status.setStyleSheet("color:#55b9ee")
        self.write_log("Spectrum stopped.")

    def _add_spectrum(self, x, y):
        if len(x) == 0:
            return
        now = time.monotonic()
        self.accumulated.append((now, np.asarray(x, dtype=np.float32),
                                 np.asarray(y, dtype=np.float32)))
        self.refresh_accumulated()

    def refresh_accumulated(self):
        if not self.accumulated:
            return
        window = float(self.accumulation.currentData())
        cutoff = time.monotonic() - window
        self.accumulated = [item for item in self.accumulated if item[0] >= cutoff]
        if not self.accumulated:
            return
        xx = np.concatenate([item[1] for item in self.accumulated])
        yy = np.concatenate([item[2] for item in self.accumulated])
        inside = (xx >= self.lo.value()) & (xx <= self.hi.value())
        xx, yy = xx[inside], yy[inside]
        if not len(xx):
            return
        # Average repeated observations at the same frequency bins.
        order = np.argsort(xx)
        xx, yy = xx[order], yy[order]
        rounded = np.round(xx, 6)
        unique, inverse = np.unique(rounded, return_inverse=True)
        sums = np.bincount(inverse, weights=yy)
        counts = np.bincount(inverse)
        averaged = sums / np.maximum(counts, 1)
        # Normalize the measured noise floor to 0 dB; signals rise above it.
        floor = float(np.percentile(averaged, 20))
        relative = np.maximum(averaged - floor, 0.0)

        # Light Gaussian smoothing removes bin-to-bin jitter while retaining
        # narrow peaks. Edge padding avoids artificial dips at plot boundaries.
        if len(relative) >= 5:
            kernel_x = np.arange(-3, 4, dtype=np.float64)
            kernel = np.exp(-0.5 * (kernel_x / 1.15) ** 2)
            kernel /= kernel.sum()
            padded = np.pad(relative, (3, 3), mode="edge")
            display = np.convolve(padded, kernel, mode="valid")
        else:
            display = relative

        self.x, self.y = unique.tolist(), display.tolist()
        self.curve.setData(unique, display, skipFiniteCheck=True)
        self.zero_curve.setData(unique, np.zeros_like(unique), skipFiniteCheck=True)
        ymax = max(10.0, min(100.0, float(np.percentile(display, 99.5)) * 1.15 + 2))
        # Keep adapting the vertical scale until the user takes manual control.
        if not self.viewbox.user_y_zoomed:
            self.viewbox.setYRange(0, ymax, padding=0)
        # Keep the user-selected horizontal viewport; clamp data to the chosen band.
        xr = self.viewbox.viewRange()[0]
        if xr[0] < self.lo.value() or xr[1] > self.hi.value():
            self.viewbox.setXRange(self.lo.value(), self.hi.value(), padding=0)

    def parse_lines(self, lines):
        batch_x, batch_y = [], []
        for line in lines:
            try:
                row = next(csv.reader([line]))
                if len(row) < 7:
                    continue
                low, high, width = map(int, map(float, row[2:5]))
                values = [float(z) for z in row[6:] if z.strip()]
                if not values or width <= 0 or high <= low:
                    continue
                fx = (low + (np.arange(len(values)) + 0.5) * width) / 1e6
                batch_x.extend(fx.tolist())
                batch_y.extend(values)
            except (ValueError, TypeError, csv.Error):
                continue
        if batch_x:
            self._add_spectrum(batch_x, batch_y)

    def generate_test_spectrum(self):
        lo, hi = self.lo.value(), self.hi.value()
        step = max(self.bin.value() / 1e6, (hi - lo) / 6000, 0.002)
        x = np.arange(lo, hi, step, dtype=np.float32)
        if not len(x):
            return
        rng = np.random.default_rng(int(time.monotonic() * 10) % 100000)
        y = -92.0 + rng.normal(0, 1.15, len(x))
        self.test_phase += 0.15
        signals = [
            (1900.0, 1.2, 18.0, 2.0),
            (2400.0, 0.8, 24.0, 1.1),
            (3500.0, 0.10, 30.0, 0.0),
            (5800.0, 1.5, 21.0, 2.8),
        ]
        for center, width, level, pulse_rate in signals:
            active = pulse_rate == 0 or (np.sin(self.test_phase * pulse_rate) > 0.15)
            if active:
                y += level * np.exp(-0.5 * ((x - center) / width) ** 2)
        self._add_spectrum(x, y)

    def spectrum_hover(self, scene_pos):
        if self.curve.xData is None or len(self.x) < 2:
            return
        if not self.plot.sceneBoundingRect().contains(scene_pos):
            return
        point = self.viewbox.mapSceneToView(scene_pos)
        idx = int(np.argmin(np.abs(np.asarray(self.x) - point.x())))
        if idx >= len(self.x):
            return
        level = self.y[idx]
        if level < 5:
            return
        freq = self.x[idx]
        # Estimate temporal stability from repeated observations in the accumulation window.
        history = []
        for stamp, hx, hy in self.accumulated:
            if len(hx):
                j = int(np.argmin(np.abs(hx - freq)))
                if abs(float(hx[j]) - freq) <= 0.25:
                    history.append(float(hy[j]))
        behavior = "устойчивый/непрерывный профиль"
        if len(history) >= 3:
            spread = float(np.std(history))
            active = sum(value > 5 for value in history) / len(history)
            if spread >= 3.0 and active < 0.8:
                behavior = "изменяющийся или импульсный/пакетный профиль"
            elif spread >= 3.0:
                behavior = "заметно меняющийся во времени профиль"
        name = self.identify_signal(freq)
        QToolTip.showText(
            self.plot.mapToGlobal(self.plot.mapFromScene(scene_pos).toPoint()),
            f"{freq:.3f} МГц · +{level:.1f} дБ над шумом\\n{name}\\nПо накоплению: {behavior}"
        )

    @staticmethod
    def identify_signal(freq):
        bands = [
            (1850, 1990, "Возможна сотовая связь LTE/UMTS (диапазон около 1.8–1.9 ГГц)."),
            (2300, 2500, "Возможны Wi‑Fi 2.4 ГГц или другие ISM-устройства."),
            (3300, 3800, "Возможна связь 5G NR в диапазоне n78 или фиксированные радиолинии."),
            (5725, 5875, "Возможны Wi‑Fi 5 ГГц или устройства диапазона ISM."),
        ]
        for low, high, hint in bands:
            if low <= freq <= high:
                return hint + " Это ориентировочная классификация по частоте, не декодирование."
        return "Неизвестный сигнал: для определения нужны полоса, модуляция и временной профиль."

    def clear_band_selection(self):
        self.region.hide()
        self.record_button.setEnabled(False)
        self.selection.setText("Выделение полосы…")

    def update_band_selection(self, low, high, finished=False):
        low, high = max(self.lo.value(), low), min(self.hi.value(), high)
        if high <= low:
            self.region.hide()
            self.record_button.setEnabled(False)
            return
        self.region.setRegion((low, high))
        self.region.show()
        self.record_button.setEnabled(finished)
        self.selection.setText(
            f"Выделение: {low:.6f}–{high:.6f} МГц "
            f"(ширина {high-low:.6f} МГц)"
        )

    def menu(self, pos):
        menu = QMenu(self)
        action = menu.addAction("Записать выбранную полосу…")
        action.setEnabled(self.record_button.isEnabled())
        if menu.exec(self.plot.mapToGlobal(pos)) == action:
            self.record_band()

    def record_band(self):
        if not self.region.isVisible():
            QMessageBox.information(
                self, "Полоса не выбрана",
                "Сначала выдели полосу на спектре, удерживая Shift и левую кнопку мыши."
            )
            return
        low, high = self.region.getRegion()
        width = high - low
        if width <= 0:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Запись выбранной полосы")
        form = QFormLayout(dialog)
        center = QDoubleSpinBox()
        center.setRange(1, 6000)
        center.setDecimals(6)
        center.setValue((low + high) / 2)
        center.setSuffix(" MHz")
        rate = QComboBox()
        rates = (2, 4, 8, 10, 12, 16, 20)
        for r in rates:
            rate.addItem(f"{r} MS/s", r * 1000000)
        suggested = next((i for i, r in enumerate(rates) if r >= width * 1.25), 6)
        rate.setCurrentIndex(suggested)
        seconds = QDoubleSpinBox()
        seconds.setRange(0.1, 3600)
        seconds.setValue(10)
        fmt = QComboBox()
        fmt.addItems(["BIN", "PCM", "WAV"])
        lna = QSpinBox()
        lna.setRange(0, 40)
        lna.setValue(16)
        vga = QSpinBox()
        vga.setRange(0, 62)
        vga.setValue(16)
        form.addRow("Центр выбранной полосы", center)
        form.addRow("Частота дискретизации", rate)
        form.addRow("Длительность, секунд", seconds)
        form.addRow("Формат", fmt)
        form.addRow("RX LNA", lna)
        form.addRow("RX VGA", vga)
        hint = QLabel(
            f"Выделено {low:.6f}–{high:.6f} MHz. "
            "Для записи требуется, чтобы полоса помещалась в мгновенную полосу приёма."
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok |
            QDialogButtonBox.StandardButton.Cancel
        )
        form.addRow(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        sample_rate = rate.currentData()
        if width > sample_rate / 1e6 * 0.8:
            QMessageBox.warning(
                self, "Недостаточная полоса",
                "Выбранный диапазон слишком широк для выбранной частоты дискретизации. "
                "Уменьши ширину выделения или выбери более высокую частоту дискретизации."
            )
            return
        ext = [".bin", ".pcm", ".wav"][fmt.currentIndex()]
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить IQ-запись", "capture" + ext,
            f"{ext[1:].upper()} (*{ext})"
        )
        if not path:
            return
        target = Path(path)
        raw = target if ext != ".wav" else target.with_suffix(".iqtmp")
        try:
            proc = hackrf.record(
                int(center.value() * 1e6), sample_rate, seconds.value(),
                raw, lna.value(), vga.value()
            )
            self.write_log(
                f"Recording {low:.6f}–{high:.6f} MHz; center "
                f"{center.value():.6f} MHz at {sample_rate/1e6:g} MS/s."
            )
            def finish():
                output = proc.communicate()[0] or ""
                if proc.returncode:
                    self.bus.log.emit(
                        f"Recording failed (code {proc.returncode}): {output[-500:]}"
                    )
                    return
                try:
                    if ext == ".wav":
                        iq_to_wav(raw, target, sample_rate)
                        raw.unlink(missing_ok=True)
                    self.bus.log.emit("Recording finished: " + str(target))
                except Exception as exc:
                    self.bus.log.emit("Recording conversion error: " + str(exc))
            threading.Thread(target=finish, daemon=True).start()
        except Exception as e:
            QMessageBox.critical(self, "Запись", str(e))

    def closeEvent(self, e):
        self.stop_spectrum()
        self.tx.close()
        e.accept()


def main():
    app = QApplication(sys.argv)
    pg.setConfigOptions(antialias=True)
    window = Main()
    window.show()
    return app.exec()
