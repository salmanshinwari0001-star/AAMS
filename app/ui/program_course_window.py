"""PySide6 catalog/offering UI; writes go through course_service."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app import course_service as svc
from app.database import SessionLocal
from app.fee_models import FeePlan


class ProgramCourseWindow(QDialog):
    def __init__(self,parent=None):
        super().__init__(parent); self.setWindowTitle("Programs, Courses and Offerings"); self.resize(950,600)
        root=QVBoxLayout(self); tabs=QTabWidget(); root.addWidget(tabs)
        self.program_table=self._tab(tabs,"Programs",["Code","Program","Category","Status"],[("Add",self.add_program),("Deactivate",self.deactivate_program)])
        self.course_table=self._tab(tabs,"Courses",["Code","Course","Program","Duration","Status"],[("Add",self.add_course),("Add level",self.add_level)])
        self.offering_table=self._tab(tabs,"Offerings",["Code","Section","Course","Dates","Capacity","Status"],[("Add",self.add_offering),("Schedule",self.add_schedule),("Assign teacher",self.assign_teacher),("Set fee plan",self.set_fee_plan),("New shift",self.add_shift),("New term",self.add_term),("New room",self.add_room)])
        self.refresh()
    def _tab(self,tabs,title,headers,actions):
        page=QWidget(); layout=QVBoxLayout(page); table=QTableWidget(0,len(headers)); table.setHorizontalHeaderLabels(headers); table.setSelectionBehavior(QTableWidget.SelectRows); table.setEditTriggers(QTableWidget.NoEditTriggers); table.horizontalHeader().setStretchLastSection(True); layout.addWidget(table)
        bar=QHBoxLayout()
        for label,fn in actions:
            b=QPushButton(label); b.clicked.connect(fn); bar.addWidget(b)
        layout.addLayout(bar); tabs.addTab(page,title); return table
    @staticmethod
    def _set(table,row,col,value,identifier=None):
        item=QTableWidgetItem(str(value or ""))
        if identifier is not None:item.setData(Qt.UserRole,identifier)
        table.setItem(row,col,item)
    @staticmethod
    def _id(table):
        row=table.currentRow(); item=table.item(row,0) if row>=0 else None
        return item.data(Qt.UserRole) if item else None
    def _choose(self,title,rows,label):
        options=[f"{identifier}: {name}" for identifier,name in rows]
        if not options: raise svc.CourseManagementError(f"No {label} records exist; create one first.")
        value,ok=QInputDialog.getItem(self,title,f"Choose {label}",options,0,False)
        return int(value.split(":",1)[0]) if ok and value else None
    def _run(self,fn):
        try: fn(); self.refresh()
        except (svc.CourseManagementError,ValueError,SQLAlchemyError) as exc: QMessageBox.warning(self,"Cannot complete action",str(exc))
    def refresh(self):
        programs=svc.list_programs(True); categories={x.category_id:x.name for x in svc.list_categories()}
        self.program_table.setRowCount(len(programs))
        for i,p in enumerate(programs):
            self._set(self.program_table,i,0,p.program_code or f"legacy-{p.program_id}",p.program_id); self._set(self.program_table,i,1,p.program_name); self._set(self.program_table,i,2,categories.get(p.category_id,"")); self._set(self.program_table,i,3,"Active" if p.is_active else "Inactive")
        courses=svc.list_courses(include_inactive=True); names={p.program_id:p.program_name for p in programs}; self.course_table.setRowCount(len(courses))
        for i,c in enumerate(courses):
            self._set(self.course_table,i,0,c.course_code,c.course_id); self._set(self.course_table,i,1,c.course_name); self._set(self.course_table,i,2,names.get(c.program_id,"")); self._set(self.course_table,i,3,f"{c.duration_value} {c.duration_unit}" if c.duration_value else ""); self._set(self.course_table,i,4,"Active" if c.is_active else "Inactive")
        offerings=svc.list_offerings(True); cn={c.course_id:c.course_name for c in courses}; self.offering_table.setRowCount(len(offerings))
        for i,o in enumerate(offerings):
            self._set(self.offering_table,i,0,o.class_code,o.class_id); self._set(self.offering_table,i,1,o.section_name or o.batch_name); self._set(self.offering_table,i,2,cn.get(o.course_id,"")); self._set(self.offering_table,i,3,f"{o.start_date or ''} – {o.end_date or ''}"); self._set(self.offering_table,i,4,o.capacity or "Unlimited"); self._set(self.offering_table,i,5,"Active" if o.is_active else "Inactive")
    def add_program(self):
        def action():
            code,ok=QInputDialog.getText(self,"Program","Code");
            if not ok:return
            name,ok=QInputDialog.getText(self,"Program","Name");
            if not ok:return
            cats=svc.list_categories(); cat=self._choose("Program category",[(x.category_id,x.name) for x in cats],"category") if cats else None
            svc.create_program(code,name,cat)
        self._run(action)
    def deactivate_program(self):
        identifier=self._id(self.program_table)
        if identifier is None:return QMessageBox.information(self,"Program","Select a Program first.")
        self._run(lambda:svc.deactivate_program(identifier))
    def add_course(self):
        def action():
            pid=self._choose("Course",[(p.program_id,p.program_name) for p in svc.list_programs()],"Program")
            if pid is None:return
            code,ok=QInputDialog.getText(self,"Course","Code");
            if not ok:return
            name,ok=QInputDialog.getText(self,"Course","Name");
            if not ok:return
            unit,ok=QInputDialog.getItem(self,"Duration","Unit",["None","DAY","WEEK","MONTH"],0,False)
            if not ok:return
            duration=None
            if unit!="None":duration,ok=QInputDialog.getInt(self,"Duration","Number",1,1,10000)
            if ok:svc.create_course(pid,code,name,duration,None if unit=="None" else unit)
        self._run(action)
    def add_level(self):
        cid=self._id(self.course_table)
        if cid is None:return QMessageBox.information(self,"Course","Select a Course first.")
        def action():
            name,ok=QInputDialog.getText(self,"Level","Name");
            if not ok:return
            seq,ok=QInputDialog.getInt(self,"Level","Order",1,1,1000)
            if ok:svc.create_level(cid,name,seq)
        self._run(action)
    def add_shift(self):
        name,ok=QInputDialog.getText(self,"Shift","Label (e.g. Morning)")
        if ok:self._run(lambda:svc.create_shift(name))
    def add_term(self):
        def action():
            name,ok=QInputDialog.getText(self,"Term","Name");
            if not ok:return
            start,ok=QInputDialog.getText(self,"Term","Start YYYY-MM-DD");
            if not ok:return
            end,ok=QInputDialog.getText(self,"Term","End YYYY-MM-DD")
            if ok:svc.create_term(name,start,end)
        self._run(action)
    def add_room(self):
        def action():
            code,ok=QInputDialog.getText(self,"Room","Code");
            if not ok:return
            name,ok=QInputDialog.getText(self,"Room","Name");
            if not ok:return
            cap,ok=QInputDialog.getInt(self,"Room","Capacity (0 unspecified)",0,0,10000)
            if ok:svc.create_classroom(code,name,cap or None)
        self._run(action)
    def add_offering(self):
        def action():
            cid=self._choose("Offering",[(c.course_id,c.course_name) for c in svc.list_courses()],"Course");
            if cid is None:return
            level=self._choose("Offering",[(x.level_id,x.level_name) for x in svc.list_levels(cid)],"Level");
            if level is None:return
            shift=self._choose("Offering",[(x.shift_id,x.shift_name) for x in svc.list_shifts()],"Shift");
            if shift is None:return
            term=self._choose("Offering",[(x.term_id,x.term_name) for x in svc.list_terms()],"Term");
            if term is None:return
            code,ok=QInputDialog.getText(self,"Offering","Code");
            if not ok:return
            section,ok=QInputDialog.getText(self,"Offering","Section/batch name");
            if not ok:return
            start,ok=QInputDialog.getText(self,"Offering","Start YYYY-MM-DD");
            if not ok:return
            end,ok=QInputDialog.getText(self,"Offering","End YYYY-MM-DD");
            if not ok:return
            cap,ok=QInputDialog.getInt(self,"Offering","Capacity (0 unlimited)",0,0,10000)
            if ok:svc.create_offering(cid,level,shift,term,code,section,section,start,end,cap or None)
        self._run(action)
    def add_schedule(self):
        oid=self._id(self.offering_table)
        if oid is None:return QMessageBox.information(self,"Offering","Select an Offering first.")
        def action():
            day,ok=QInputDialog.getItem(self,"Schedule","Weekday",["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"],0,False)
            if not ok:return
            start,ok=QInputDialog.getText(self,"Schedule","Start HH:MM");
            if not ok:return
            end,ok=QInputDialog.getText(self,"Schedule","End HH:MM");
            if not ok:return
            vf,ok=QInputDialog.getText(self,"Schedule","Valid from YYYY-MM-DD");
            if not ok:return
            vt,ok=QInputDialog.getText(self,"Schedule","Valid to YYYY-MM-DD (optional)");
            if not ok:return
            rooms=svc.list_classrooms(); rid=self._choose("Schedule Room",[(r.room_id,r.room_name) for r in rooms],"Room") if rooms else None
            svc.add_schedule(oid,["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"].index(day),start,end,vf,vt or None,rid)
        self._run(action)
    def assign_teacher(self):
        oid=self._id(self.offering_table)
        if oid is None:return QMessageBox.information(self,"Offering","Select an Offering first.")
        def action():
            tid=self._choose("Teacher",[(t.teacher_id,f"{t.teacher_code} — {t.first_name} {t.specialty or ''}") for t in svc.list_teachers()],"active Teacher")
            if tid is None:return
            start,ok=QInputDialog.getText(self,"Assignment","Start YYYY-MM-DD");
            if not ok:return
            end,ok=QInputDialog.getText(self,"Assignment","End YYYY-MM-DD (optional)")
            if ok:svc.assign_teacher(oid,tid,start,end or None)
        self._run(action)
    def set_fee_plan(self):
        oid=self._id(self.offering_table)
        if oid is None:return QMessageBox.information(self,"Offering","Select an Offering first.")
        def action():
            with SessionLocal() as db: plans=db.scalars(select(FeePlan).where(FeePlan.is_active.is_(True)).order_by(FeePlan.name)).all(); rows=[(p.id,f"{p.name} ({p.currency_code})") for p in plans]
            pid=self._choose("Fee plan",rows,"Fee plan")
            if pid is None:return
            start,ok=QInputDialog.getText(self,"Fee version","Effective first day YYYY-MM-DD")
            if ok:svc.assign_offering_fee_plan(oid,pid,start,"Administrator")
        self._run(action)
