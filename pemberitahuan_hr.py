"""Kirim pemberitahuan perusahaan ke aplikasi Portal BR."""
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)
from PySide6.QtCore import Qt


class PemberitahuanDialog(QDialog):
    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.be = backend
        self.setWindowTitle("Pemberitahuan")
        self.resize(620, 520)
        lay = QVBoxLayout(self)
        self.judul = QLineEdit()
        self.judul.setPlaceholderText("Judul pemberitahuan")
        self.judul.setMaxLength(120)
        self.isi = QPlainTextEdit()
        self.isi.setPlaceholderText("Isi pemberitahuan untuk seluruh karyawan aktif")
        lay.addWidget(self.judul)
        lay.addWidget(self.isi)
        kirim = QPushButton("Kirim ke semua karyawan")
        kirim.setAutoDefault(False)
        kirim.clicked.connect(self.kirim)
        lay.addWidget(kirim)
        lay.addWidget(QLabel("Sudah terkirim"))
        self.daftar = QListWidget()
        lay.addWidget(self.daftar)
        bawah = QHBoxLayout()
        bawah.addStretch()
        hapus = QPushButton("Hapus yang dipilih")
        hapus.setAutoDefault(False)
        hapus.clicked.connect(self.hapus)
        bawah.addWidget(hapus)
        lay.addLayout(bawah)
        self.muat()

    def muat(self):
        self.daftar.clear()
        try:
            for r in self.be.notifications():
                item = QListWidgetItem(f"{str(r.get('waktu', ''))[:16].replace('T', ' ')}  ·  {r.get('judul', '')}")
                item.setData(Qt.UserRole, r["$id"])
                item.setToolTip(r.get("isi", ""))
                self.daftar.addItem(item)
        except Exception as exc:
            QMessageBox.warning(self, "Pemberitahuan", f"Gagal memuat: {exc}")

    def kirim(self):
        if QMessageBox.question(self, "Kirim", "Kirim pemberitahuan ini ke semua karyawan?") != QMessageBox.Yes:
            return
        try:
            self.be.send_notification(self.judul.text(), self.isi.toPlainText())
        except Exception as exc:
            QMessageBox.warning(self, "Pemberitahuan", str(exc))
            return
        self.judul.clear()
        self.isi.clear()
        self.muat()

    def hapus(self):
        item = self.daftar.currentItem()
        if item is None:
            return
        if QMessageBox.question(self, "Hapus", "Hapus pemberitahuan ini?") != QMessageBox.Yes:
            return
        try:
            self.be.delete_notification(item.data(Qt.UserRole))
        except Exception as exc:
            QMessageBox.warning(self, "Pemberitahuan", str(exc))
        self.muat()
