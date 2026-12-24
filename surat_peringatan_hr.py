"""Pengelolaan surat peringatan karyawan oleh HR."""
from PySide6.QtCore import Qt, QDate
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QDateEdit, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)


class SuratPeringatanDialog(QDialog):
    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self.be = backend
        self.setWindowTitle("Surat Peringatan Karyawan")
        self.resize(760, 650)
        root = QVBoxLayout(self)
        form = QFormLayout()
        self.employee = QLineEdit()
        self.employee.setPlaceholderText("Ketik nama atau ID karyawan untuk mencari…")
        self.employee_by_uid = {}
        self.employee_uid_by_label = {}
        try:
            employees = self.be.employees()
            for uid, e in sorted(employees.items(), key=lambda x: str(x[1].get("name") or "").lower()):
                if e.get("status") in ("active", "leave"):
                    label = f"{e.get('name') or uid} · {e.get('employeeId') or uid}"
                    self.employee_by_uid[uid] = label
                    self.employee_uid_by_label[label] = uid
        except Exception as exc:
            QMessageBox.warning(self, "Surat Peringatan", f"Gagal memuat karyawan: {exc}")
        labels = sorted(self.employee_uid_by_label.keys(), key=str.lower)
        completer = QCompleter(labels, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        self.employee.setCompleter(completer)
        self.kind = QComboBox(); self.kind.addItems(["SP1", "SP2", "SP3"])
        self.number = QLineEdit(); self.number.setMaxLength(80); self.number.setPlaceholderText("Nomor surat resmi")
        self.date = QDateEdit(QDate.currentDate()); self.date.setCalendarPopup(True); self.date.setDisplayFormat("yyyy-MM-dd")
        self.reason = QLineEdit(); self.reason.setMaxLength(1000); self.reason.setPlaceholderText("Alasan penerbitan")
        self.notes = QPlainTextEdit(); self.notes.setPlaceholderText("Keterangan tambahan (opsional)")
        form.addRow("Karyawan", self.employee); form.addRow("Jenis", self.kind)
        form.addRow("Nomor surat", self.number); form.addRow("Tanggal terbit", self.date)
        form.addRow("Alasan", self.reason); form.addRow("Keterangan", self.notes)
        root.addLayout(form)
        issue = QPushButton("Terbitkan surat peringatan")
        issue.clicked.connect(self.issue)
        root.addWidget(issue)
        root.addWidget(QLabel("Riwayat surat peringatan"))
        self.list = QListWidget(); root.addWidget(self.list, 1)
        buttons = QHBoxLayout()
        refresh = QPushButton("Muat ulang"); refresh.clicked.connect(self.load)
        retract = QPushButton("Cabut surat terpilih")
        retract.clicked.connect(self.retract)
        buttons.addWidget(refresh); buttons.addWidget(retract); buttons.addStretch()
        root.addLayout(buttons)
        self.load()

    def load(self):
        self.list.clear()
        try:
            for row in self.be.warning_letters():
                status = str(row.get("status") or "issued").upper()
                label = (f"{row.get('tanggalTerbit', '')} · {row.get('jenis', '')} · "
                         f"{row.get('employeeName', row.get('uid', ''))} · "
                         f"{row.get('nomorSurat', '')} · {status}")
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, row.get("$id"))
                item.setToolTip(f"Alasan: {row.get('alasan', '')}\nKeterangan: {row.get('keterangan', '')}\n"
                                f"Penerbit: {row.get('issuedByName', '')}\n"
                                f"Alasan pencabutan: {row.get('retractionReason', '')}")
                self.list.addItem(item)
        except Exception as exc:
            QMessageBox.warning(self, "Surat Peringatan", f"Gagal memuat riwayat: {exc}")

    def issue(self):
        uid = self.employee_uid_by_label.get(self.employee.text().strip())
        if not uid:
            QMessageBox.warning(self, "Surat Peringatan", "Pilih nama karyawan dari daftar hasil pencarian. Ketik beberapa karakter lalu pilih nama yang sesuai.")
            return
        if QMessageBox.question(self, "Konfirmasi", "Terbitkan surat peringatan resmi untuk karyawan ini?") != QMessageBox.Yes:
            return
        try:
            result = self.be.issue_warning_letter(uid, self.kind.currentText(), self.number.text(),
                                                  self.date.date().toString("yyyy-MM-dd"), self.reason.text(),
                                                  self.notes.toPlainText())
        except Exception as exc:
            QMessageBox.warning(self, "Surat Peringatan", str(exc))
            return
        self.number.clear(); self.reason.clear(); self.notes.clear(); self.load()
        message = "Surat berhasil diterbitkan."
        if not result.get("notification_sent", False):
            message += " Namun notifikasi personal gagal dikirim; status kegagalan dicatat di audit dan perlu ditindaklanjuti HR."
        else:
            message += " Notifikasi personal berhasil dibuat."
        QMessageBox.information(self, "Surat Peringatan", message)

    def retract(self):
        item = self.list.currentItem()
        if item is None:
            return
        from PySide6.QtWidgets import QInputDialog
        reason, ok = QInputDialog.getText(self, "Cabut surat", "Alasan pencabutan:")
        if not ok:
            return
        if QMessageBox.question(self, "Konfirmasi", "Surat tidak dihapus; statusnya akan dicatat sebagai dicabut. Lanjutkan?") != QMessageBox.Yes:
            return
        try:
            self.be.retract_warning_letter(item.data(Qt.UserRole), reason)
        except Exception as exc:
            QMessageBox.warning(self, "Surat Peringatan", str(exc))
        self.load()
