"""The nine tables. Cookie values are never stored, only names and domains."""
from __future__ import annotations

from typing import Optional

from sqlalchemy import event
from sqlmodel import Field, Session, SQLModel, create_engine

from app import config


class Scan(SQLModel, table=True):
    __tablename__ = "scan"
    id: str = Field(primary_key=True)              # secret 128-bit link code
    url: str
    status: str = "pending"                        # pending | running | done | blocked | refused_robots | refused_demo | failed | timed_out
    step: str = "queued"
    error: Optional[str] = None
    held_until: Optional[float] = None             # a running job is held until this time
    location: str = ""
    scanner_version: str = ""
    created: float
    expires: float
    finished: Optional[float] = None


class Visit(SQLModel, table=True):
    __tablename__ = "visit"
    id: Optional[int] = Field(default=None, primary_key=True)
    scan_id: str = Field(index=True)
    mode: str                                      # none | accept | reject
    banner_found: str                              # found | none | unclear
    banner_method: str = ""
    button_text: Optional[str] = None
    click_confirmed: Optional[bool] = None
    screenshot_path: Optional[str] = None
    sha256: Optional[str] = None
    screenshot_after_path: Optional[str] = None
    sha256_after: Optional[str] = None


class RequestRow(SQLModel, table=True):
    __tablename__ = "request"
    id: Optional[int] = Field(default=None, primary_key=True)
    visit_id: int = Field(index=True)
    page_url: str = ""
    req_url: str
    method: str = "GET"
    type: str = ""
    etld1: str = ""                                # the owner's web address, e.g. google-analytics.com
    category: str = ""                             # first_party | infrastructure | analytics | advertising | social | payment | third_party
    entity: str = ""
    t_ms: int = 0
    before_choice: bool = True


class Cookie(SQLModel, table=True):
    __tablename__ = "cookie"
    id: Optional[int] = Field(default=None, primary_key=True)
    visit_id: int = Field(index=True)
    name: str
    domain: str
    expires: float = -1
    third_party: bool = False


class FormField(SQLModel, table=True):
    __tablename__ = "form_field"
    id: Optional[int] = Field(default=None, primary_key=True)
    scan_id: str = Field(index=True)
    page_url: str
    kind: str                                      # email | phone | name | address | dob
    label_text: str = ""
    selector: str = ""
    page_links_policy: bool = False


class Policy(SQLModel, table=True):
    __tablename__ = "policy"
    id: Optional[int] = Field(default=None, primary_key=True)
    scan_id: str = Field(index=True)
    url: str
    found_via: str = ""
    lang: str = ""                                 # en | ne | mixed | preeti
    is_preeti: bool = False
    text: str = ""
    sha256: str = ""


class Claim(SQLModel, table=True):
    __tablename__ = "claim"
    id: Optional[int] = Field(default=None, primary_key=True)
    policy_id: int = Field(index=True)
    category: str                                  # collects | tracking | shares_with | sharing | retention
    subject: str
    condition: str = ""
    quote: str
    offset: int = -1
    model: str = "patterns-v1"
    prompt_hash: str = ""


class Finding(SQLModel, table=True):
    __tablename__ = "finding"
    id: Optional[int] = Field(default=None, primary_key=True)
    scan_id: str = Field(index=True)
    rule: str                                      # R1 R2 R3 R5, or NO for "not observable"
    status: str
    claim_id: Optional[int] = None
    evidence_ids: str = "[]"                       # JSON list like ["request:4", "visit:2"]
    legal_refs: str = "[]"                         # JSON list of legal note keys
    title: str = ""
    detail: str = ""
    fix: Optional[str] = None


class Manifest(SQLModel, table=True):
    __tablename__ = "manifest"
    id: Optional[int] = Field(default=None, primary_key=True)
    scan_id: str = Field(index=True)
    root_hash: str
    signature: str
    signed_at: float
    entries: str                                   # JSON {name: sha256}


engine = create_engine(f"sqlite:///{config.DB_PATH}", connect_args={"check_same_thread": False, "timeout": 5})


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


def init_db() -> None:
    SQLModel.metadata.create_all(engine)


def session() -> Session:
    return Session(engine, expire_on_commit=False)
