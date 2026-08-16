from pydantic import BaseModel, Field, field_validator
from typing import Optional


class TwilioInboundPayload(BaseModel):
    message_sid: str = Field(alias="MessageSid")
    from_number: str = Field(alias="From")
    to_number: str = Field(alias="To")
    body: str = Field(alias="Body", default="")
    profile_name: Optional[str] = Field(alias="ProfileName", default=None)
    num_media: int = Field(alias="NumMedia", default=0)
    account_sid: Optional[str] = Field(alias="AccountSid", default=None)

    model_config = {"populate_by_name": True}

    @field_validator("from_number", "to_number", mode="before")
    @classmethod
    def strip_whatsapp_prefix(cls, v: str) -> str:
        return str(v).removeprefix("whatsapp:").strip()

    @field_validator("body", mode="before")
    @classmethod
    def sanitize_body(cls, v: str) -> str:
        return str(v or "").strip()
