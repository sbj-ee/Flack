"""Validation for emoji reactions."""
import json
from functools import lru_cache
from pathlib import Path

MAX_REACTION_LENGTH = 10
EMOJI_DATA = (
    Path(__file__).resolve().parent / 'static' / 'chat' / 'vendor'
    / 'emoji-picker-element-data-1.9.0' / 'en' / 'emojibase' / 'data.json'
)


@lru_cache(maxsize=1)
def allowed_reaction_emojis():
    """Emojis offered by the bundled picker, including skin-tone variants."""
    with EMOJI_DATA.open(encoding='utf-8') as fh:
        data = json.load(fh)
    allowed = set()
    for entry in data:
        variants = [entry['emoji']] + [skin['emoji'] for skin in entry.get('skins', [])]
        for emoji in variants:
            allowed.add(emoji)
            # Also accept the same emoji without presentation selectors.
            allowed.add(emoji.replace('\ufe0f', ''))
    return frozenset(allowed)


def is_valid_reaction_emoji(emoji):
    return (
        isinstance(emoji, str)
        and 0 < len(emoji) <= MAX_REACTION_LENGTH
        and emoji in allowed_reaction_emojis()
    )
