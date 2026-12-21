"""Record-level access: which rows may this person see?"""
from sqlalchemy import select

from .models import ParavetCare
from .security import User


def allowed(query, table, user: User):
    """Keep only the rows this person may see. `table` must have animal_id and farmer_id (the super key)."""
    if user.role == "admin":
        return query
    if user.role == "farmer":
        return query.where(table.farmer_id == user.id)
    return query.where(select(ParavetCare).where(
        ParavetCare.animal_id == table.animal_id, ParavetCare.farmer_id == table.farmer_id,
        ParavetCare.paravet_id == user.id).exists())
