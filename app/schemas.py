from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


MAX_URL_LENGTH = 2048
LinkType = Literal["vaga", "livro", "tecnico", "outro"]
TriageStatus = Literal["para_ler", "lido"]


class LinkCreate(BaseModel):
    url: str = Field(max_length=MAX_URL_LENGTH)


class LinkRead(BaseModel):
    id: UUID
    url: str
    domain: str
    status: str
    created_at: datetime
    link_type: LinkType
    updated_at: datetime
