"""Student guardian and course enrollment dialog."""
from PySide6.QtWidgets import (
    QDialog,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import course_service
from app.database import SessionLocal
from app.models import Program, Student
from app.student_relations import (
    StudentRelationError,
    create_guardian,
    create_program,
    enroll_student,
    link_guardian,
    list_student_relationships,
)


class RelationsWindow(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("Guardians and courses"); self.resize(480,300)
        layout=QVBoxLayout(self); self.student_label=QLabel("Select a student to manage relationships")
        layout.addWidget(self.student_label)
        for title,fn in [("Select student",self.choose_student),("Add and link guardian",self.add_guardian),("Create program",self.add_program),("Enroll in Offering",self.enroll_in_offering),("Legacy enroll by Program",self.enroll),("View relationships",self.view)]:
            b=QPushButton(title); b.clicked.connect(fn); layout.addWidget(b)
        self.student_id=None
    def choose_student(self):
        with SessionLocal() as db: students=db.scalars(select(Student).order_by(Student.student_code)).all()
        item,ok=QInputDialog.getItem(self,"Student","Choose student",[f"{s.student_id}: {s.student_code} — {s.first_name} {s.father_name}" for s in students],0,False)
        if ok and item: self.student_id=int(item.split(":")[0]); self.student_label.setText(item)
    def add_guardian(self):
        if not self.student_id:return QMessageBox.information(self,"Choose student","Select the student first.")
        name,ok=QInputDialog.getText(self,"Guardian","Full name")
        if not ok:return
        phone,ok=QInputDialog.getText(self,"Guardian","Primary phone")
        if not ok:return
        relation,ok=QInputDialog.getText(self,"Guardian","Relationship (Father/Mother/Uncle…)")
        if not ok:return
        primary=QMessageBox.question(self,"Primary guardian?","Set as primary guardian?")==QMessageBox.Yes
        try: gid=create_guardian(name,phone); link_guardian(self.student_id,gid,relation,primary); QMessageBox.information(self,"Saved","Guardian linked.")
        except (StudentRelationError, SQLAlchemyError, ValueError) as e: QMessageBox.warning(self,"Could not save",str(e))
    def add_program(self):
        name,ok=QInputDialog.getText(self,"Program","Program name")
        if not ok:return
        plan,_=QInputDialog.getText(self,"Program","Plan/level (optional)")
        try: create_program(name,plan); QMessageBox.information(self,"Saved","Program created.")
        except (StudentRelationError, SQLAlchemyError, ValueError) as e: QMessageBox.warning(self,"Could not save",str(e))
    def enroll(self):
        if not self.student_id:return QMessageBox.information(self,"Choose student","Select the student first.")
        with SessionLocal() as db: programs=db.scalars(select(Program).where(Program.is_active==1)).all()
        item,ok=QInputDialog.getItem(self,"Enrollment","Choose program",[f"{p.program_id}: {p.program_name} — {p.plan_name or ''}" for p in programs],0,False)
        if not ok or not item:return
        start,ok=QInputDialog.getText(self,"Enrollment","Start date YYYY-MM-DD")
        if not ok:return
        end,ok=QInputDialog.getText(self,"Enrollment","End date YYYY-MM-DD (optional)")
        if not ok:return
        try: enroll_student(self.student_id,int(item.split(":")[0]),start,end or None); QMessageBox.information(self,"Saved","Student enrolled.")
        except (StudentRelationError, SQLAlchemyError, ValueError) as e: QMessageBox.warning(self,"Could not save",str(e))
    def enroll_in_offering(self):
        if not self.student_id:
            return QMessageBox.information(self,"Choose student","Select the student first.")
        try:
            offerings=course_service.list_offerings()
            values=[f"{o.class_id}: {o.class_code} — {o.section_name or o.batch_name or ''}" for o in offerings]
            if not values:
                return QMessageBox.information(self,"No Offerings","Create an active Offering and set its fee plan first.")
            item,ok=QInputDialog.getItem(self,"Enrollment","Choose active Offering",values,0,False)
            if not ok or not item:return
            start,ok=QInputDialog.getText(self,"Enrollment","Start date YYYY-MM-DD")
            if not ok:return
            enrollment_id=course_service.enroll_student_in_offering(self.student_id,int(item.split(":",1)[0]),start)
            QMessageBox.information(self,"Enrollment saved",f"Enrollment {enrollment_id} saved. It is now available for teacher assignment; no teacher was assigned automatically.")
        except (course_service.CourseManagementError, SQLAlchemyError, ValueError) as exc:
            QMessageBox.warning(self,"Cannot enroll",str(exc))
    def view(self):
        if not self.student_id:return QMessageBox.information(self,"Choose student","Select the student first.")
        data=list_student_relationships(self.student_id)
        guardians=[f"Guardian: {g.full_name} · {g.phone_primary} · {link.relationship or ''} {'(primary)' if link.is_primary else ''}" for g,link in data["guardians"]]
        courses=[f"Program: {p.program_name} · {p.plan_name or ''} · {en.enrollment_status} · {en.start_date}" for en,p in data["enrollments"]]
        QMessageBox.information(self,"Student relationships","\n".join(guardians+courses) or "No relationships recorded.")
