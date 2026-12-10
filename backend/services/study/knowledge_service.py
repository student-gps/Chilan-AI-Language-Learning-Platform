from typing import Any, Dict, List, Optional


def build_vocabulary_knowledge_payload(
    *,
    item: Dict[str, Any],
    word: str,
    knowledge_meta: Dict[str, Any],
    rows: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not rows:
        return None

    current_definition = (knowledge_meta.get("definition") or "").strip()
    current_entry = None
    other_entries = []

    for row in rows:
        row_definition = (row.get("definition") or "").strip()
        candidate = {
            "word": row.get("word"),
            "pinyin": row.get("pinyin"),
            "part_of_speech": row.get("part_of_speech"),
            "definition": row_definition,
            "example_sentence": row.get("example") or {},
            "lesson_id": row.get("lesson_id"),
        }

        if current_entry is None and current_definition and row_definition.lower() == current_definition.lower():
            current_entry = candidate
        else:
            other_entries.append(candidate)

    if current_entry is None:
        current_entry = {
            "word": knowledge_meta.get("word") or word,
            "pinyin": knowledge_meta.get("pinyin") or rows[0].get("pinyin"),
            "part_of_speech": knowledge_meta.get("part_of_speech") or rows[0].get("part_of_speech"),
            "definition": knowledge_meta.get("definition") or rows[0].get("definition"),
            "example_sentence": knowledge_meta.get("example_sentence") or rows[0].get("example") or {},
            "lesson_id": item.get("lesson_id"),
        }
        other_entries = [
            entry for entry in other_entries
            if (entry.get("definition") or "").strip().lower() != (current_entry.get("definition") or "").strip().lower()
        ]

    return {
        "word": current_entry.get("word") or word,
        "pinyin": current_entry.get("pinyin") or knowledge_meta.get("pinyin") or "",
        "current_sense": current_entry,
        "other_senses": other_entries,
    }
