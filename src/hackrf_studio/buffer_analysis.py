import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal, QObject, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QFileDialog, QMessageBox, QDoubleSpinBox,
    QSpinBox, QFormLayout, QGroupBox, QScrollArea, QSizePolicy
)
from . import hackrf


def _metrics(iq, sample_rate, threshold_dbfs=-24.0):
    z = np.asarray(iq, dtype=np.complex64)
    amp = np.abs(z)
    smooth = max(1, min(256, int(sample_rate * 0.5e-6)))
    if smooth > 1 and len(amp):
        cs = np.cumsum(np.r_[0.0, amp], dtype=np.float64)
        left = np.maximum(0, np.arange(len(amp)) - smooth // 2)
        right = np.minimum(len(amp), left + smooth)
        env = ((cs[right] - cs[left]) / np.maximum(1, right-left)).astype(np.float32)
    else:
        env = amp
    floor = float(np.percentile(env, 20)) if len(env) else 0.0
    peak = float(np.percentile(env, 99.5)) if len(env) else 0.0
    threshold = float(10.0 ** (float(threshold_dbfs) / 20.0))
    active = env > threshold
    edges = np.diff(np.r_[False, active, False].astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    widths = (ends - starts) / sample_rate
    centers = (starts + ends) * 0.5 / sample_rate
    periods = np.diff(centers)
    return {"env": env, "starts": starts, "ends": ends, "widths": widths, "centers": centers, "periods": periods, "threshold": threshold, "threshold_dbfs": float(threshold_dbfs), "rms": float(np.sqrt(np.mean(amp * amp))) if len(amp) else 0.0, "peak": float(np.max(amp)) if len(amp) else 0.0, "floor": floor}


class BufferAnalysisWindow(QMainWindow):
    """Continuous IQ capture split into fixed-duration buffers and a five-plot inspector."""
    def __init__(self, low_mhz, high_mhz, parent=None, test_mode=False):
        super().__init__(parent)
        self.test_mode = bool(test_mode)
        self.test_timer = QTimer(self)
        self.test_timer.setInterval(100)
        self.test_timer.timeout.connect(self._generate_test_iq)
        self.test_counter = 0
        self.threshold_dbfs = -24.0
        self.low_mhz = float(low_mhz)
        self.high_mhz = float(high_mhz)
        self.center_hz = (self.low_mhz + self.high_mhz) * 0.5e6
        self.sample_rate = 20_000_000.0
        self.buffer_ms = 10.0
        self.lna, self.vga = 16, 16
        self.proc = None
        self.capture_thread = None
        self.stop_event = threading.Event()
        self.buffer_arrived.connect(self._add_table_row)
        self.capture_error.connect(lambda message: QMessageBox.critical(self, "Захват IQ", message))
        self.capture_stopped.connect(self._capture_stopped_ui)
        self.session_dir = Path(tempfile.mkdtemp(prefix="hackrf_buffers_"))
        self.buffers = []
        self.selected_iq = None
        self.selected_metrics = None
        self.setWindowTitle("HackRF — потоковый анализ буферов IQ")
        self.resize(1450, 1000)
        # Put the complete inspector on one vertical page. Fixed minimum plot
        # heights prevent Qt from squeezing five graphs into the initial viewport.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setCentralWidget(scroll)
        root = QWidget()
        root.setMinimumWidth(900)
        scroll.setWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 12, 18, 18)
        layout.setSpacing(12)

        settings = QGroupBox("Параметры захвата")
        form = QHBoxLayout(settings)
        self.center = QDoubleSpinBox(); self.center.setRange(1, 6000); self.center.setDecimals(6)
        self.center.setSuffix(" МГц"); self.center.setValue(self.center_hz / 1e6)
        self.rate = QDoubleSpinBox(); self.rate.setRange(2, 20); self.rate.setDecimals(3)
        self.rate.setSingleStep(1); self.rate.setDecimals(0); self.rate.setSuffix(" МГц"); self.rate.setValue(self._recommended_rate(self.high_mhz-self.low_mhz))
        self.threshold = QDoubleSpinBox(); self.threshold.setRange(-100, 0); self.threshold.setDecimals(1); self.threshold.setSuffix(" dBFS"); self.threshold.setValue(self.threshold_dbfs)
        self.threshold.valueChanged.connect(self._threshold_changed)
        self.buffer = QDoubleSpinBox(); self.buffer.setRange(.1, 1000); self.buffer.setDecimals(2)
        self.buffer.setSuffix(" мс"); self.buffer.setValue(10.0)
        self.start_button = QPushButton("Начать потоковый захват")
        self.start_button.clicked.connect(self.start_capture)
        self.stop_button = QPushButton("Остановить")
        self.stop_button.setEnabled(False); self.stop_button.clicked.connect(self.stop_capture)
        for label, widget in (("Центр", self.center), ("Sample rate", self.rate), ("Буфер", self.buffer), ("Порог", self.threshold)):
            form.addWidget(QLabel(label)); form.addWidget(widget)
        form.addWidget(self.start_button); form.addWidget(self.stop_button)
        layout.addWidget(settings)
        self.status = QLabel("Выделенный диапазон: %.6f–%.6f МГц. Буферы будут добавляться в таблицу по мере поступления." % (self.low_mhz, self.high_mhz))
        layout.addWidget(self.status)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["№", "Время от старта, с", "Длительность, мс", "RMS", "Пик", "Импульсов", "Средний PRI, мс"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(False)
        self.table.itemSelectionChanged.connect(self.load_selected_buffer)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(190)
        self.table.setMaximumHeight(260)
        layout.addWidget(self.table, 0)

        self.plots = []
        self.plot_items = []
        self.plot_modes = []
        self.plot_labels = []
        self.plot_specs = [
            ("Амплитуда огибающей", "Амплитуда IQ", "Время внутри буфера", "amp"),
            ("Длительность импульса", "Длительность, мкс", "Время начала импульса", "width"),
            ("Период повторения импульсов", "PRI, мкс", "Время", "pri"),
            ("Мгновенная частота в полосе", "Частота, МГц", "Время внутри буфера", "freq"),
            ("Внутриимпульсная фаза", "Фаза, рад", "Время внутри импульса", "phase"),
        ]
        for title, ylab, xlab, key in self.plot_specs:
            group = QGroupBox(title)
            gl = QVBoxLayout(group)
            bar = QHBoxLayout()
            desc = QLabel(title)
            mode = QPushButton("Палки")
            mode.setCheckable(True)
            mode.setChecked(False)
            mode.clicked.connect(lambda checked, k=key: self.set_plot_mode(k, checked))
            bar.addWidget(desc); bar.addStretch(1); bar.addWidget(QLabel("Вид:")); bar.addWidget(mode)
            gl.addLayout(bar)
            plot = pg.PlotWidget()
            plot.setMinimumHeight(350 if key == "amp" else 320)
            plot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.setMinimumHeight(405 if key == "amp" else 375)
            group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            plot.setBackground("#18232d"); plot.showGrid(x=True, y=True, alpha=.25)
            plot.setLabel("bottom", xlab, units=("мкс" if key == "phase" else "с")); plot.setLabel("left", ylab)
            plot.getAxis("bottom").enableAutoSIPrefix(False)
            plot.getAxis("left").enableAutoSIPrefix(False)
            gl.addWidget(plot)
            layout.addWidget(group, 0)
            self.plots.append(plot); self.plot_modes.append(mode); self.plot_labels.append(key)
            item = pg.PlotDataItem()
            plot.addItem(item); self.plot_items.append(item)
            if key == "amp":
                plot.scene().sigMouseClicked.connect(self.select_pulse_from_plot)

        self.threshold_line = pg.InfiniteLine(pos=10.0**(self.threshold_dbfs/20.0), angle=0, movable=True, pen=pg.mkPen("#ffb347", width=2))
        self.plots[0].addItem(self.threshold_line)
        self.threshold_line.sigPositionChanged.connect(self._threshold_line_changed)

        actions = QHBoxLayout()
        save = QPushButton("Сохранить сессию…"); save.clicked.connect(self.save_session)
        open_btn = QPushButton("Открыть сессию…"); open_btn.clicked.connect(self.open_session)
        actions.addWidget(save); actions.addWidget(open_btn); actions.addStretch(1)
        layout.addLayout(actions)
        layout.addStretch(1)

    @staticmethod
    def _recommended_rate(width_mhz):
        return next((r for r in (2, 4, 8, 10, 12, 16, 20) if width_mhz <= min(16.0, r*0.8)), 20)

    def _threshold_changed(self, value):
        self.threshold_dbfs = float(value)
        if hasattr(self, 'threshold_line'):
            self.threshold_line.blockSignals(True)
            self.threshold_line.setValue(10.0 ** (self.threshold_dbfs/20.0))
            self.threshold_line.blockSignals(False)
        if self.selected_iq is not None: self._reanalyze_selected()

    def _threshold_line_changed(self):
        db = float(np.clip(20*np.log10(max(1e-6, float(self.threshold_line.value()))), -100, 0))
        self.threshold.blockSignals(True); self.threshold.setValue(db); self.threshold.blockSignals(False)
        self.threshold_dbfs = db
        if self.selected_iq is not None: self._reanalyze_selected()

    def _reanalyze_selected(self):
        self.selected_metrics = _metrics(self.selected_iq, self.sample_rate, self.threshold_dbfs)
        row = self.table.currentRow()
        if 0 <= row < len(self.buffers):
            rec = self.buffers[row]
            rec['pulse_count'] = len(self.selected_metrics['widths'])
            rec['pri'] = float(np.mean(self.selected_metrics['periods'])) if len(self.selected_metrics['periods']) else None
            self.table.item(row, 5).setText(str(rec['pulse_count']))
            self.table.item(row, 6).setText('—' if rec['pri'] is None else f'{rec["pri"]*1000:.4f}')
        self.render_selected()

    def _generate_test_iq(self):
        rate = int(self.rate.value()*1e6)
        n = max(256, int(rate*self.buffer.value()/1000.0))
        t = (np.arange(n, dtype=np.float32) + self.test_counter*n) / rate
        phase = 2*np.pi*(0.17e6*t + 0.04e6*t*t/max(t[-1], 1e-6))
        gate = ((t % 0.002) < 0.00022).astype(np.float32)
        gate2 = (((t + 0.00035) % 0.0037) < 0.00012).astype(np.float32)
        env = 0.025 + 0.48*gate + 0.24*gate2
        rng = np.random.default_rng(self.test_counter + 1234)
        noise = (rng.normal(0, 0.012, n) + 1j*rng.normal(0, 0.012, n)).astype(np.complex64)
        iq = (env*np.exp(1j*phase)).astype(np.complex64) + noise
        raw = np.empty(n*2, dtype=np.int8)
        raw[0::2] = np.clip(np.real(iq)*127, -128, 127).astype(np.int8)
        raw[1::2] = np.clip(np.imag(iq)*127, -128, 127).astype(np.int8)
        self.test_counter += 1
        self._emit_buffer(len(self.buffers)+1, self.test_counter*self.buffer.value()/1000.0, raw)
    def start_capture(self):
        if self.test_mode:
            self.sample_rate = float(int(self.rate.value()*1e6)); self.center_hz = self.center.value()*1e6; self.buffer_ms = self.buffer.value()
            self.start_button.setEnabled(False); self.stop_button.setEnabled(True)
            self.status.setText('Тестовый IQ: синтетические импульсы; порог {} dBFS'.format(self.threshold_dbfs))
            self.test_timer.start(); self._generate_test_iq(); return
        if self.proc and self.proc.poll() is None:
            return
        rate = int(round(self.rate.value() * 1e6))
        width = self.high_mhz - self.low_mhz
        supported_rates = (2, 4, 8, 10, 12, 16, 20)
        if int(round(self.rate.value())) not in supported_rates or abs(self.rate.value() - round(self.rate.value())) > 1e-6:
            QMessageBox.warning(self, "Частота дискретизации", "HackRF поддерживает частоты дискретизации 2, 4, 8, 10, 12, 16 и 20 МГц (проверьте поддержку конкретной версии host tools).")
            return
        if width <= 0 or width > 16.0 or width > rate / 1e6 * .8:
            QMessageBox.warning(self, "Полоса", "Выбранная полоса не помещается с запасом в заданную частоту дискретизации. Увеличьте sample rate или сузьте полосу.")
            return
        self.center_hz = self.center.value() * 1e6
        self.sample_rate = float(rate)
        # Keep the originally selected RF band, not the wider instantaneous ADC span.
        self.buffer_ms = self.buffer.value()
        samples = int(round(rate * self.buffer_ms / 1000.0))
        if samples < 32:
            return
        raw_path = self.session_dir / "stream.iq"
        raw_path.unlink(missing_ok=True)
        try:
            self.proc = hackrf.record_stream(int(round(self.center_hz)), rate, raw_path, 16, 16)
        except Exception as exc:
            QMessageBox.critical(self, "HackRF", str(exc)); return
        self.stop_event.clear()
        self.start_button.setEnabled(False); self.stop_button.setEnabled(True)
        self.status.setText(f"Захват: {self.center_hz/1e6:.6f} МГц, {rate/1e6:.3f} МГц, {self.buffer_ms:g} мс на буфер. Полоса анализа: {self.low_mhz:.6f}–{self.high_mhz:.6f} МГц.")
        self.capture_thread = threading.Thread(target=self._read_stream, args=(raw_path, samples), daemon=True)
        self.capture_thread.start()

    def _read_stream(self, raw_path, samples_per_buffer):
        bytes_per_buffer = samples_per_buffer * 2  # interleaved signed int8 I,Q
        offset = 0
        index = len(self.buffers)
        started = time.monotonic()
        while not self.stop_event.is_set():
            try:
                size = raw_path.stat().st_size if raw_path.exists() else 0
                if size - offset >= bytes_per_buffer:
                    with raw_path.open("rb") as stream:
                        stream.seek(offset)
                        chunk = stream.read(bytes_per_buffer)
                    if len(chunk) == bytes_per_buffer:
                        offset += bytes_per_buffer
                        raw = np.frombuffer(chunk, dtype=np.int8).copy()
                        index += 1
                        self._emit_buffer(index, (index - 1) * self.buffer_ms / 1000.0, raw)
                        continue
                if self.proc and self.proc.poll() is not None:
                    break
                time.sleep(.003)
            except Exception as exc:
                self._emit_error(str(exc)); break
        # Drain complete trailing blocks after stopping.
        try:
            size = raw_path.stat().st_size if raw_path.exists() else 0
            while size - offset >= bytes_per_buffer:
                with raw_path.open("rb") as stream:
                    stream.seek(offset); chunk = stream.read(bytes_per_buffer)
                if len(chunk) != bytes_per_buffer: break
                offset += bytes_per_buffer
                raw = np.frombuffer(chunk, dtype=np.int8).copy()
                index += 1
                self._emit_buffer(index, (index - 1) * self.buffer_ms / 1000.0, raw)
                size = raw_path.stat().st_size
        except Exception:
            pass
        self._emit_stopped()

    def _emit_buffer(self, index, elapsed, raw_iq):
        # Persist compact native HackRF int8 IQ immediately. Heavy filtering and
        # analysis are deferred until the user selects a row in the table.
        name = f"buffer_{index:07d}.npy"
        path = self.session_dir / name
        np.save(path, np.asarray(raw_iq, dtype=np.int8), allow_pickle=False)
        i = raw_iq[0::2].astype(np.float32)
        q = raw_iq[1::2].astype(np.float32)
        amp2 = i*i + q*q
        record = {"index": index, "elapsed": elapsed, "duration": len(raw_iq)/2/self.sample_rate,
                  "rms": float(np.sqrt(np.mean(amp2))/128.0) if len(amp2) else 0.0,
                  "peak": float(np.sqrt(np.max(amp2))/128.0) if len(amp2) else 0.0,
                  "pulse_count": "—", "pri": None, "file": name}
        self.buffers.append(record)
        self.buffer_arrived.emit(record)

    buffer_arrived = Signal(object)
    capture_error = Signal(str)
    capture_stopped = Signal()

    def _emit_error(self, message):
        self.capture_error.emit(message)

    def _emit_stopped(self):
        self.capture_stopped.emit()

    def _add_table_row(self, record):
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = [record["index"], f'{record["elapsed"]:.6f}', f'{record["duration"]*1000:.3f}',
                  f'{record["rms"]:.5g}', f'{record["peak"]:.5g}', record["pulse_count"],
                  "—" if record["pri"] is None else f'{record["pri"]*1000:.4f}']
        for col, value in enumerate(values):
            self.table.setItem(row, col, QTableWidgetItem(str(value)))
        self.table.scrollToBottom()
        if row == 0:
            self.table.selectRow(0)

    def load_selected_buffer(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.buffers):
            return
        rec = self.buffers[row]
        try:
            raw = np.load(self.session_dir / rec["file"], allow_pickle=False).astype(np.int8)
            self.selected_iq = ((raw[0::2].astype(np.float32) + 1j * raw[1::2].astype(np.float32)) / 128.0).astype(np.complex64)
            # Apply a smooth digital passband matching the selected RF span.
            n = len(self.selected_iq)
            offsets = np.fft.fftfreq(n, d=1.0/self.sample_rate)
            half_bw = (self.high_mhz-self.low_mhz)*0.5e6
            transition = max(self.sample_rate*0.005, 1.0)
            absf = np.abs(offsets)
            mask = np.ones(n, dtype=np.float32)
            mask[absf > half_bw+transition] = 0.0
            edge = (absf > half_bw-transition) & (absf <= half_bw+transition)
            mask[edge] = .5*(1+np.cos(np.pi*(absf[edge]-(half_bw-transition))/(2*transition)))
            self.selected_iq = np.fft.ifft(np.fft.fft(self.selected_iq)*mask).astype(np.complex64)
            self.selected_metrics = _metrics(self.selected_iq, self.sample_rate, self.threshold_dbfs)
            rec["pulse_count"] = len(self.selected_metrics["widths"])
            rec["pri"] = float(np.mean(self.selected_metrics["periods"])) if len(self.selected_metrics["periods"]) else None
            self.table.item(row, 5).setText(str(rec["pulse_count"]))
            self.table.item(row, 6).setText("—" if rec["pri"] is None else f'{rec["pri"]*1000:.4f}')
            self.render_selected()
        except Exception as exc:
            self.status.setText("Ошибка загрузки буфера: " + str(exc))

    def render_selected(self):
        z = self.selected_iq
        m = self.selected_metrics
        n = len(z)
        stride = max(1, n // 12000)
        sample_t = np.arange(0, n, stride, dtype=np.float64) / self.sample_rate
        amp_x, amp_y = sample_t, m["env"][::stride]
        # Pulse duration points. If no pulses are detected, show the continuously
        # accumulated duration from the start of this buffer at each decimated sample.
        if len(m["widths"]):
            width_x = m["starts"] / self.sample_rate
            width_y = m["widths"] * 1e6
        else:
            # Continuous-wave / non-pulsed capture: show one sample-duration
            # point at every time position instead of inventing pulse widths.
            width_x = sample_t
            width_y = np.full_like(sample_t, 1e6 / self.sample_rate)
        # PRI is defined only between pulse centers; no fabricated values for CW.
        if len(m["periods"]):
            pri_x = m["centers"][1:]
            pri_y = m["periods"] * 1e6
        else:
            pri_x, pri_y = np.array([]), np.array([])
        # Estimate frequency from a linear fit to unwrapped baseband phase.
        # This is much less noisy than differentiating adjacent samples and
        # preserves 10 ms frequency dwells / LFM ramps.
        window = max(512, int(self.sample_rate * 100e-6))
        window = min(window, max(512, len(z)//2))
        hop = max(1, window//4)
        freq_x_list, freq_list = [], []
        for begin in range(0, max(1, len(z)-window+1), hop):
            part = z[begin:begin+window]
            if len(part) < 16:
                continue
            ph = np.unwrap(np.angle(part)).astype(np.float64)
            # Linear phase slope (rad/sample), least-squares, local frequency.
            xx = np.arange(len(ph), dtype=np.float64)
            xx -= xx.mean()
            ph -= ph.mean()
            denom = float(np.dot(xx, xx))
            slope = float(np.dot(xx, ph) / denom) if denom else np.nan
            estimate = self.center_hz/1e6 + slope*self.sample_rate/(2*np.pi*1e6)
            freq_list.append(estimate)
            freq_x_list.append((begin + (len(part)-1)*0.5)/self.sample_rate)
        freq_x = np.asarray(freq_x_list, dtype=np.float64)
        freq_y = np.asarray(freq_list, dtype=np.float64)
        freq_y[(freq_y < self.low_mhz) | (freq_y > self.high_mhz)] = np.nan
        self._set_data("amp", amp_x, amp_y)
        self.threshold_line.setValue(10.0 ** (self.threshold_dbfs/20.0))
        self._set_data("width", width_x, width_y)
        self._set_data("pri", pri_x, pri_y)
        self._set_data("freq", freq_x, freq_y)
        self._select_phase_pulse(0)

    def _set_data(self, key, x, y):
        idx = self.plot_labels.index(key)
        item = self.plot_items[idx]
        if key == "phase":
            # Phase is a continuous waveform, not a cloud of disconnected dots.
            item.setData(np.asarray(x), np.asarray(y), pen=pg.mkPen(120,220,255,230,width=2), symbol=None, connect="finite")
            return
        if key == "freq":
            # Frequency is a dwell/step parameter, so draw a true staircase
            # rather than disconnected noisy point samples.
            x = np.asarray(x, dtype=np.float64)
            y = np.asarray(y, dtype=np.float64)
            valid = np.isfinite(y)
            x, y = x[valid], y[valid]
            if len(x) > 1:
                mids = (x[:-1] + x[1:]) * 0.5
                sx = np.r_[x[0], np.repeat(mids, 2), x[-1]]
                sy = np.repeat(y, 2)
                item.setData(sx, sy, pen=pg.mkPen(190,195,202,210,width=2), symbol=None, connect="finite")
            elif len(x) == 1:
                item.setData(x, y, pen=None, symbol="o", symbolSize=4)
            else:
                item.setData([], [])
            return
        if self.plot_modes[idx].isChecked():
            if len(x):
                base = float(np.nanmin(y))
                xx = np.repeat(x, 3); yy = np.column_stack((np.full(len(y), base), y, np.full(len(y), np.nan))).ravel()
                item.setData(xx, yy, pen=pg.mkPen(190,195,202,170,width=1), symbol=None, connect="finite")
        else:
            item.setData(x, y, pen=None, symbol="o", symbolSize=3,
                         symbolBrush=pg.mkBrush(190,195,202,170), symbolPen=None)

    def set_plot_mode(self, key, checked):
        if self.selected_iq is not None:
            self.render_selected()

    def select_pulse_from_plot(self, event):
        if self.selected_metrics is None or event.button() != Qt.MouseButton.LeftButton:
            return
        idx = self.plot_labels.index("amp")
        t = self.plots[idx].plotItem.vb.mapSceneToView(event.scenePos()).x()
        self._select_phase_pulse(t)

    def _select_phase_pulse(self, t):
        z = self.selected_iq
        m = self.selected_metrics
        if z is None: return
        if len(m["starts"]):
            pulse_idx = int(np.argmin(np.abs(m["centers"] - t)))
            start, end = int(m["starts"][pulse_idx]), int(m["ends"][pulse_idx])
        else:
            # For continuous or stepped-FM signals there is no pulse gate:
            # show the complete buffer so the phase curvature is visible.
            start, end = 0, len(z)
        if end <= start: return
        pulse = z[start:end]
        stride = max(1, len(pulse)//20000)
        # CRITICAL: unwrap at the original sample rate BEFORE decimation.
        # Unwrapping an already decimated signal aliases the phase whenever
        # the phase advance between displayed points exceeds pi.
        phase_full = np.unwrap(np.angle(pulse).astype(np.float64))
        phase_full -= phase_full[0]  # remove arbitrary initial phase only
        phase = phase_full[::stride]
        x = np.arange(len(phase), dtype=np.float64) * stride / self.sample_rate * 1e6
        self._set_data("phase", x, phase)

    def save_session(self):
        directory = QFileDialog.getExistingDirectory(self, "Выберите папку для сохранения сессии")
        if not directory: return
        target = Path(directory) / "HackRF_Buffer_Analysis"
        try:
            target.mkdir(parents=True, exist_ok=True)
            for rec in self.buffers:
                shutil.copy2(self.session_dir / rec["file"], target / rec["file"])
            manifest = {"version": 1, "center_hz": self.center_hz, "sample_rate": self.sample_rate,
                        "buffer_ms": self.buffer_ms, "low_mhz": self.low_mhz, "high_mhz": self.high_mhz,
                        "buffers": self.buffers}
            (target / "session.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            QMessageBox.information(self, "Сохранение", f"Сохранено буферов: {len(self.buffers)}\n{target}")
        except Exception as exc:
            QMessageBox.critical(self, "Сохранение", str(exc))

    def open_session(self):
        path = QFileDialog.getOpenFileName(self, "Открыть сессию", "", "Сессия HackRF (session.json)")[0]
        if not path: return
        try:
            manifest_path = Path(path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.stop_capture()
            self.session_dir = manifest_path.parent
            self.center_hz = float(manifest["center_hz"])
            self.sample_rate = float(manifest["sample_rate"])
            self.buffer_ms = float(manifest["buffer_ms"])
            self.buffers = list(manifest["buffers"])
            self.center.setValue(self.center_hz/1e6); self.rate.setValue(self.sample_rate/1e6)
            self.buffer.setValue(self.buffer_ms)
            self.low_mhz = float(manifest.get("low_mhz", self.center_hz/1e6-self.sample_rate/2e6))
            self.high_mhz = float(manifest.get("high_mhz", self.center_hz/1e6+self.sample_rate/2e6))
            self.table.setRowCount(0)
            for rec in self.buffers: self._add_table_row(rec)
            if self.buffers: self.table.selectRow(0)
            self.status.setText(f"Сессия загружена: {len(self.buffers)} буферов.")
        except Exception as exc:
            QMessageBox.critical(self, "Открытие сессии", str(exc))

    def stop_capture(self):
        self.test_timer.stop()
        self.stop_event.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.stop_button.setEnabled(False)
        self.start_button.setEnabled(True)

    def _capture_stopped_ui(self):
        self.stop_button.setEnabled(False); self.start_button.setEnabled(True)
        self.status.setText(f"Захват остановлен. Буферов: {len(self.buffers)}")

    def closeEvent(self, event):
        self.stop_capture()
        event.accept()
