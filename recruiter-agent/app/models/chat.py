# app/models/chat.py

from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str = Field(max_length=20_000)  # room for a long job description
    source: Optional[str] = None   # e.g. "github", "linkedin", "demo"
    state: Optional[Dict[str, Any]] = None    # <-- added for stateful chat


class ChatResponse(BaseModel):
    reply: str
    state: Any                     # serialized State object
    session_id: Optional[str] = None  # <-- added so frontend can track it
