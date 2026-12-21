"""Preview by default. Use --commit after checking names and counts."""
import argparse
from pathlib import Path

from config.database import create_indexes, database
from preprocessing.historical_importer import preview_chat, commit_preview


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--owner", action="append", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--type", choices=["PERSONAL", "GROUP"], default="PERSONAL")
    parser.add_argument("--month-first", action="store_true")
    parser.add_argument("--commit", action="store_true")
    args = parser.parse_args()
    preview = preview_chat(args.path.read_text(encoding="utf-8-sig"), args.owner,
                           "month_first" if args.month_first else "day_first")
    outgoing = sum(m["direction"] == "outgoing" for m in preview["messages"])
    print(database.name, "total", preview["message_count"], "outgoing", outgoing)
    print("Cleaning report", preview["cleaning_report"])
    if args.commit and not outgoing:
        parser.error("No outgoing records. Check owner spelling or export format.")
    if args.commit:
        create_indexes()
        print(commit_preview(preview, args.type, args.name, args.path.name, confirmed=True))


if __name__ == "__main__":
    main()
