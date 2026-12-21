"""English or Kannada. The choice is kept with the account, so it follows the person to another phone and to their SMS."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import security as sec
from ..database import get_db
from .livestock import save
from .outbreaks import TABLE, person

router = APIRouter(prefix="/me/language", tags=["language"], dependencies=[Depends(sec.needs_database)])


class Language(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: Literal["en", "kn"]


@router.get("")
def my_language(db: Session = Depends(get_db), user: sec.User = Depends(person)):
    """"en", "kn", or null if you never chose one."""
    table, key = TABLE[user.role]
    return {"language": db.execute(text(f"SELECT language FROM {table} WHERE {key} = :i"), {"i": user.id}).scalar()}


@router.put("")
def choose_language(body: Language, db: Session = Depends(get_db), user: sec.User = Depends(person)):
    """Vaccine reminder SMS also use this language."""
    table, key = TABLE[user.role]
    save(db, user, lambda: db.execute(text(f"UPDATE {table} SET language = :l WHERE {key} = :i"), {"l": body.language, "i": user.id}))
    return body
