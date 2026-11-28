"""공용 Pydantic 스키마 베이스"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TimestampMixin(BaseModel):
    created_at: datetime
    updated_at: datetime


class ErrorResponse(BaseModel):
    error_code: str
    message: str
