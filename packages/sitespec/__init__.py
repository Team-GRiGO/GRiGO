from typing import Literal, Annotated
from pydantic import BaseModel, ConfigDict, StringConstraints, Field, model_validator
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEMO = json.loads((ROOT / "fixtures/demo.json").read_text(encoding="utf8"))
A, B = DEMO["a"], DEMO["b"]
ID = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]


class InvalidOutput(RuntimeError):
    """The model answered, but no answer matched Landing."""


class ProviderTimeout(RuntimeError):
    """The model did not answer within the provider limit."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Block(Strict):
    id: ID
    type: Literal["heading", "card", "button", "text"]
    text: str = Field(min_length=1, max_length=400)
    targetId: ID | None = None


class Landing(Strict):
    schemaVersion: Literal[1]
    pageType: Literal["landing"]
    blocks: list[Block] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_blocks(self):
        targets = {b.id for b in self.blocks if b.type != "button"}
        if len({b.id for b in self.blocks}) != len(self.blocks):
            raise ValueError("duplicate block")
        for b in self.blocks:
            if "<" in b.text or ">" in b.text:
                raise ValueError("plain text only")
            if b.type == "button" and b.targetId not in targets:
                raise ValueError("missing internal target")
            if b.type != "button" and b.targetId is not None:
                raise ValueError("only buttons link")
        return self


class ExistingPage(Strict):
    """Founder B's existing site supports an application button."""

    schemaVersion: Literal[1]
    blocks: list[Block] = Field(min_length=1)
