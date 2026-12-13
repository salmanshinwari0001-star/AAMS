"""Minimal offline PySide6 student register UI."""
import sqlite3
import sys

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.exc import SQLAlchemyError

from app.backup_service import BackupError, create_backup, restore_backup
from app.database import initialize_database
from app.photo_service import PhotoError, current_photo_path, set_current_photo
from app.student_service import (
    ValidationError,
    deactivate_student,
    save_student,
    search_students,
)
from app.ui.fee_window import FeeWindow
from app.ui.relations_window import RelationsWindow


class StudentForm(QDialog):
    def __init__(self,parent=None,record=None):
        super().__init__(parent); self.setWindowTitle("Student details"); self.setMinimumWidth(420)
        form=QFormLayout(self); self.fields={}
        specs=[("first_name","First name"),("last_name","Last name"),("father_name","Father name"),("grandfather_name","Grandfather name"),("phone","Phone"),("email","Email"),("province","Province"),("district","District"),("address","Address"),("notes","Notes")]
        for key,label in specs:
            widget=QLineEdit(); self.fields[key]=widget; form.addRow(label,widget)
        self.dob=QDateEdit(); self.dob.setCalendarPopup(True); self.dob.setSpecialValueText("Not set"); self.dob.setDate(QDate(1900,1,1)); self.dob.setMinimumDate(QDate(1900,1,1)); self.dob.setMaximumDate(QDate.currentDate()); form.addRow("Date of birth",self.dob)
        self.gender=QComboBox(); self.gender.addItems(["","Male","Female","Other"]); form.addRow("Gender",self.gender)
        self.admission=QDateEdit(); self.admission.setCalendarPopup(True); self.admission.setDate(QDate.currentDate()); form.addRow("Admission date",self.admission)
        self.photo_source=None
        photo_row=QHBoxLayout(); self.photo_preview=QLabel("No photo selected"); self.photo_preview.setFixedSize(96,96); self.photo_preview.setScaledContents(True); photo_row.addWidget(self.photo_preview)
        choose=QPushButton("Choose photo…"); choose.clicked.connect(self.choose_photo); photo_row.addWidget(choose); form.addRow("Profile photo",photo_row)
        buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if record:
            for k,w in self.fields.items(): w.setText(getattr(record,k) or "")
            self.gender.setCurrentText(record.gender or "")
            if record.date_of_birth:
                d=QDate.fromString(record.date_of_birth,"yyyy-MM-dd")
                if d.isValid(): self.dob.setDate(d)
            d=QDate.fromString(record.admission_date,"yyyy-MM-dd")
            if d.isValid(): self.admission.setDate(d)
            current=current_photo_path(record.student_id)
            if current: self._show_photo(str(current))
    def choose_photo(self):
        path,_=QFileDialog.getOpenFileName(self,"Choose student photo","","Images (*.jpg *.jpeg *.png *.webp)")
        if path: self.photo_source=path; self._show_photo(path)
    def _show_photo(self,path):
        from PySide6.QtGui import QPixmap
        pixmap=QPixmap(path)
        if not pixmap.isNull(): self.photo_preview.setPixmap(pixmap)
    def values(self):
        result={k:w.text() for k,w in self.fields.items()}; result["gender"]=self.gender.currentText() or None
        result["date_of_birth"]=None if self.dob.date()==self.dob.minimumDate() else self.dob.date().toString("yyyy-MM-dd")
        result["admission_date"]=self.admission.date().toString("yyyy-MM-dd"); return result

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle("Adeeb Management System — Students"); self.resize(1000,620)
        root=QWidget(); self.setCentralWidget(root); layout=QVBoxLayout(root)
        bar=QHBoxLayout(); self.search=QLineEdit(); self.search.setPlaceholderText("Search code, name, father name, phone…"); self.search.textChanged.connect(self.refresh); bar.addWidget(self.search)
        self.inactive=QCheckBox("Include inactive"); self.inactive.setChecked(True); self.inactive.stateChanged.connect(self.refresh); bar.addWidget(self.inactive)
        for label,fn in [("Add student",self.add_student),("Edit selected",self.edit_student),("Deactivate",self.deactivate),("Guardians / courses",self.open_relations),("Fee management",self.open_fees),("Backup / restore",self.backup_restore)]: 
            b=QPushButton(label); b.clicked.connect(fn); bar.addWidget(b)
        layout.addLayout(bar); self.table=QTableWidget(0,6); self.table.setHorizontalHeaderLabels(["Code","Name","Father name","Phone","Admission date","Status"]); self.table.setEditTriggers(QTableWidget.NoEditTriggers); self.table.setSelectionBehavior(QTableWidget.SelectRows); self.table.setColumnWidth(0,150); self.table.horizontalHeader().setStretchLastSection(True); layout.addWidget(self.table); self.refresh()
    def refresh(self,*_):
        self.rows=search_students(self.search.text(),self.inactive.isChecked()); self.table.setRowCount(len(self.rows))
        for r,s in enumerate(self.rows):
            for c,v in enumerate([s.student_code," ".join(x for x in (s.first_name,s.last_name) if x),s.father_name,s.phone or "",s.admission_date,s.status]): self.table.setItem(r,c,QTableWidgetItem(v))
    def selected(self):
        row=self.table.currentRow()
        if row<0: QMessageBox.information(self,"Select student","Choose a student first."); return None
        return self.rows[row]
    def add_student(self):
        dlg=StudentForm(self)
        if dlg.exec(): self._active_form=dlg; self.commit(dlg.values())
    def edit_student(self):
        student=self.selected()
        if not student:return
        dlg=StudentForm(self,student)
        if dlg.exec(): self._active_form=dlg; self.commit(dlg.values(),student.student_id)
    def commit(self,data,student_id=None):
        try:
            saved_id,_=save_student(data,student_id)
            if self._active_form.photo_source:
                set_current_photo(saved_id,self._active_form.photo_source)
            self.refresh()
        except (ValidationError, PhotoError, SQLAlchemyError, OSError, ValueError) as e: QMessageBox.warning(self,"Cannot save",str(e))
    def deactivate(self):
        s=self.selected()
        if not s:return
        if QMessageBox.question(self,"Deactivate",f"Mark {s.student_code} inactive?")==QMessageBox.Yes:
            try: deactivate_student(s.student_id); self.refresh()
            except ValidationError as e: QMessageBox.warning(self,"Cannot deactivate",str(e))

    def backup_restore(self):
        action,ok=QInputDialog.getItem(self,"Backup / restore","Choose action",["Create backup","Restore backup"],0,False)
        if not ok:return
        if action=="Create backup":
            path,_=QFileDialog.getSaveFileName(self,"Save AMS backup","ams-backup.zip","ZIP archive (*.zip)")
            if not path:return
            try: create_backup(path); QMessageBox.information(self,"Backup complete",f"Saved backup to {path}")
            except (BackupError, OSError, sqlite3.Error) as exc: QMessageBox.warning(self,"Backup failed",str(exc))
        else:
            path,_=QFileDialog.getOpenFileName(self,"Choose AMS backup","","ZIP archive (*.zip)")
            if not path:return
            if QMessageBox.question(self,"Restore backup","This replaces the local database and photo/audio files. Continue?")!=QMessageBox.Yes:return
            try: restore_backup(path); QMessageBox.information(self,"Restore complete","Restart AMS to use the restored data.")
            except (BackupError, OSError, sqlite3.Error) as exc: QMessageBox.warning(self,"Restore failed",str(exc))
    def open_relations(self):
        self.relations_window=RelationsWindow(self); self.relations_window.show()
    def open_fees(self):
        self.fee_window=FeeWindow(self); self.fee_window.show()

def run():
    initialize_database(); app=QApplication(sys.argv); window=MainWindow(); window.show(); sys.exit(app.exec())
