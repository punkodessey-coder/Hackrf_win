import sys
import csv
import time
import threading
import tempfile
import os
import wave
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
    """Shift + left-drag creates a frequency selection; normal drags keep plot navigation."""
    def __init__(self, selection_callback):
        super().__init__()
        self.selection_callback = selection_callback
        self._band_drag = False
        self._start_x = None

    def mouseDragEvent(self, ev, axis=None):
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if ev.button() == Qt.MouseButton.LeftButton and shift:
            if ev.isStart():
                self._band_drag = True
                self._start_x = self.mapSceneToView(ev.buttonDownScenePos()).x()
            if self._band_drag:
                current_x = self.mapSceneToView(ev.scenePos()).x()
                if ev.isFinish():
                    self._band_drag = False
                    lo, hi = sorted((self._start_x, current_x))
                    if hi - lo > 0.001:
                        self.selection_callback(lo, hi)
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
        tx.clicked.connect(self.tx.show)
        top.addWidget(tx)
        v.addLayout(top)

        spectrum_box = QGroupBox("Спектр — получить по запросу")
        controls = QHBoxLayout(spectrum_box)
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
        self.scan = QPushButton("Получить спектр")
        self.scan.clicked.connect(self.toggle_sweep)
        for label, widget in (
            ("Начало, MHz", self.lo),
            ("Конец, MHz", self.hi),
            ("Шаг, Hz", self.bin),
        ):
            controls.addWidget(QLabel(label))
            controls.addWidget(widget)
        controls.addWidget(self.scan)
        v.addWidget(spectrum_box)

        self.viewbox = BandViewBox(self.set_band_selection)
        self.plot = pg.PlotWidget(viewBox=self.viewbox)
        self.plot.setBackground("#101820")
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setLabel("bottom", "Frequency", units="MHz")
        self.plot.setLabel("left", "Power", units="dBFS")
        self.curve = self.plot.plot(
            [], [], pen=pg.mkPen("#4de0b5", width=1),
            antialias=False, connect="finite"
        )
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setClipToView(True)
        self.region = pg.LinearRegionItem(
            [100, 110], brush=pg.mkBrush(70, 160, 255, 45),
            pen=pg.mkPen("#64aaff", width=1)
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
        if ok:
            self.status.setText("● HackRF One подключён по USB")
            self.status.setStyleSheet("color:#2a7")
        else:
            self.status.setText("● HackRF One не найден в USB")
            self.status.setStyleSheet("color:#d44")
        self.info.setText(detail.replace("\\n", " | ")[:900])

    def toggle_sweep(self):
        if self.sweep_proc and self.sweep_proc.poll() is None:
            self.sweep_proc.terminate()
            self.sweep_proc = None
            self.scan.setText("Получить спектр")
            self.write_log("Spectrum stopped.")
            return
        if self.hi.value() <= self.lo.value():
            QMessageBox.warning(
                self, "Диапазон", "Верхняя частота должна быть выше нижней."
            )
            return
        try:
            self.x = []
            self.y = []
            self.curve.setData([], [])
            self.plot.setXRange(self.lo.value(), self.hi.value(), padding=0)
            self.sweep_proc = hackrf.sweep(
                self.lo.value(), self.hi.value(), self.bin.value()
            )
            proc = self.sweep_proc
            self.scan.setText("Остановить спектр")
            def read_output():
                # Read continuously off the GUI thread, but avoid flooding Qt
                # with one queued event for every CSV line.
                batch = []
                last_emit = time.monotonic()
                try:
                    for line in proc.stdout:
                        batch.append(line.rstrip())
                        now = time.monotonic()
                        if len(batch) >= 32 or now - last_emit >= 0.12:
                            self.bus.sweep_batch.emit(batch)
                            batch = []
                            last_emit = now
                    if batch:
                        self.bus.sweep_batch.emit(batch)
                    code = proc.wait()
                    self.bus.log.emit(f"Sweep process ended (code {code}).")
                except Exception as exc:
                    self.bus.log.emit("Sweep read error: " + str(exc))
            threading.Thread(target=read_output, daemon=True).start()
            self.write_log(
                f"Spectrum requested: {self.lo.value():.3f}–"
                f"{self.hi.value():.3f} MHz, bin {self.bin.value()} Hz."
            )
        except Exception as e:
            self.sweep_proc = None
            self.scan.setText("Получить спектр")
            QMessageBox.critical(self, "Спектр", str(e))

    def parse_lines(self, lines):
        """Parse a batch of hackrf_sweep CSV rows and repaint once per batch."""
        batch_x = []
        batch_y = []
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
                # hackrf_sweep may emit startup/status lines that are not CSV data.
                continue

        if not batch_x:
            return

        self.x.extend(batch_x)
        self.y.extend(batch_y)
        # Bound memory and plotting cost during long-running sweeps.
        if len(self.x) > 120000:
            self.x = self.x[-80000:]
            self.y = self.y[-80000:]

        x = np.asarray(self.x, dtype=np.float32)
        y = np.asarray(self.y, dtype=np.float32)
        order = np.argsort(x)
        self.curve.setData(x[order], y[order], skipFiniteCheck=True)

    def set_band_selection(self, low, high):
        low, high = max(1.0, low), min(6000.0, high)
        if high <= low:
            return
        self.region.setRegion((low, high))
        self.region.show()
        self.record_button.setEnabled(True)
        self.selection.setText(
            f"Выбрана полоса: {low:.6f}–{high:.6f} MHz "
            f"(ширина {high-low:.6f} MHz)."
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
        if self.sweep_proc and self.sweep_proc.poll() is None:
            self.sweep_proc.terminate()
        self.tx.close()
        e.accept()


def main():
    app = QApplication(sys.argv)
    pg.setConfigOptions(antialias=True)
    window = Main()
    window.show()
    return app.exec()
