from enum import Enum

from pydantic import BaseModel, Field


class Paper(BaseModel):
    """One publication, normalised across providers."""

    title: str
    authors: list[str] = Field(default_factory=list)  # "Family, Given"
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    abstract: str | None = None
    citation_count: int | None = None
    is_retracted: bool = False
    openalex_id: str | None = None
    s2_id: str | None = None
    source: str  # which provider produced this record
    score: float = 0.0  # ranking score, filled by discovery

    def short(self) -> str:
        first = self.authors[0].split(",")[0] if self.authors else "Unknown"
        return f"{first} et al. ({self.year}) {self.title} doi:{self.doi}"


class Status(str, Enum):
    VERIFIED = "verified"          # record found, entry already correct
    CORRECTED = "corrected"        # record found, fields were fixed
    AMBIGUOUS = "ambiguous"        # several plausible matches, human must choose
    NOT_FOUND = "not_found"        # nothing reliable found (NOT proof it is fake)
    DOI_MISMATCH = "doi_mismatch"  # DOI resolves to a different paper
    SKIPPED = "skipped"            # software, website or dataset: not in the DOI registry, not checked


class FieldChange(BaseModel):
    field: str
    old: str | None
    new: str | None


class VerificationResult(BaseModel):
    key: str
    status: Status
    retracted: bool = False
    match_score: float | None = None
    matched: Paper | None = None
    candidates: list[Paper] = Field(default_factory=list)
    changes: list[FieldChange] = Field(default_factory=list)  # applied to the corrected file
    warnings: list[str] = Field(default_factory=list)       # noticed but NOT applied: you decide
    note: str = ""