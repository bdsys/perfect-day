"""Log rules (tracker row 117): matching, validation, the collector's file and the
read-time SQL for "don't count"."""

from __future__ import annotations

from app.services.log_rules import Rule, matches, rules_tsv, validate_rule


def rule(contains: str, action: str = "drop", service: str = "", severities=()) -> Rule:
    return Rule(action=action, contains=contains, service=service, severities=tuple(severities))


def test_contains_ignores_case():
    assert matches(rule("[ufw "), "nuc:kernel", "info", "[UFW BLOCK] IN=eno1")
    assert not matches(rule("[ufw "), "nuc:kernel", "info", "something else")


def test_service_limits_the_rule():
    r = rule("block", service="nuc:kernel")
    assert matches(r, "nuc:kernel", "info", "BLOCK")
    assert not matches(r, "api", "info", "BLOCK")


def test_severities_limit_the_rule():
    r = rule("fifo", severities=("error",))
    assert matches(r, "nuc:docker.service", "error", "reading from a closed fifo")
    assert not matches(r, "nuc:docker.service", "warning", "reading from a closed fifo")


def test_special_characters_are_literal():
    assert matches(rule('profile="who"'), "nuc:kernel", "info", 'apparmor profile="who" x')
    assert matches(rule("100%_done\\"), "api", "info", "it is 100%_done\\ now")
    assert not matches(rule("100%_done"), "api", "info", "100 percent done")


def test_validation():
    assert validate_rule("drop", "[UFW ", "nuc:kernel", ()) == []
    assert validate_rule("drop", "ab", "", ()) == ["Match at least 3 characters."]
    assert validate_rule("drop", "x" * 201, "", ()) == ["Match at most 200 characters."]
    assert validate_rule("drop", "a\tb c", "", ()) == ["Match can't hold a tab or a new line."]
    assert validate_rule("drop", "a\nbc", "", ()) == ["Match can't hold a tab or a new line."]
    assert validate_rule("hide", "abc", "", ()) == ["Choose Don't count or Don't keep."]
    assert validate_rule("drop", "abc", "nope", ()) == ["Choose a service from the list."]
    assert validate_rule("drop", "abc", "", ("loud",)) == ["Choose severities from the list."]
    assert validate_rule("drop", "   ", "", ()) == ["Match at least 3 characters."]


def test_tsv_holds_drop_rules_only_lowercased():
    rules = [
        rule("[UFW ", service="nuc:kernel"),
        rule("Is Already In Progress", action="quiet", service="nuc:docker.service"),
        rule('profile="who"', severities=("info", "warning")),
    ]
    assert rules_tsv(rules) == (
        "# Perfect Day log rules: service, severities, text (row 117)\n"
        "nuc:kernel\t\t[ufw \n"
        '\tinfo,warning\tprofile="who"\n'
    )
