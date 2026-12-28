"""Dates of the special days that follow another calendar, for a family in the US.

2027 to 2036, checked against published calendars on 2026-12-27. Every date where two
calendars disagreed is listed in the pull request that added this file.
tests/unit/test_special_day_list.py fails when less than a year is left: add ten more years
then, from the same sources.

- Jewish: hebcal.com, all 60 dates. Purim, Rosh Hashanah, Yom Kippur and Sukkot are the
  daytime of the first day; Passover and Hanukkah the date of the first evening.
- Muslim: the Fiqh Council of North America's rule, as published on
  moonsighting.com/ramadan-eid.html to 2035; Eid al-Adha follows Saudi Arabia's Umm al-Qura
  calendar, as the council does. 2036: Umm al-Qura.
- Hindu, and Vesak: drikpanchang.com for New York City, to 2031. It publishes five years
  ahead, so 2032 to 2036 are India's published dates, moved to New York where its evening
  or sunrise falls on another lunar day. Vesak is the day of May's full moon there.
- Lunar New Year and Mid-Autumn: the Hong Kong Observatory's conversion tables.
- Nowruz: the first day of the Persian calendar's year.

Vaisakhi isn't here: it is April 14 every year in the Nanakshahi calendar.
"""

from __future__ import annotations

FIRST_YEAR, LAST_YEAR = 2027, 2036

# fmt: off
TABLE: dict[str, tuple[str, ...]] = {
    "purim": (
        "2027-03-23", "2028-03-12", "2029-03-01", "2030-03-19", "2031-03-09",
        "2032-02-26", "2033-03-15", "2034-03-05", "2035-03-25", "2036-03-13",
    ),
    "passover": (
        "2027-04-21", "2028-04-10", "2029-03-30", "2030-04-17", "2031-04-07",
        "2032-03-26", "2033-04-13", "2034-04-03", "2035-04-23", "2036-04-11",
    ),
    "rosh_hashanah": (
        "2027-10-02", "2028-09-21", "2029-09-10", "2030-09-28", "2031-09-18",
        "2032-09-06", "2033-09-24", "2034-09-14", "2035-10-04", "2036-09-22",
    ),
    "yom_kippur": (
        "2027-10-11", "2028-09-30", "2029-09-19", "2030-10-07", "2031-09-27",
        "2032-09-15", "2033-10-03", "2034-09-23", "2035-10-13", "2036-10-01",
    ),
    "sukkot": (
        "2027-10-16", "2028-10-05", "2029-09-24", "2030-10-12", "2031-10-02",
        "2032-09-20", "2033-10-08", "2034-09-28", "2035-10-18", "2036-10-06",
    ),
    "hanukkah": (
        "2027-12-24", "2028-12-12", "2029-12-01", "2030-12-20", "2031-12-09",
        "2032-11-27", "2033-12-16", "2034-12-06", "2035-12-25", "2036-12-13",
    ),
    # Twice in 2030.
    "ramadan": (
        "2027-02-08", "2028-01-28", "2029-01-16", "2030-01-05", "2030-12-25", "2031-12-15",
        "2032-12-04", "2033-11-23", "2034-11-12", "2035-11-01", "2036-10-20",
    ),
    # Twice in 2033.
    "eid_al_fitr": (
        "2027-03-09", "2028-02-26", "2029-02-14", "2030-02-03", "2031-01-24", "2032-01-13",
        "2033-01-02", "2033-12-23", "2034-12-12", "2035-12-01", "2036-11-19",
    ),
    "eid_al_adha": (
        "2027-05-16", "2028-05-05", "2029-04-24", "2030-04-13", "2031-04-03",
        "2032-03-22", "2033-03-11", "2034-03-01", "2035-02-18", "2036-02-07",
    ),
    "holi": (
        "2027-03-22", "2028-03-11", "2029-02-28", "2030-03-19", "2031-03-09",
        "2032-03-27", "2033-03-16", "2034-03-05", "2035-03-23", "2036-03-12",
    ),
    "raksha_bandhan": (
        "2027-08-16", "2028-08-04", "2029-08-23", "2030-08-12", "2031-08-02",
        "2032-08-20", "2033-08-10", "2034-08-29", "2035-08-18", "2036-08-06",
    ),
    "vesak": (
        "2027-05-20", "2028-05-08", "2029-05-27", "2030-05-17", "2031-05-06",
        "2032-05-24", "2033-05-14", "2034-05-03", "2035-05-22", "2036-05-10",
    ),
    "diwali": (
        "2027-10-28", "2028-10-17", "2029-11-05", "2030-10-25", "2031-11-13",
        "2032-11-02", "2033-10-22", "2034-11-10", "2035-10-30", "2036-10-18",
    ),
    "lunar_new_year": (
        "2027-02-06", "2028-01-26", "2029-02-13", "2030-02-03", "2031-01-23",
        "2032-02-11", "2033-01-31", "2034-02-19", "2035-02-08", "2036-01-28",
    ),
    "nowruz": (
        "2027-03-21", "2028-03-20", "2029-03-20", "2030-03-21", "2031-03-21",
        "2032-03-20", "2033-03-20", "2034-03-21", "2035-03-21", "2036-03-20",
    ),
    "mid_autumn": (
        "2027-09-15", "2028-10-03", "2029-09-22", "2030-09-12", "2031-10-01",
        "2032-09-19", "2033-09-08", "2034-09-27", "2035-09-16", "2036-10-04",
    ),
}
# fmt: on
