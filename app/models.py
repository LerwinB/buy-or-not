import uuid
from datetime import datetime
from sqlalchemy import Column, String, Float, Integer, DateTime, Text, ForeignKey, UniqueConstraint, Boolean
from sqlalchemy.orm import relationship
from app.database import Base


def generate_uuid():
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=generate_uuid)
    username = Column(String, unique=True, nullable=False, index=True)
    display_name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    avatar = Column(String, nullable=True)
    role = Column(String, nullable=False, default="member")  # member / admin
    is_active = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    requests = relationship("PurchaseRequest", back_populates="user", cascade="all, delete-orphan")
    votes = relationship("Vote", back_populates="user", cascade="all, delete-orphan")
    comments = relationship("Comment", back_populates="user", cascade="all, delete-orphan")
    push_subscriptions = relationship("PushSubscription", back_populates="user", cascade="all, delete-orphan")
    notification_preferences = relationship("NotificationPreference", back_populates="user", uselist=False, cascade="all, delete-orphan")


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"

    id = Column(String, primary_key=True, default=generate_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    price = Column(Float, nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    product_url = Column(String, nullable=True)
    image_path = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending")  # pending/approved/rejected/purchased/cancelled
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="requests")
    votes = relationship("Vote", back_populates="request", cascade="all, delete-orphan", order_by="Vote.created_at")
    comments = relationship("Comment", back_populates="request", cascade="all, delete-orphan", order_by="Comment.created_at")
    ai_reviews = relationship("AIReview", back_populates="request", cascade="all, delete-orphan", order_by="AIReview.created_at")
    ai_tag = relationship("AITag", back_populates="request", uselist=False, cascade="all, delete-orphan")


class Vote(Base):
    __tablename__ = "votes"
    __table_args__ = (UniqueConstraint("request_id", "user_id", name="unique_request_user_vote"),)

    id = Column(String, primary_key=True, default=generate_uuid)
    request_id = Column(String, ForeignKey("purchase_requests.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    decision = Column(String, nullable=False)  # approve / reject
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    request = relationship("PurchaseRequest", back_populates="votes")
    user = relationship("User", back_populates="votes")


class Comment(Base):
    __tablename__ = "comments"

    id = Column(String, primary_key=True, default=generate_uuid)
    request_id = Column(String, ForeignKey("purchase_requests.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    request = relationship("PurchaseRequest", back_populates="comments")
    user = relationship("User", back_populates="comments")


class Setting(Base):
    __tablename__ = "settings"

    key = Column(String, primary_key=True)
    value = Column(String, nullable=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class AIReview(Base):
    __tablename__ = "ai_reviews"

    id = Column(String, primary_key=True, default=generate_uuid)
    request_id = Column(String, ForeignKey("purchase_requests.id"), nullable=False, index=True)
    model_name = Column(String, nullable=False)
    persona = Column(String, nullable=False)  # finance / practical / consumer
    decision = Column(String, nullable=True)  # approve / consider / reject
    score = Column(Integer, nullable=True)
    reason = Column(Text, nullable=True)
    comment = Column(Text, nullable=True)
    prompt_version = Column(Integer, nullable=False, default=1)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    request = relationship("PurchaseRequest", back_populates="ai_reviews")


class AITag(Base):
    __tablename__ = "ai_tags"

    id = Column(String, primary_key=True, default=generate_uuid)
    request_id = Column(String, ForeignKey("purchase_requests.id"), unique=True, nullable=False, index=True)
    category = Column(String, nullable=False)
    necessity = Column(String, nullable=False)  # 必需 / 可选 / 可提升
    keywords_json = Column(Text, nullable=False)
    model_name = Column(String, nullable=False)
    prompt_version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    request = relationship("PurchaseRequest", back_populates="ai_tag")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("endpoint", name="unique_push_endpoint"),)

    id = Column(String, primary_key=True, default=generate_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    endpoint = Column(String, nullable=False)
    p256dh = Column(String, nullable=False)
    auth = Column(String, nullable=False)
    device_name = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="push_subscriptions")


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    new_purchase_request = Column(Boolean, nullable=False, default=True)
    my_request_voted = Column(Boolean, nullable=False, default=True)
    my_request_finalized = Column(Boolean, nullable=False, default=True)
    new_comment = Column(Boolean, nullable=False, default=True)
    ai_review_completed = Column(Boolean, nullable=False, default=True)
    every_vote_action = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", back_populates="notification_preferences")


class AIMonthlySummary(Base):
    __tablename__ = "ai_monthly_summaries"

    id = Column(String, primary_key=True, default=generate_uuid)
    month = Column(String, unique=True, nullable=False, index=True)
    comment = Column(Text, nullable=False)
    stats_json = Column(Text, nullable=True)
    model_name = Column(String, nullable=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
