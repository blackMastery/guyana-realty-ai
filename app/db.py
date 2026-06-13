"""Database models.

SQLite for the MVP; the same models work on Postgres/Supabase later by
changing DATABASE_URL. Note: agent_id is on every table from day one so a
small agency (multiple agents, one org) is a schema addition, not a rewrite.
"""
import datetime as dt
import json

from sqlalchemy import (Column, DateTime, Float, ForeignKey, Integer, String,
                        Text, create_engine)
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import DATABASE_URL

Base = declarative_base()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}
                       if DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, autoflush=False)


class AgentProfile(Base):
    """The human estate agent the assistant works for."""
    __tablename__ = "agents"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)              # e.g. "Darian"
    business_name = Column(String, default="")         # e.g. "Darian Realty"
    phone = Column(String, nullable=False)              # agent's personal WhatsApp, intl format
    whatsapp_number_id = Column(String, default="")     # the Cloud API number this bot runs


class Listing(Base):
    __tablename__ = "listings"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id"), nullable=False)
    listing_type = Column(String)        # sale | rent
    property_type = Column(String)       # land | house | apartment | apartment_complex | commercial | condo
    area = Column(String)                # e.g. "Lamaha Gardens"
    region = Column(String, default="")  # e.g. "Georgetown", "EBD", "ECD"
    raw_text = Column(Text, default="")  # original WhatsApp post, kept verbatim
    price_amount = Column(Float)
    price_currency = Column(String)      # USD | GYD
    currency_inferred = Column(Integer, default=0)  # 1 if parser guessed the currency
    negotiable = Column(Integer, default=0)
    period = Column(String, default="once")  # once | monthly
    bedrooms = Column(Integer)
    units = Column(Integer)
    land_size_acres = Column(Float)
    lot_width_ft = Column(Float)
    lot_depth_ft = Column(Float)
    title_type = Column(String, default="unknown")  # transport | lease | unknown
    features = Column(Text, default="[]")            # JSON list
    flags = Column(Text, default="[]")               # JSON list of parser warnings
    status = Column(String, default="available")     # available | under_offer | gone
    created_at = Column(DateTime, default=dt.datetime.utcnow)

    def summary(self) -> str:
        bits = []
        if self.bedrooms:
            bits.append(f"{self.bedrooms}BR")
        if self.units:
            bits.append(f"{self.units} units")
        bits.append(self.property_type or "property")
        loc = ", ".join(x for x in [self.area, self.region] if x)
        price = ""
        if self.price_amount:
            cur = "GY$" if self.price_currency == "GYD" else "US$"
            price = f" — {cur}{self.price_amount:,.0f}"
            if self.period == "monthly":
                price += "/month"
            if self.currency_inferred:
                price += " (currency unconfirmed)"
        feats = json.loads(self.features or "[]")
        feat = f" ({', '.join(feats)})" if feats else ""
        return f"[#{self.id}] {' '.join(bits)} in {loc}{price}{feat} [{self.status}]"


class Lead(Base):
    __tablename__ = "leads"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id"), nullable=False)
    buyer_phone = Column(String, nullable=False)
    buyer_name = Column(String, default="")
    intent = Column(String, default="")        # buy | rent | unknown
    budget_min = Column(Float)
    budget_max = Column(Float)
    budget_currency = Column(String, default="")
    areas = Column(Text, default="[]")          # JSON list of areas of interest
    timeline = Column(String, default="")       # free text, e.g. "early July"
    listing_id = Column(Integer, ForeignKey("listings.id"))
    viewing_request = Column(String, default="")
    notes = Column(Text, default="")
    score = Column(Integer, default=0)
    status = Column(String, default="new")      # new | qualifying | hot | warm | cold | handed_off | human_takeover
    created_at = Column(DateTime, default=dt.datetime.utcnow)
    updated_at = Column(DateTime, default=dt.datetime.utcnow,
                        onupdate=dt.datetime.utcnow)


class MessageLog(Base):
    """Audit log of every message in/out. LangGraph's checkpointer holds the
    working conversation state; this table is for the agent's dashboard and
    your debugging."""
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True)
    lead_id = Column(Integer, ForeignKey("leads.id"))
    role = Column(String)    # buyer | assistant | system
    content = Column(Text)
    created_at = Column(DateTime, default=dt.datetime.utcnow)


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_or_create_lead(session, agent_id: int, buyer_phone: str) -> Lead:
    lead = (session.query(Lead)
            .filter(Lead.agent_id == agent_id, Lead.buyer_phone == buyer_phone)
            .order_by(Lead.id.desc()).first())
    if lead is None:
        lead = Lead(agent_id=agent_id, buyer_phone=buyer_phone)
        session.add(lead)
        session.commit()
    return lead
