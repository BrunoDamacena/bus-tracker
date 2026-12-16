"""SQLAlchemy schema. Alembic migrations in ``migrations/`` are the source of truth for DDL."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TripRow(Base):
    __tablename__ = "trips"
    __table_args__ = (
        CheckConstraint("status IN ('IN_PROGRESS', 'COMPLETED', 'FAILED')", name="trips_status"),
        Index("ix_trips_status", "status"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    bus_id: Mapped[str] = mapped_column(Text, nullable=False)
    route_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    current_lat: Mapped[float | None] = mapped_column(Float)
    current_lon: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TripStudentRow(Base):
    __tablename__ = "trip_students"
    __table_args__ = (
        CheckConstraint(
            "status IN ('WAITING', 'ON_BUS', 'DROPPED_OFF')", name="trip_students_status"
        ),
    )

    trip_id: Mapped[str] = mapped_column(
        Text, ForeignKey("trips.id", ondelete="CASCADE"), primary_key=True
    )
    student_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    pickup_stop: Mapped[int] = mapped_column(Integer, nullable=False)
    dropoff_stop: Mapped[int] = mapped_column(Integer, nullable=False)


# Catalog. Trips deliberately hold no foreign keys into these tables: a trip is a
# snapshot, and history must survive catalog edits and deletions.


class RouteRow(Base):
    __tablename__ = "routes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)


class RouteStopRow(Base):
    __tablename__ = "route_stops"

    route_id: Mapped[str] = mapped_column(
        Text, ForeignKey("routes.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lon: Mapped[float] = mapped_column(Float, nullable=False)


class BusRow(Base):
    __tablename__ = "buses"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    route_id: Mapped[str | None] = mapped_column(Text, ForeignKey("routes.id", ondelete="RESTRICT"))


class StudentRow(Base):
    __tablename__ = "students"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    route_id: Mapped[str] = mapped_column(
        Text, ForeignKey("routes.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    pickup_stop: Mapped[int] = mapped_column(Integer, nullable=False)


class GuardianRow(Base):
    __tablename__ = "guardians"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)


class GuardianStudentRow(Base):
    __tablename__ = "guardian_students"
    __table_args__ = (Index("ix_guardian_students_student", "student_id"),)

    guardian_id: Mapped[str] = mapped_column(
        Text, ForeignKey("guardians.id", ondelete="CASCADE"), primary_key=True
    )
    student_id: Mapped[str] = mapped_column(
        Text, ForeignKey("students.id", ondelete="CASCADE"), primary_key=True
    )
