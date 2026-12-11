import sys, csv, time, threading, tempfile, os, wave
from pathlib import Path
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal, QObject
from PySide6.QtWidgets import *
from . import hackrf
from .formats import iq_to_wav, wav_to_iq

class Bus(QObject):
    line = Signal(str)
    device = Signal(bool, str)
    log = Signal(str)

class TxWindow(QMainWindow):
    def __init__(self, log):
        super().__init__(); self.log = log; self.proc = None; self.tmp = None
        self.setWindowTitle("HackRF Spectrum Studio — Signal Transmitter"); self.resize(520, 400)
        w = QWidget(); f = QFormLayout(w); self.setCentralWidget(w)
        self.file = QLineEdit(); b = QPushButton("Browse…"); b.clicked.connect(self.pick)
        row = QHBoxLayout(); row.addWidget(self.file); row.addWidget(b); h=QWidget(); h.setLayout(row); f.addRow("IQ file",h)
        self.freq=QDoubleSpinBox(); self.freq.setRange(1,6000); self.freq.setDecimals(6); self.freq.setValue(433.92); self.freq.setSuffix(" MHz")
        self.rate=QComboBox()
        for x in (2,4,8,10,12,16,20): self.rate.addItem(f"{x} MS/s",x*1000000)
        self.gain=QSpinBox(); self.gain.setRange(0,47); self.gain.setValue(0)
        self.confirm=QCheckBox("I am authorized to transmit and use a shielded test setup / dummy load.")
        f.addRow("Center frequency",self.freq); f.addRow("Sample rate",self.rate); f.addRow("TX VGA gain",self.gain); f.addRow(self.confirm)
        start=QPushButton("START TRANSMISSION"); start.clicked.connect(self.start); stop=QPushButton("STOP"); stop.clicked.connect(self.stop)
        f.addRow(start); f.addRow(stop)
        note=QLabel("HackRF is half-duplex. Do not transmit into public networks or use this application to cause interference."); note.setWordWrap(True); f.addRow(note)
    def pick(self):
        p,_=QFileDialog.getOpenFileName(self,"Select IQ file","","IQ (*.bin *.pcm *.wav)")
        if p:self.file.setText(p)
    def start(self):
        if not self.confirm.isChecked(): QMessageBox.warning(self,"Confirmation","Confirm lawful use and a shielded test setup."); return
        src=Path(self.file.text())
        if not src.is_file(): QMessageBox.warning(self,"File","Select an existing IQ file."); return
        if self.proc and self.proc.poll() is None: return
        try:
            if src.suffix.lower()==".wav":
                fd,name=tempfile.mkstemp(suffix=".bin"); os.close(fd); rate=wav_to_iq(src,Path(name)); self.tmp=Path(name); src=self.tmp
                if rate != self.rate.currentData(): raise ValueError(f"WAV sample rate is {rate}; select matching rate.")
            if QMessageBox.question(self,"Final confirmation","Transmit only into a dummy load or shielded test enclosure. Start now?") != QMessageBox.Yes:return
            self.proc=hackrf.transmit(int(self.freq.value()*1e6),self.rate.currentData(),src,self.gain.value())
            self.log("TX started.")
        except Exception as e: QMessageBox.critical(self,"TX",str(e))
    def stop(self):
        if self.proc and self.proc.poll() is None:self.proc.terminate()
        self.log("TX stopped.")
    def closeEvent(self,e): self.stop(); e.accept()

class Main(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("HackRF Spectrum Studio"); self.resize(1250,800)
        self.bus=Bus(); self.bus.line.connect(self.parse_line); self.bus.device.connect(self.set_device); self.bus.log.connect(self.write_log)
        self.proc=None; self.x=[]; self.y=[]; self.tx=TxWindow(self.write_log)
        c=QWidget(); self.setCentralWidget(c); v=QVBoxLayout(c)
        top=QHBoxLayout(); self.status=QLabel("● USB: checking…"); top.addWidget(self.status); self.info=QLabel(); top.addWidget(self.info,1)
        tx=QPushButton("Open transmitter window"); tx.clicked.connect(self.tx.show); top.addWidget(tx); v.addLayout(top)
        controls=QHBoxLayout(); self.lo=QSpinBox(); self.lo.setRange(1,5999); self.lo.setValue(1); self.hi=QSpinBox(); self.hi.setRange(2,6000); self.hi.setValue(6000)
        self.bin=QSpinBox(); self.bin.setRange(2445,50000000); self.bin.setValue(100000)
        self.scan=QPushButton("Start sweep"); self.scan.clicked.connect(self.toggle_sweep)
        for label,widget in (("From MHz",self.lo),("To MHz",self.hi),("Bin Hz",self.bin)): controls.addWidget(QLabel(label)); controls.addWidget(widget)
        controls.addWidget(self.scan); v.addLayout(controls)
        self.plot=pg.PlotWidget(); self.plot.setBackground("#101820"); self.plot.showGrid(x=True,y=True,alpha=.3)
        self.plot.setLabel("bottom","Frequency","MHz"); self.plot.setLabel("left","Power","dBFS")
        self.curve=self.plot.plot([],[],pen=pg.mkPen("#4de0b5",width=1))
        self.region=pg.LinearRegionItem([100,110]); self.plot.addItem(self.region); self.plot.setContextMenuPolicy(Qt.CustomContextMenu); self.plot.customContextMenuRequested.connect(self.menu)
        v.addWidget(self.plot,1); self.selection=QLabel("Drag the shaded region; right-click the plot to record the selected band."); v.addWidget(self.selection)
        self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(100); v.addWidget(self.log)
        self.timer=QTimer(self); self.timer.timeout.connect(self.check_device); self.timer.start(2000); self.check_device()
    def write_log(self,s): self.log.appendPlainText(time.strftime("%H:%M:%S ")+s)
    def check_device(self):
        def run():
            try: ok,detail=hackrf.device_info()
            except Exception as e: ok,detail=False,str(e)
            self.bus.device.emit(ok,detail[:300])
        threading.Thread(target=run,daemon=True).start()
    def set_device(self,ok,detail):
        self.status.setText("● HackRF connected" if ok else "● HackRF disconnected")
        self.status.setStyleSheet("color:#2a7" if ok else "color:#d44"); self.info.setText(detail.replace("\n"," | ")[:240])
    def toggle_sweep(self):
        if self.proc and self.proc.poll() is None: self.proc.terminate(); self.proc=None; self.scan.setText("Start sweep"); return
        if self.hi.value()<=self.lo.value(): QMessageBox.warning(self,"Range","Upper frequency must exceed lower."); return
        try:
            self.x=[]; self.y=[]; self.proc=hackrf.sweep(self.lo.value(),self.hi.value(),self.bin.value()); self.scan.setText("Stop sweep")
            def read():
                for line in self.proc.stdout:
                    self.bus.line.emit(line.rstrip())
            threading.Thread(target=read,daemon=True).start()
            self.write_log("Sweep started.")
        except Exception as e: QMessageBox.critical(self,"Sweep",str(e))
    def parse_line(self,line):
        try:
            r=next(csv.reader([line]))
            if len(r)<7:return
            # hackrf_sweep CSV: date,time,low,high,bin_width,num_samples,power...
            low,high,width=map(int,map(float,r[2:5])); vals=[float(z) for z in r[6:] if z.strip()]
            if not vals:return
            fx=(low+(np.arange(len(vals))+.5)*width)/1e6
            self.x.extend(fx.tolist()); self.y.extend(vals)
            if len(self.x)>180000:self.x=self.x[-120000:]; self.y=self.y[-120000:]
            self.curve.setData(self.x,self.y)
            a,b=self.region.getRegion(); self.selection.setText(f"Selected {a:.4f}–{b:.4f} MHz")
        except Exception: pass
    def menu(self,pos):
        m=QMenu(self); a=m.addAction("Record selected band…")
        if m.exec(self.plot.mapToGlobal(pos))==a:self.record_band()
    def record_band(self):
        a,b=self.region.getRegion(); width=b-a
        if width<=0:return
        d=QDialog(self); d.setWindowTitle("Band recording settings"); f=QFormLayout(d)
        center=QDoubleSpinBox(); center.setRange(1,6000); center.setDecimals(6); center.setValue((a+b)/2)
        rate=QComboBox()
        rates=(2,4,8,10,12,16,20)
        for r in rates:rate.addItem(f"{r} MS/s",r*1000000)
        rate.setCurrentIndex(next((i for i,r in enumerate(rates) if r>=width*1.1),6))
        seconds=QDoubleSpinBox(); seconds.setRange(.1,3600); seconds.setValue(10)
        fmt=QComboBox(); fmt.addItems(["BIN","PCM","WAV"])
        lna=QSpinBox(); lna.setRange(0,40); lna.setValue(16); vga=QSpinBox(); vga.setRange(0,62); vga.setValue(16)
        for label,w in (("Center MHz",center),("Sample rate",rate),("Duration seconds",seconds),("Format",fmt),("RX LNA",lna),("RX VGA",vga)):f.addRow(label,w)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); f.addRow(buttons); buttons.accepted.connect(d.accept); buttons.rejected.connect(d.reject)
        if d.exec()!=QDialog.Accepted:return
        fs=rate.currentData()
        if width>fs/1e6*.9:QMessageBox.warning(self,"Bandwidth","Selected band exceeds usable instantaneous bandwidth.");return
        ext=[".bin",".pcm",".wav"][fmt.currentIndex()]
        path,_=QFileDialog.getSaveFileName(self,"Save IQ capture","capture"+ext,f"{ext[1:].upper()} (*{ext})")
        if not path:return
        target=Path(path); raw=target if ext!=".wav" else target.with_suffix(".iqtmp")
        try:
            p=hackrf.record(int(center.value()*1e6),fs,seconds.value(),raw,lna.value(),vga.value())
            self.write_log(f"Recording {center.value():.6f} MHz at {fs/1e6:g} MS/s")
            def finish():
                p.wait()
                try:
                    if ext==".wav":iq_to_wav(raw,target,fs);raw.unlink(missing_ok=True)
                    self.bus.log.emit("Recording finished: "+str(target))
                except Exception as e:self.bus.log.emit("Recording conversion error: "+str(e))
            threading.Thread(target=finish,daemon=True).start()
        except Exception as e:QMessageBox.critical(self,"Record",str(e))
    def closeEvent(self,e):
        if self.proc and self.proc.poll() is None:self.proc.terminate()
        self.tx.close();e.accept()

def main():
    app=QApplication(sys.argv); pg.setConfigOptions(antialias=True); w=Main();w.show();return app.exec()
