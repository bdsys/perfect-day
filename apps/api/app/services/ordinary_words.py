"""Ordinary English words: a capital in a title or at a sentence start says nothing about
them, so the word check (`app/workers/llm.py`) doesn't mark them there (row 169).

A word that isn't on the list is never called ordinary, and neither is a person, a number or
a word that is also a name: inventing one of those is what the check is there to catch.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

# Made by scripts/build_ordinary_words.py. It has the source's licence at the top.
LIST_FILE = Path(__file__).with_suffix(".txt")

PEOPLE = frozenset(
    """
    mom moms mommy mommies mum mums mummy mummies mama mamas dad dads daddy daddies papa papas
    parent parents mother mothers father fathers stepmom stepdad stepmother stepfather
    stepsister stepbrother stepson stepdaughter stepparent stepparents godmother godfather
    godparent godparents godson goddaughter godchild
    grandma grandmas grandpa grandpas grandmother grandmothers grandfather grandfathers
    grandparent grandparents granny grannies grandad grandads granddad granddads grandson
    grandsons granddaughter granddaughters grandchild grandchildren nana nanas nanny nannies
    aunt aunts auntie aunties aunty uncle uncles cousin cousins niece nieces nephew nephews
    brother brothers sister sisters sibling siblings son sons daughter daughters
    husband husbands wife wives baby babies
    friend friends buddy buddies neighbor neighbors neighbour neighbours
    teacher teachers coach coaches doctor doctors nurse nurses babysitter babysitters sitter
    sitters classmate classmates teammate teammates
    """.split()
)

NUMBERS = frozenset(
    """
    one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen
    sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety
    hundred hundreds thousand thousands dozen dozens
    """.split()
)

# First names that the source has only as words; those it also has as names ("Grace") are not
# on the list at all. Left out on purpose, as far more often words in a diary: "Winter",
# "Ocean", "Happy", "Story", "Star".
ALSO_NAMES = frozenset(
    """
    ace archer aria ash aster belle birdie blaze briar brook buster butch cadence calla camellia
    cedar cherish chip clarity clover coral cricket cypress dahlia dash destiny diamond doc
    ember emerald fawn harbor harmony haven hawk heaven honor indie indigo jade jazz journey
    juniper lark legend lotus lyric magnolia marigold maverick mercy mica milt norm onyx paisley
    pip piper pixie poet poppy posy precious quill quince raven reign river rowan royalty sable
    saffron sage saint sapphire scarlet scout serenity sienna skip sky slim sonnet sorrel sunny
    tansy tawny topaz tuck unity valor velvet vesper wally willow woody yarrow zephyr zinnia
    """.split()
)


@lru_cache(maxsize=1)
def _listed() -> str:
    """The whole file as one string. A set of its 78,000 words would take several times the
    memory in every worker process, and a draft asks about a few words only."""
    return LIST_FILE.read_text(encoding="utf-8")


def is_ordinary(word: str) -> bool:
    """Is *word*, in any capitals, an ordinary word? "Let's" and "Mom’s" go by "let", "mom"."""
    w = word.lower().replace("’", "'").removesuffix("'s")
    if not w.replace("'", "").isalpha() or w in PEOPLE or w in NUMBERS or w in ALSO_NAMES:
        return False
    return f"\n{w}\n" in _listed()
