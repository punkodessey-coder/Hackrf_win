import math
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
    QLabel, QPushButton, QComboBox, QDoubleSpinBox, QSpinBox, QMessageBox,
    QCheckBox
)

from . import hackrf

C0 = 299_792_458.0


class RadarWindow(QMainWindow):
    """Pulse-echo radar demonstrator. A single HackRF operates sequentially TX then RX."""
    result_ready = Signal(object)
    error_ready = Signal(str)
    status_ready = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("HackRF Spectrum Studio — РЛС")
        self.resize(1120, 820)
        self._busy = False
        self._worker = None
        self._tmpdir = Path(tempfile.mkdtemp(prefix="hackrf_radar_"))
        self.result_ready.connect(self._show_result)
        self.error_ready.connect(self._show_error)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        mode_box = QGroupBox("Режим работы")
        mode_row = QHBoxLayout(mode_box)
        self.mode = QComboBox()
        self.mode.addItem("Симулятор", "sim")
        self.mode.addItem("Один HackRF One: TX → RX", "radio")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        mode_row.addWidget(QLabel("Источник"))
        mode_row.addWidget(self.mode, 1)
        layout.addWidget(mode_box)

        settings = QGroupBox("Параметры зондирования")
        form = QFormLayout(settings)
        self.center = QDoubleSpinBox()
        self.center.setRange(1, 6000); self.center.setDecimals(6)
        self.center.setValue(433.92); self.center.setSuffix(" МГц")
        self.rate = QComboBox()
        for value in (2, 4, 8, 10, 12, 16, 20):
            self.rate.addItem(f"{value} MS/s", value)
        self.rate.setCurrentText("8 MS/s")
        self.pulse_us = QDoubleSpinBox()
        self.pulse_us.setRange(5, 500); self.pulse_us.setDecimals(1)
        self.pulse_us.setValue(20); self.pulse_us.setSuffix(" мкс")
        self.rx_ms = QDoubleSpinBox()
        self.rx_ms.setRange(0.1, 1000); self.rx_ms.setDecimals(2)
        self.rx_ms.setValue(20); self.rx_ms.setSuffix(" мс")
        self.gain = QSpinBox()
        self.gain.setRange(0, 47); self.gain.setValue(0)
        self.lna = QSpinBox()
        self.lna.setRange(0, 40); self.lna.setValue(16)
        self.vga = QSpinBox()
        self.vga.setRange(0, 62); self.vga.setValue(20)
        self.deadtime = QDoubleSpinBox()
        self.deadtime.setRange(0, 10_000_000); self.deadtime.setDecimals(2)
        self.deadtime.setValue(0); self.deadtime.setSuffix(" мкс")
        self.target_range = QDoubleSpinBox()
        self.target_range.setRange(1, 100_000); self.target_range.setValue(1500)
        self.target_range.setSuffix(" м")
        self.target_speed = QDoubleSpinBox()
        self.target_speed.setRange(-5000, 5000); self.target_speed.setValue(0)
        self.target_speed.setSuffix(" м/с")
        self.echo_db = QDoubleSpinBox()
        self.echo_db.setRange(-100, 0); self.echo_db.setValue(-18); self.echo_db.setSuffix(" дБ")
        self.noise_db = QDoubleSpinBox()
        self.noise_db.setRange(-120, -10); self.noise_db.setValue(-65); self.noise_db.setSuffix(" dBFS")
        for label, widget in (
            ("Центральная частота", self.center), ("Частота дискретизации", self.rate),
            ("Длительность импульса", self.pulse_us), ("Окно приёма", self.rx_ms),
            ("TX VGA", self.gain), ("RX LNA", self.lna), ("RX VGA", self.vga),
            ("Компенсация задержки TX→RX", self.deadtime),
            ("Дальность цели (симулятор)", self.target_range),
            ("Скорость цели (симулятор)", self.target_speed),
            ("Уровень эха (симулятор)", self.echo_db), ("Шум (симулятор)", self.noise_db),
        ):
            form.addRow(label, widget)
        layout.addWidget(settings)

        self.radio_warning = QLabel(
            "Реальный режим — экспериментальный последовательный TX→RX. HackRF не принимает во время передачи. "
            "Между завершением TX и запуском RX есть задержка Windows/USB/host-tool (обычно намного больше самого импульса), "
            "поэтому слепая зона может составлять километры и более. Нет аппаратной метки времени; ручная компенсация "
            "не превращает это в точный радар. Проверять только на экранированном кабельном стенде с аттенюатором."
        )
        self.radio_warning.setWordWrap(True)
        self.radio_warning.setStyleSheet("color:#d99b42")
        layout.addWidget(self.radio_warning)

        controls = QHBoxLayout()
        self.confirm = QCheckBox("Подтверждаю: только экранированный/кабельный стенд с аттенюатором и допустимая частота")
        self.confirm.setChecked(False)
        controls.addWidget(self.confirm, 1)
        self.measure = QPushButton("Передать импульс и принять эхо")
        self.measure.clicked.connect(self.measure_once)
        controls.addWidget(self.measure)
        layout.addLayout(controls)

        self.status = QLabel("Готово. Выберите симулятор или экспериментальный режим HackRF.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.status_ready.connect(self.status.setText)

        self.plot = pg.PlotWidget()
        self.plot.setBackground("#18232d")
        self.plot.showGrid(x=True, y=True, alpha=.3)
        self.plot.setLabel("bottom", "Время после начала приёма", units="мкс")
        self.plot.setLabel("left", "Амплитуда IQ", units="отн.")
        self.plot.addLegend()
        self.tx_curve = self.plot.plot([], [], pen=pg.mkPen("#55aaff", width=1.5), name="TX: форма импульса")
        self.rx_curve = self.plot.plot([], [], pen=pg.mkPen("#e5c15b", width=1.2), name="RX: огибающая")
        self.plot.getAxis("bottom").enableAutoSIPrefix(False)
        layout.addWidget(self.plot, 1)

        self.result = QLabel("Дальность: —")
        self.result.setStyleSheet("font-size:18px;font-weight:600")
        layout.addWidget(self.result)
        self._mode_changed()

    def _mode_changed(self, *_):
        real = self.mode.currentData() == "radio"
        for widget in (self.gain, self.lna, self.vga, self.deadtime):
            widget.setEnabled(real)
        for widget in (self.target_range, self.target_speed, self.echo_db, self.noise_db):
            widget.setEnabled(not real)
        self.confirm.setEnabled(real)
        self.radio_warning.setVisible(real)
        self.measure.setText("TX → RX: выполнить измерение" if real else "Запустить симуляцию")
        self.status.setText("Экспериментальный режим одного HackRF: сначала TX, затем RX." if real
                            else "Симулятор: задайте дальность цели и запустите измерение.")

    def measure_once(self):
        if self._busy:
            return
        if self.mode.currentData() == "sim":
            self._simulate()
            return
        if not self.confirm.isChecked():
            QMessageBox.warning(self, "Безопасность", "Подтвердите экранированный/кабельный стенд и допустимость испытания.")
            return
        rate = int(self.rate.currentData())
        pulse_samples = max(16, int(rate * 1e6 * self.pulse_us.value() * 1e-6))
        rx_samples = int(rate * 1e6 * self.rx_ms.value() * 1e-3)
        if pulse_samples >= rx_samples:
            QMessageBox.warning(self, "Параметры", "Окно приёма должно быть длиннее зондирующего импульса.")
            return
        if QMessageBox.question(
            self, "Подтверждение передачи",
            "Будет выполнена передача короткого тестового импульса, затем приём. "
            "Используйте только экранированный или кабельный тракт с достаточным ослаблением. Продолжить?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._busy = True
        self.measure.setEnabled(False)
        self.status.setText("TX: передача короткого импульса… затем переключение на RX.")
        args = {
            "center_hz": int(self.center.value() * 1e6), "rate": rate * 1_000_000,
            "pulse_samples": pulse_samples, "rx_samples": rx_samples,
            "rx_seconds": self.rx_ms.value() / 1000.0, "gain": self.gain.value(),
            "lna": self.lna.value(), "vga": self.vga.value(),
            "deadtime_us": self.deadtime.value(), "pulse_us": self.pulse_us.value(),
        }
        self._worker = threading.Thread(target=self._radio_capture, args=(args,), daemon=True)
        self._worker.start()

    def _radio_capture(self, args):
        tx_path = self._tmpdir / "radar_tx.iq"
        rx_path = self._tmpdir / "radar_rx.iq"
        try:
            n = args["pulse_samples"]
            # Complex baseband burst with a short smooth raised-cosine envelope.
            k = np.arange(n, dtype=np.float64)
            edge = max(2, min(n // 4, int(args["rate"] * 1e6 * 2e-6)))
            env = np.ones(n, dtype=np.float64)
            ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(edge) / edge)
            env[:edge] = ramp
            env[-edge:] = ramp[::-1]
            tone = np.exp(2j * np.pi * 100_000.0 * k / (args["rate"] * 1e6))
            z = 0.55 * env * tone
            iq = np.empty(n * 2, dtype=np.int8)
            iq[0::2] = np.clip(np.real(z) * 127, -127, 127).astype(np.int8)
            iq[1::2] = np.clip(np.imag(z) * 127, -127, 127).astype(np.int8)
            tx_path.write_bytes(iq.tobytes())
            rx_path.unlink(missing_ok=True)

            tx = hackrf.transmit(args["center_hz"], args["rate"], tx_path, args["gain"])
            tx_out, _ = tx.communicate(timeout=20)
            if tx.returncode:
                raise RuntimeError("TX завершился с ошибкой: " + (tx_out or "")[-600:])

            # RX begins only after the TX process has exited. This software/USB
            # turnaround is not hardware-timestamped and must be measured externally.
            rx = hackrf.record(args["center_hz"], args["rate"], args["rx_seconds"],
                               rx_path, args["lna"], args["vga"])
            rx_out, _ = rx.communicate(timeout=args["rx_seconds"] + 30)
            if rx.returncode:
                raise RuntimeError("RX завершился с ошибкой: " + (rx_out or "")[-600:])
            raw = np.fromfile(rx_path, dtype=np.int8)
            if raw.size < 4096:
                raise RuntimeError("Приёмный IQ-файл пуст или слишком мал.")
            if raw.size % 2:
                raw = raw[:-1]
            zrx = (raw[0::2].astype(np.float32) + 1j * raw[1::2].astype(np.float32)) / 128.0
            self.result_ready.emit({
                "kind": "radio", "iq": zrx.astype(np.complex64), "rate": args["rate"],
                "deadtime_us": args["deadtime_us"], "pulse_us": args["pulse_us"],
            })
        except Exception as exc:
            self.error_ready.emit(str(exc))
        finally:
            self._busy = False
            self.status_ready.emit("Измерительный цикл завершён.")

    def _simulate(self):
        rate = int(self.rate.currentData()) * 1e6
        duration = self.rx_ms.value() * 1e-3
        n = max(2048, min(2_000_000, int(rate * duration)))
        t = np.arange(n, dtype=np.float64) / rate
        distance = self.target_range.value()
        delay = 2 * distance / C0
        pulse = self.pulse_us.value() * 1e-6
        noise = 10 ** (self.noise_db.value() / 20) / math.sqrt(2)
        rng = np.random.default_rng()
        z = noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        start = int(round(delay * rate))
        width = max(4, int(round(pulse * rate)))
        if start + width < n:
            idx = np.arange(width)
            ramp = max(2, min(width // 4, 32))
            env = np.ones(width)
            if ramp * 2 < width:
                edge = 0.5 - 0.5 * np.cos(np.pi * np.arange(ramp) / ramp)
                env[:ramp] = edge
                env[-ramp:] = edge[::-1]
            phase = np.exp(2j * np.pi * 100_000 * idx / rate)
            echo = (10 ** (self.echo_db.value() / 20)) * env * phase
            z[start:start + width] += echo
        self._render(z, rate, delay, 0.0, "sim")

    def _render(self, z, rate, delay_s, deadtime_s, kind):
        amp = np.abs(z)
        smooth_n = max(1, int(rate * 0.5e-6))
        if smooth_n > 1:
            kernel = np.ones(smooth_n, dtype=np.float32) / smooth_n
            env = np.convolve(amp, kernel, mode="same")
        else:
            env = amp
        noise_floor = float(np.percentile(env, 20))
        peak_level = float(np.max(env)) if len(env) else 0.0
        threshold = noise_floor + max((peak_level - noise_floor) * .35, 1e-7)
        active = env > threshold
        edges = np.diff(np.r_[False, active, False].astype(np.int8))
        starts = np.flatnonzero(edges == 1)
        ends = np.flatnonzero(edges == -1)
        if len(starts):
            peak_idx = int(starts[np.argmax([np.max(env[a:b]) for a, b in zip(starts, ends)])])
            measured_from_rx = peak_idx / rate
            corrected = measured_from_rx + deadtime_s
            distance = corrected * C0 / 2
            delay_label = f"{corrected*1e6:.3f} мкс"
            range_label = f"{distance:.1f} м"
            quality = "эхо-кандидат найдено по порогу огибающей"
        else:
            distance = None
            delay_label = "не обнаружено"
            range_label = "—"
            quality = "превышение порога не найдено"
        stride = max(1, len(env) // 20000)
        x = np.arange(0, len(env), stride) / rate * 1e6
        self.rx_curve.setData(x, env[::stride])
        tx_n = max(8, int(self.pulse_us.value() * 1e-6 * rate))
        tx_x = np.arange(tx_n) / rate * 1e6
        tx_env = np.ones(tx_n)
        self.tx_curve.setData(tx_x, tx_env)
        self.plot.setLabel("bottom", "Время после начала приёма", units="мкс")
        if kind == "sim":
            self.status.setText(f"Симуляция: задержка {delay_label}; {quality}.")
            self.result.setText(f"Расчётная дальность: {range_label}   |   Задержка: {delay_label}")
        else:
            self.status.setText(
                f"RX обработан: {quality}. Оценка относится к началу RX и зависит от ручной компенсации "
                "неизмеренной задержки Windows/USB/TX→RX; ближняя зона может быть полностью слепой."
            )
            self.result.setText(
                f"Оценка дальности от начала RX: {range_label}   |   задержка: {delay_label}"
            )
        self.plot.enableAutoRange()

    def _show_error(self, message):
        self._busy = False
        self.measure.setEnabled(True)
        QMessageBox.critical(self, "РЛС — ошибка", message)
        self.status.setText("Измерение не выполнено.")

    def _show_result(self, data):
        self.measure.setEnabled(True)
        if data["kind"] == "radio":
            self._render(data["iq"], data["rate"], 0, data["deadtime_us"] * 1e-6, "radio")

    def closeEvent(self, event):
        event.accept()
