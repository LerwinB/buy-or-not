from pydantic import BaseModel, Field
from typing import List, Optional


class LoginForm(BaseModel):
    username: str
    password: str


class UserCreate(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    display_name: str = Field(..., min_length=1, max_length=32)
    password: str = Field(..., min_length=6)
    role: str = "member"


class UserResponse(BaseModel):
    id: str
    username: str
    display_name: str
    avatar: Optional[str]
    role: str
    is_active: bool

    class Config:
        from_attributes = True


class RequestCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1)
    price: float = Field(..., ge=0)
    quantity: int = Field(default=1, ge=1)
    product_url: Optional[str] = None


class RequestStatusUpdate(BaseModel):
    status: str  # pending/approved/rejected/purchased/cancelled


class VoteForm(BaseModel):
    decision: str  # approve / reject


class CommentForm(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)


class SettingUpdate(BaseModel):
    approval_threshold: int = Field(..., ge=1)


class PushSubscriptionCreate(BaseModel):
    endpoint: str = Field(..., min_length=1)
    p256dh: str = Field(..., min_length=1)
    auth: str = Field(..., min_length=1)
    device_name: Optional[str] = None


class NotificationPreferencesUpdate(BaseModel):
    new_purchase_request: bool = True
    my_request_voted: bool = True
    my_request_finalized: bool = True
    new_comment: bool = True
    ai_review_completed: bool = True
    every_vote_action: bool = False

    class Config:
        from_attributes = True


class AIReviewResult(BaseModel):
    decision: str = Field(..., pattern="^(approve|consider|reject)$")
    score: int = Field(..., ge=0, le=100)
    reason: str = Field(..., max_length=500)
    comment: str = Field(..., max_length=500)


class AIReviewResponse(BaseModel):
    persona: str
    display_name: str
    model_name: str
    decision: Optional[str]
    score: Optional[int]
    reason: Optional[str]
    comment: Optional[str]
    error: Optional[str]


class AIJurySummary(BaseModel):
    approve: int
    consider: int
    reject: int
    average_score: Optional[float]
    verdict: str  # approve / reject / tie / consider
    verdict_label: str


class AIJuryStatusResponse(BaseModel):
    request_id: str
    enabled: bool
    reviews: List[AIReviewResponse]
    summary: AIJurySummary
