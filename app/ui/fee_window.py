"""Desktop fee ledger and basic setup/collection workflows."""
from datetime import date

from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import fee_service as fee
from app.database import SessionLocal
from app.fee_models import (
    AcademicYear,
    FeeComponent,
    FeePlan,
    MonthlyFeeCharge,
    StudentFeeAssignment,
)
from app.models import Student


class FeeWindow(QMainWindow):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("AMS — Fee Management"); self.resize(1050,650)
        root=QWidget(); self.setCentralWidget(root); layout=QVBoxLayout(root)
        bar=QHBoxLayout()
        actions=[("New academic year",self.new_year),("New fee plan",self.new_plan),("New fee version",self.new_version),("Add fee component",self.new_component),("Assign plan",self.assign_plan),("Generate monthly charges",self.generate),("Record payment",self.receive_payment),("Add discount",self.discount)]
        for title,fn in actions:
            button=QPushButton(title); button.clicked.connect(fn); bar.addWidget(button)
        layout.addLayout(bar); self.summary=QLabel(); layout.addWidget(self.summary)
        self.table=QTableWidget(0,9); self.table.setHorizontalHeaderLabels(["Student Code","Student","Father","Year","Month","Due","Charge","Paid","Balance / Status"]); self.table.setEditTriggers(QTableWidget.NoEditTriggers); self.table.setSelectionBehavior(QTableWidget.SelectRows); self.table.horizontalHeader().setStretchLastSection(True); layout.addWidget(self.table)
        self.refresh()
    def run_action(self,fn):
        try: fn(); self.refresh()
        except (fee.FeeError, ValueError, SQLAlchemyError) as exc: QMessageBox.warning(self,"Fee operation failed",str(exc))
    def refresh(self):
        data=fee.monthly_ledger(); totals=data["totals"]
        self.summary.setText(f"Total due {totals['amount_due']}  |  Discounts {totals['discounts']}  |  Paid {totals['paid']}  |  Balance {totals['balance']}  |  Unallocated credit {totals['unapplied_credit']}  |  Students {totals['student_count']}")
        self.rows=data["rows"]; self.table.setRowCount(len(self.rows))
        for r,row in enumerate(self.rows):
            vals=[row['student_code'],row['name'],row['father_name'],str(row['year']),str(row['month']),row['due_date'].isoformat(),str(row['amount_due']),str(row['paid']),f"{row['balance']} / {row['status']}"]
            for c,v in enumerate(vals): self.table.setItem(r,c,QTableWidgetItem(v))
    def choose(self,title,options):
        value,ok=QInputDialog.getItem(self,title,title,options,0,False)
        if not ok or not value: return None
        return value
    def new_year(self):
        name,ok=QInputDialog.getText(self,"Academic year","Name, e.g. 1405")
        if not ok:return
        start,ok=QInputDialog.getText(self,"Academic year","Start date (YYYY-MM-DD)",text=f"{date.today().year}-01-01")
        if not ok:return
        end,ok=QInputDialog.getText(self,"Academic year","End date (YYYY-MM-DD)",text=f"{date.today().year+1}-01-01")
        if not ok:return
        activate=QMessageBox.question(self,"Activate year?","Make this the active academic year?")==QMessageBox.Yes
        self.run_action(lambda:fee.create_academic_year(name,date.fromisoformat(start),date.fromisoformat(end),activate))
    def new_plan(self):
        with SessionLocal() as db: years=db.scalars(select(AcademicYear).order_by(AcademicYear.name)).all()
        selected=self.choose("Academic year",[f"{y.id}: {y.name}" for y in years])
        if not selected:return
        name,ok=QInputDialog.getText(self,"Fee plan","Plan name")
        if not ok:return
        grade,_=QInputDialog.getText(self,"Fee plan","Grade/program (optional)")
        self.run_action(lambda:fee.create_fee_plan(int(selected.split(":")[0]),name,grade))
    def new_version(self):
        with SessionLocal() as db:
            plans=db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True)).order_by(FeePlan.name,FeePlan.version_no)).all()
            labels=[f"{p.id}: {p.name} v{p.version_no} (AY {p.academic_year_id})" for p in plans]
        selected=self.choose("Base fee version",labels)
        if not selected:return
        plan_id=int(selected.split(":")[0])
        with SessionLocal() as db:
            components=db.scalars(select(FeeComponent).where(FeeComponent.fee_plan_id==plan_id,FeeComponent.is_active.is_(True))).all()
        changes={}
        for component in components:
            value,ok=QInputDialog.getText(self,"New fee version",f"{component.name} amount (current {component.amount})")
            if not ok:return
            changes[component.name]=value or str(component.amount)
        effective,ok=QInputDialog.getText(self,"New fee version","Effective first day YYYY-MM-DD")
        if not ok:return
        approver,ok=QInputDialog.getText(self,"New fee version","Approved by")
        if not ok:return
        with SessionLocal() as db: years=db.scalars(select(AcademicYear).order_by(AcademicYear.start_date.desc())).all()
        year=self.choose("Academic year",[f"{y.id}: {y.name}" for y in years])
        if not year:return
        year_id=int(year.split(":")[0])
        self.run_action(lambda:fee.create_fee_plan_version(plan_id,effective,changes,approver,year_id))
    def new_component(self):
        with SessionLocal() as db: plans=db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True))).all()
        selected=self.choose("Fee plan",[f"{p.id}: {p.name}" for p in plans])
        if not selected:return
        name,ok=QInputDialog.getText(self,"Fee component","Name (tuition, transport…)")
        if not ok:return
        amount,ok=QInputDialog.getText(self,"Fee component","Amount")
        if not ok:return
        frequency,ok=QInputDialog.getItem(self,"Frequency","Billing frequency",["MONTHLY","ONE_TIME"],0,False)
        if not ok:return
        self.run_action(lambda:fee.add_fee_component(int(selected.split(":")[0]),name,amount,frequency))
    def assign_plan(self):
        with SessionLocal() as db:
            students=db.scalars(select(Student).where(Student.status=="Active").order_by(Student.student_code)).all()
            plans=db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True))).all()
        student=self.choose("Student",[f"{s.student_id}: {s.student_code} — {s.first_name} {s.father_name}" for s in students])
        if not student:return
        plan=self.choose("Fee plan",[f"{p.id}: {p.name} (AY {p.academic_year_id})" for p in plans])
        if not plan:return
        start,ok=QInputDialog.getInt(self,"Assignment","First billing month (1–12)",1,1,12)
        if not ok:return
        end,ok=QInputDialog.getInt(self,"Assignment","Last billing month (1–12)",10,start,12)
        if not ok:return
        override,ok=QInputDialog.getText(self,"Assignment","Monthly amount override (blank uses plan component amount)")
        if not ok:return
        self.run_action(lambda:fee.assign_plan(int(student.split(":")[0]),int(plan.split(":")[0]),start,end,override or None))
    def generate(self):
        with SessionLocal() as db: assignments=db.scalars(select(StudentFeeAssignment).where(StudentFeeAssignment.is_active.is_(True))).all()
        selected=self.choose("Assignment",[f"{a.id}: student {a.student_id}, plan {a.fee_plan_id}, AY {a.academic_year_id}" for a in assignments])
        if not selected:return
        year,ok=QInputDialog.getInt(self,"Generate charges","Billing calendar year",date.today().year,2000,2200)
        if not ok:return
        self.run_action(lambda:QMessageBox.information(self,"Generated",f"Created {fee.generate_monthly_charges(int(selected.split(':')[0]),year)} charges."))
    def selected_ledger_row(self):
        idx=self.table.currentRow()
        if idx<0:
            QMessageBox.information(self,"Select charge","Choose a fee charge first.")
            return None
        row=self.rows[idx]
        with SessionLocal() as db:
            charge=db.get(MonthlyFeeCharge,row["charge_id"])
            if not charge: raise ValueError("Charge not found.")
            return row,charge.id,charge.student_fee_assignment_id
    def receive_payment(self):
        selected=self.selected_ledger_row()
        if selected is None:return
        row,charge_id,_=selected
        amount,ok=QInputDialog.getText(self,"Receive payment",f"Amount (remaining {row['balance']})")
        if not ok:return
        method,ok=QInputDialog.getItem(self,"Payment method","Method",["CASH","BANK","MOBILE","OTHER"],0,False)
        if not ok:return
        self.run_action(lambda:QMessageBox.information(self,"Receipt",fee.record_payment(row["student_id"],amount,{charge_id:amount},method)[1]))
    def discount(self):
        selected=self.selected_ledger_row()
        if selected is None:return
        _row,charge_id,assignment_id=selected
        amount,ok=QInputDialog.getText(self,"Discount","Amount")
        if not ok:return
        reason,ok=QInputDialog.getText(self,"Discount","Reason")
        if not ok:return
        approver,ok=QInputDialog.getText(self,"Discount","Approver name")
        if not ok:return
        self.run_action(lambda:fee.add_adjustment(assignment_id,amount,reason,"DISCOUNT",charge_id,approver))
