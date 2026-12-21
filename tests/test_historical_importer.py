from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from preprocessing.historical_importer import parse_chat, preview_chat


def test_importer_handles_multiline_unicode_and_direction():
    text = ("12/03/2026, 9:15 pm - Priya: Hello 🌻\n"
            "second line\n"
            "12/03/2026, 9:16 pm - Me: OTP 123456\n")
    preview = preview_chat(text, account_owner_names=["Me"])
    assert preview["message_count"] == 2
    assert preview["messages"][0]["content"] == "Hello 🌻\nsecond line"
    assert preview["messages"][0]["direction"] == "incoming"
    assert preview["messages"][1]["direction"] == "outgoing"


def test_importer_supports_month_first_dates():
    records = parse_chat("03/12/2026, 09:15 - Priya: Hi", date_format="month_first")
    assert records[0]["received_at"].month == 3
    assert records[0]["received_at"].day == 12


def test_complete_messages_and_category_counts():
    bodies = [
        "Me: Hello\n\n  line two",
        "Alex added Sam",
        "Messages and calls are end-to-end encrypted. Only people in this chat can read, listen to, or share them. *Learn more*",
        "You blocked this contact. Tap to unblock.",
        "You unblocked this contact.",
        "Sam: \u200e<Media omitted>",
        "Sam: IMG-123.jpg (file attached)",
        "Sam: This message was deleted",
        "Me: You deleted this message.",
        "Sam: <Media omitted>\nOur trip 😊",
        "Me: This message was deleted\nis what it said",
    ]
    text = "\n".join("12/03/26, 9:15 pm - " + body for body in bodies)
    preview = preview_chat(text, ["Me"])
    assert preview["cleaning_report"] == {
        "parsed": 11, "kept": 3, "removed": 8,
        "removed_by_category": dict(system=1, encryption=1, block_unblock=2,
                                    media_only=2, deleted=2),
    }
    assert [m["content"] for m in preview["messages"]] == [
        "Hello\n\n  line two", "<Media omitted>\nOur trip 😊",
        "This message was deleted\nis what it said",
    ]


def test_bracketed_export_keeps_captions_and_similar_phrases():
    bodies = ["<attached: photo.jpg> 🌻", "You blocked this contact yesterday",
              "Messages and calls are end-to-end encrypted. Is that true?",
              "I left the group", "This message was deleted by mistake"]
    header = "[12/03/26, 09:15:13] Jo 😎: "
    preview = preview_chat("\n".join(header + b for b in bodies + ["\u200eimage omitted"]))
    assert preview["senders"] == ["Jo 😎"]
    assert preview["messages"][0]["received_at"].isoformat() == "2026-03-12T09:15:13"
    assert [m["content"] for m in preview["messages"]] == bodies


def test_cli_preview_all_removed(tmp_path, monkeypatch, capsys):
    import import_chat

    path = tmp_path / "chat.txt"
    original = b"12/03/26, 09:15 - Me: <Media omitted>\r\n"
    path.write_bytes(original)
    monkeypatch.setattr(sys, "argv", ["import_chat", str(path), "--owner", "Me", "--name", "Jo"])
    monkeypatch.setattr(import_chat, "commit_preview", None)
    import_chat.main()
    assert "'media_only': 1" in capsys.readouterr().out
    assert path.read_bytes() == original
