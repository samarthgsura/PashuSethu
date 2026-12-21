"""The 13 tables as Python classes (SQLAlchemy 2.0). schema.sql creates them; these map onto them."""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from geoalchemy2 import Geography
from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint,
                        Integer, Numeric, String, UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base

# The super key every cow-diary table points at.
COW_KEY = ("animals.animal_id", "animals.farmer_id")


class Village(Base):
    __tablename__ = "villages"
    village_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    location = mapped_column(Geography("POINT", srid=4326), nullable=True)


class Admin(Base):
    __tablename__ = "admins"
    admin_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(100), unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(15), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_log"
    log_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.admin_id"))
    action: Mapped[str] = mapped_column(String(30))
    table_name: Mapped[Optional[str]] = mapped_column(String(30))
    record_id: Mapped[Optional[str]] = mapped_column(String(40))
    details: Mapped[Optional[str]] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Farmer(Base):
    __tablename__ = "farmers"
    farmer_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(15), unique=True)
    village_id: Mapped[Optional[int]] = mapped_column(ForeignKey("villages.village_id"))
    language: Mapped[Optional[str]] = mapped_column(String(2))


class Paravet(Base):
    __tablename__ = "paravets"
    paravet_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(15), unique=True)
    cadre: Mapped[str] = mapped_column(String(10), server_default="paravet")
    village_id: Mapped[Optional[int]] = mapped_column(ForeignKey("villages.village_id"))
    language: Mapped[Optional[str]] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(10), server_default="pending")
    approved_by: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.admin_id"))


class Animal(Base):
    __tablename__ = "animals"
    __table_args__ = (UniqueConstraint("animal_id", "farmer_id", name="animals_super_key"),)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farmer_id: Mapped[int] = mapped_column(ForeignKey("farmers.farmer_id"))
    ear_tag: Mapped[Optional[str]] = mapped_column(String(20), unique=True)
    species: Mapped[Optional[str]] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), server_default="active")
    name: Mapped[Optional[str]] = mapped_column(String(40))
    sex: Mapped[Optional[str]] = mapped_column(String(6))
    born_on: Mapped[Optional[date]] = mapped_column(Date)
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    checked_by: Mapped[Optional[int]] = mapped_column(ForeignKey("paravets.paravet_id"))


class Vaccine(Base):
    __tablename__ = "vaccines"
    vaccine_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    disease: Mapped[str] = mapped_column(String(30), unique=True)
    repeat_months: Mapped[int] = mapped_column(Integer)


class Vaccination(Base):
    __tablename__ = "vaccinations"
    __table_args__ = (ForeignKeyConstraint(["animal_id", "farmer_id"], COW_KEY, onupdate="CASCADE"),)
    vaccination_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer)
    farmer_id: Mapped[int] = mapped_column(Integer)
    vaccine_id: Mapped[int] = mapped_column(ForeignKey("vaccines.vaccine_id"))
    paravet_id: Mapped[int] = mapped_column(ForeignKey("paravets.paravet_id"))
    given_on: Mapped[date] = mapped_column(Date)
    next_due: Mapped[Optional[date]] = mapped_column(Date)
    batch: Mapped[Optional[str]] = mapped_column(String(30))
    dose_ml: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2))


class HealthReport(Base):
    __tablename__ = "health_reports"
    __table_args__ = (ForeignKeyConstraint(["animal_id", "farmer_id"], COW_KEY, onupdate="CASCADE"),)
    report_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer)
    farmer_id: Mapped[int] = mapped_column(Integer)
    symptoms: Mapped[Optional[str]] = mapped_column(String(200))
    urgency: Mapped[str] = mapped_column(String(10), server_default="can_wait")
    voice_type: Mapped[Optional[str]] = mapped_column(String(20))  # voice_note is left out, so lists never load the sound
    photo_type: Mapped[Optional[str]] = mapped_column(String(20))  # photo is left out for the same reason
    ai_finding: Mapped[Optional[str]] = mapped_column(String(30))
    ai_confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(4, 3))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DailyCheckin(Base):
    __tablename__ = "daily_checkins"
    __table_args__ = (ForeignKeyConstraint(["animal_id", "farmer_id"], COW_KEY, onupdate="CASCADE"),
                      UniqueConstraint("animal_id", "check_date"))
    checkin_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farmer_id: Mapped[int] = mapped_column(Integer)
    animal_id: Mapped[int] = mapped_column(Integer)
    check_date: Mapped[date] = mapped_column(Date)
    milk_total_litres: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    eating: Mapped[Optional[bool]] = mapped_column(Boolean)
    fever: Mapped[Optional[bool]] = mapped_column(Boolean)


class Treatment(Base):
    __tablename__ = "treatments"
    __table_args__ = (ForeignKeyConstraint(["animal_id", "farmer_id"], COW_KEY, onupdate="CASCADE"),)
    treatment_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    animal_id: Mapped[int] = mapped_column(Integer)
    farmer_id: Mapped[int] = mapped_column(Integer)
    paravet_id: Mapped[int] = mapped_column(ForeignKey("paravets.paravet_id"))
    report_id: Mapped[Optional[int]] = mapped_column(ForeignKey("health_reports.report_id"))
    treated_on: Mapped[date] = mapped_column(Date)
    medicine: Mapped[Optional[str]] = mapped_column(String(100))


class ParavetCare(Base):
    __tablename__ = "paravet_care"
    __table_args__ = (ForeignKeyConstraint(["animal_id", "farmer_id"], COW_KEY, onupdate="CASCADE"),)
    animal_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    farmer_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    paravet_id: Mapped[int] = mapped_column(ForeignKey("paravets.paravet_id"), primary_key=True)
    assigned_by: Mapped[Optional[int]] = mapped_column(ForeignKey("admins.admin_id"))
    assigned_on: Mapped[date] = mapped_column(Date, server_default=func.current_date())
    assigned_how: Mapped[str] = mapped_column(String(10), server_default="admin")  # admin, village or qr


class OutbreakAlert(Base):
    __tablename__ = "outbreak_alerts"
    __table_args__ = (CheckConstraint("radius_km > 0"),)
    alert_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    disease: Mapped[str] = mapped_column(String(30))
    village_id: Mapped[int] = mapped_column(ForeignKey("villages.village_id"))
    radius_km: Mapped[int] = mapped_column(Integer, server_default="10")
    created_by: Mapped[int] = mapped_column(ForeignKey("admins.admin_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
