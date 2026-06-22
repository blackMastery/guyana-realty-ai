"""Parse raw WhatsApp listing posts into structured records.

Usage:
    python -m parser.parse_listings sample_posts.txt            # print JSON
    python -m parser.parse_listings sample_posts.txt --save 1   # save to DB
                                                                # for agent id 1

Input file format: messages separated by a line containing only '---'.
Test it first on the export you already have — that's your eval set.
"""
import json
import sys

from app.db import SessionLocal, init_db
from app.listings import parse_listings_text, save_listing
from app.vectorstore import reindex_agent


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    path = sys.argv[1]
    save_agent_id = None
    if "--save" in sys.argv:
        save_agent_id = int(sys.argv[sys.argv.index("--save") + 1])

    with open(path, encoding="utf-8") as f:
        raw_messages = [m.strip() for m in f.read().split("\n---")
                        if m.strip()]

    all_records = []
    session = None
    if save_agent_id:
        init_db()
        session = SessionLocal()

    for raw in raw_messages:
        records = parse_listings_text(raw)
        for rec in records:
            all_records.append(rec)
            if session:
                save_listing(session, save_agent_id, rec, raw)
        print(f"-- parsed {len(records)} listing(s) from message "
              f"({raw[:40]!r}...)")

    if session:
        session.commit()
        session.close()
        reindex_agent(save_agent_id)
        print(f"Saved {len(all_records)} listings to DB for agent "
              f"{save_agent_id}.")
    print(json.dumps(all_records, indent=2))


if __name__ == "__main__":
    main()
