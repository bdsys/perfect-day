"""Ordinary English words: a capital in a title or at a sentence start says nothing about
them, so the word check (`app/workers/llm.py`) doesn't mark them there (row 169).

A word that isn't on the list is never called ordinary, and neither is a person, a number or
a word that is also a name: inventing one of those is what the check is there to catch.
"""

from __future__ import annotations

from pathlib import Path

# Made by scripts/build_ordinary_words.py. It has the source's licence at the top.
LIST_FILE = Path(__file__).with_suffix(".txt")

PEOPLE = frozenset(
    """
    mom moms mommy mommies mum mums mummy mummies mam mama mamas mamma mammas
    dad dads daddy daddies papa papas pop pops poppa pappy
    parent parents mother mothers father fathers
    stepmom stepmoms stepdad stepdads stepmother stepmothers stepfather stepfathers
    stepsister stepsisters stepbrother stepbrothers stepson stepsons stepdaughter stepdaughters
    stepchild stepchildren stepparent stepparents godmother godmothers godfather godfathers
    godparent godparents godson godsons goddaughter goddaughters godchild godchildren
    grandma grandmas grandpa grandpas gran grans gram grams grampa grampas granny grannies
    grandad grandads granddad granddads nana nanas nanny nannies
    grandmother grandmothers grandfather grandfathers grandparent grandparents
    grandson grandsons granddaughter granddaughters grandchild grandchildren grandkid grandkids
    grandbaby grandbabies grandniece grandnieces grandnephew grandnephews grandaunt granduncle
    aunt aunts auntie aunties aunty uncle uncles cousin cousins niece nieces nephew nephews
    brother brothers sister sisters sibling siblings son sons daughter daughters
    twin twins triplet triplets baby babies
    husband husbands hubby wife wives spouse spouses partner partners fiance fiancee
    boyfriend boyfriends girlfriend girlfriends
    friend friends buddy buddies pal pals playmate playmates roommate roommates
    neighbor neighbors neighbour neighbours classmate classmates schoolmate schoolmates
    teammate teammates
    teacher teachers coach coaches tutor tutors instructor instructors principal principals
    doctor doctors nurse nurses babysitter babysitters sitter sitters
    pastor pastors priest priests rabbi rabbis
    """.split()
)

# "First" is a common sentence opener, which the check never marks at a start.
NUMBERS = frozenset(
    """
    zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen
    fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty
    ninety hundred hundreds thousand thousands million millions dozen dozens
    second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth
    fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth thirtieth
    fortieth fiftieth sixtieth seventieth eightieth ninetieth hundredth
    half halves couple couples pair pairs twice thrice double triple
    """.split()
)

# First names that the source has only as words; those it also has as names ("Grace") are not
# on the list at all. Left out on purpose, as far more often words in a diary: "Winter",
# "Ocean", "Happy", "Story", "Star".
ALSO_NAMES = frozenset(
    """
    ace archer aria ash aster belle birdie blaze blessing briar brook buster butch cadence calla
    camellia cedar cherish chip clarity clover coral cricket cypress dahlia dash destiny diamond
    doc ember emerald fawn garnet gunner harbor harmony haven hawk heaven herb honesty honor
    indie indigo jade jazz journey juniper lark legend liberty linden lotus lyric magnolia
    marigold maverick mercy mica milt norm onyx paisley petal pip piper pixie poet poppy posy
    precious promise quill quince raven reign river rowan royalty sable saffron sage saint
    sapphire scarlet scout serenity sienna skip sky slim sonnet sorrel sunny tansy tawny topaz
    tuck unity valor velvet verity vesper wally willow woody yarrow zephyr zinnia
    """.split()
)


# The whole file as one string: a set of its 78,000 words would take several times the memory in
# every process, and a draft asks about a few words only. Read on import, so that without its
# list the app doesn't start, instead of failing at each draft after the AI has been paid.
_LISTED = LIST_FILE.read_text(encoding="utf-8")


def is_ordinary(word: str) -> bool:
    """Is *word*, in any capitals, an ordinary word? "Let's" and "Mom’s" go by "let", "mom"."""
    w = word.lower().replace("’", "'").removesuffix("'s")
    if not w.replace("'", "").isalpha() or w in PEOPLE or w in NUMBERS or w in ALSO_NAMES:
        return False
    return f"\n{w}\n" in _LISTED
