from __future__ import annotations


def ranked_topics(mentions: dict[str, int], authored: str = "") -> list[str]:
    found = [topic for topic, _ in sorted(mentions.items(), key=lambda item: (-item[1], item[0]))]
    return [authored] + [topic for topic in found if topic != authored] if authored else found
