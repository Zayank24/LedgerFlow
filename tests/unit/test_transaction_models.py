import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import Base, User


def test_user_requires_password_hash():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        session.add(User(email="user@example.com"))
        with pytest.raises(IntegrityError):
            session.commit()
