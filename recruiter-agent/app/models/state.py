from __future__ import annotations

from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field

from app.quality import Trajectory


class State(BaseModel):
    source: Optional[str] = None
    role: Optional[str] = None
    criteria: List[str] = Field(default_factory=list)

    # Conversation memory (you can structure this later)
    memory: List[Dict[str, Any]] = Field(default_factory=list)

    # Trajectory for observability/eval
    trajectory: Trajectory = Field(default_factory=lambda: Trajectory(steps=[]))

    extra: Dict[str, Any] = Field(default_factory=dict)

    def for_client(self) -> Dict[str, Any]:
        """State the browser keeps and sends back with its next message.

        Project objects stay on the server: they are large, and get reloaded
        from cache. The deep-dive index is kept.
        """
        return {
            "source": self.source,
            "role": self.role,
            "criteria": self.criteria,
            "memory": self.memory,
            "extra": {k: v for k, v in self.extra.items() if k != "projects"},
        }
