from sqlalchemy import ARRAY, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Hospital(Base):
    __tablename__ = "hospitals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    specialties: Mapped[list[str]] = mapped_column(ARRAY(Text))
    latitude: Mapped[float]
    longitude: Mapped[float]


class BedInventory(Base):
    __tablename__ = "bed_inventory"
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id"), primary_key=True)
    bed_type: Mapped[str] = mapped_column(Text, primary_key=True)
    available: Mapped[int]
