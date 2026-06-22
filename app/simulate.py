"""Local console chat with the agent — no WhatsApp setup needed.

Usage:
    python -m app.simulate            # chat as a fake buyer
    python -m app.simulate --seed     # first time: create demo agent + listings

This is where you'll spend your first week: iterating on the system prompt in
app/prompts.py and replaying realistic Guyanese buyer conversations.
"""
import json
import sys

from .agent import run_turn
from .db import AgentProfile, Listing, SessionLocal, init_db
from .vectorstore import reindex_agent, reindex_all


def seed() -> None:
    init_db()
    s = SessionLocal()
    try:
        if s.query(AgentProfile).first():
            print("Already seeded.")
            return
        agent = AgentProfile(name="Darian", business_name="Darian Realty",
                             phone="5926000000")
        s.add(agent)
        s.flush()
        demo = [
            Listing(agent_id=agent.id, listing_type="rent",
                    property_type="apartment", area="Lamaha Gardens",
                    region="Georgetown", price_amount=280000,
                    price_currency="GYD", period="monthly", bedrooms=3,
                    features=json.dumps(["semi_furnished"]),
                    raw_text="3 bedroom apartment Lamaha Gardens 280k semi furnished"),
            Listing(agent_id=agent.id, listing_type="rent",
                    property_type="house", area="Eccles", region="EBD",
                    price_amount=2500, price_currency="USD",
                    period="monthly", bedrooms=3,
                    features=json.dumps(["unfurnished"]),
                    raw_text="To let 3 bedrooms house Eccles 2500usd unfurnished"),
            Listing(agent_id=agent.id, listing_type="sale",
                    property_type="land", area="Parika Village", region="EBE",
                    price_amount=800000, price_currency="USD",
                    land_size_acres=10, title_type="transport",
                    raw_text="Parika village 10 acres land transport 800k usd"),
        ]
        s.add_all(demo)
        s.commit()
        reindex_agent(agent.id)
        print(f"Seeded agent '{agent.name}' with {len(demo)} listings.")
    finally:
        s.close()


def chat() -> None:
    init_db()
    s = SessionLocal()
    profile = s.query(AgentProfile).first()
    s.close()
    if profile is None:
        print("No agent profile found — run: python -m app.simulate --seed")
        return
    buyer_phone = "5926999999"
    print(f"Chatting with {profile.name}'s assistant as buyer {buyer_phone}.")
    print("Type a WhatsApp-style message; 'quit' to exit.\n")
    while True:
        try:
            text = input("buyer> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text or text.lower() in ("quit", "exit"):
            break
        reply = run_turn(profile.id, buyer_phone, text, simulate=True)
        if reply:
            print(f"\nassistant> {reply}\n")
        else:
            print("\n[thread is in human-takeover mode — bot stays silent]\n")


if __name__ == "__main__":
    if "--seed" in sys.argv:
        seed()
    elif "--reindex" in sys.argv:
        init_db()
        count = reindex_all()
        print(f"Reindexed {count} listing(s) into Chroma.")
    else:
        chat()
