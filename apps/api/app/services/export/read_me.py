""" "Read me.txt": what is in the data file, and what isn't."""

from __future__ import annotations

from app.services.export.choices import Choices
from app.services.zip_stream import SmallFile

_JSON = """data.json
  Everything in one file, exactly as we keep it. For other programs."""
_CSV = """The csv folder
  The same as tables, for a spreadsheet. The files belong together by their ids: a row in
  comments.csv has the entry_id of a row in entries.csv, and a reply has the id of its comment
  in reply_to. A cell that starts with =, +, - or @ has a ' in front, so that your spreadsheet
  shows it instead of running it as a formula."""
_REST = """To read a diary, download its own file, unpack it and open "Open this.html".

Times are in UTC. The times in the photos' file names are your own.

Your photos are in the other files on the "Download my data" page. photos.csv and data.json
name each one as it is called there.

Photos that other people added to your diaries have no time or place. Those are theirs.

Not in it
- What is in Recently deleted. Restore it first if you want it.
- Photos that guests or friends sent you and that still wait in your Photo inbox. Add them to
  a diary first if you want them.
- Your reactions, gifts, party answers and tags in other people's diaries.
- Your comments on entries that you can't open any more.
- The email addresses of people you share with, and the guests of calendar events.
- What guests wrote about food and allergies. We delete that 30 days after a party.
- Passwords and other keys.

These files hold private things. Keep them somewhere safe."""


def file(choices: Choices) -> SmallFile:
    parts = ["Perfect Day: your data"]
    parts += [_JSON] if choices.as_json else []
    parts += [_CSV] if choices.as_csv else []
    rest = _REST
    if not choices.as_csv:
        rest = rest.replace("photos.csv and data.json\nname", "data.json\nnames")
    elif not choices.as_json:
        rest = rest.replace("photos.csv and data.json\nname", "photos.csv\nnames")
    text = "\n\n".join([*parts, rest]) + "\n"
    return SmallFile("Read me.txt", text.replace("\n", "\r\n").encode("utf-8-sig"))
