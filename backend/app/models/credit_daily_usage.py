from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Integer,
    UniqueConstraint,
)

from ..database import Base


class CreditDailyUsage(Base):
    __tablename__ = "credit_daily_usage"
    __table_args__ = (
        UniqueConstraint("user_id", "usage_date", name="uq_credit_daily_usage_user_date"),
        CheckConstraint("credits_awarded >= 0", name="ck_credit_daily_usage_nonnegative"),
        CheckConstraint("last_award_amount >= 0", name="ck_credit_daily_usage_last_nonnegative"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    usage_date = Column(Date, nullable=False)
    credits_awarded = Column(Integer, nullable=False, default=0)
    last_award_amount = Column(Integer, nullable=False, default=0)
