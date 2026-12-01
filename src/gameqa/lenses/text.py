"""Text and narrative lenses: every string the game ships or showed, checked by code; the script, read by a reviewer."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter

from ..models import ReviewItem
from ..review import QUESTIONS
from . import Context

PLACEHOLDER = re.compile(r"\{\d*\}|\{[a-z_]+\}|%[sdif]|\$\{|\[\[|\]\]|<missing>|MISSING|#[A-Z_]{3,}#|\?\?\?")
RAW_KEY = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+){1,}$")      # "ui.btn.ok" shown instead of its text
VERSION = re.compile(r"^v?\d+(\.\d+)+([-.+][A-Za-z0-9]+)*$")          # "v0.9.0" is a version, not a key
WORD = re.compile(r"[A-Za-zÀ-ÿ']+")


def _lev(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def collect(ctx: Context) -> list[dict]:
    """Every string: shipped (dump_text) and shown (dialogue, text_shown, prompts, widgets), one entry per text."""
    seen: dict[str, dict] = {}

    def put(text, where, t=None, key=None, locale=None, shown=True):
        if text and text not in seen:
            seen[text] = {"text": text, "where": where, "t": t, "key": key, "locale": locale, "shown": shown}
        elif text and shown:
            seen[text]["shown"] = True

    dump = ctx.run / "text_dump.json"
    if dump.exists():
        for s in json.loads(dump.read_text(encoding="utf-8")):
            put(s.get("text"), s.get("context") or "dump", key=s.get("key"), locale=s.get("locale"), shown=False)
    else:
        ctx.not_covered.append("text: no full string dump (dump_text); only strings shown during this run were checked")
    # strings shown during play are in the language the game was running in (state "language", when the probe says)
    langs = [(s.get("t") or 0, s.get("language")) for s in ctx.states if s.get("language")]

    def lang_at(t):
        cur = None
        for lt, lang in langs:
            if t is not None and lt > t:
                break
            cur = lang
        return cur

    for e in ctx.events:
        if e.get("event") == "dialogue":
            put(e["data"].get("text"), f"dialogue {e['data'].get('speaker')}", e["t"], locale=lang_at(e["t"]))
        elif e.get("event") == "text_shown":
            put(e["data"].get("text"), e["data"].get("where", "screen"), e["t"], e["data"].get("key"), lang_at(e["t"]))
    for s in ctx.states:
        for it in s.get("interactables") or []:
            put(it.get("prompt"), f"prompt on {it.get('id')}", s.get("t"), locale=s.get("language"))
    # visible widgets on the captured UI screens are shown text too, in the language the run was played in
    run_lang = Counter(lg for _, lg in langs).most_common(1)[0][0] if langs else None
    for p in sorted((ctx.run / "ui").glob("*.json")) if (ctx.run / "ui").exists() else []:
        try:
            ui = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for w in ui.get("widgets", []):
            r = w.get("rect") or [0, 0, 1, 1]
            on_screen = r[0] < 1 and r[1] < 1 and r[0] + r[2] > 0 and r[1] + r[3] > 0
            if w.get("visible", True) and on_screen:
                put(w.get("text"), f"ui {ui.get('screen') or p.stem}", key=w.get("id"), locale=run_lang)
    return list(seen.values())


SPELL_LANGS = ("en", "es", "fr", "pt", "de", "it", "ru", "ar", "eu", "lv", "nl")   # dictionaries pyspellchecker ships


def _checker(cache: dict, locale: str | None, default: str):
    code = (locale or default or "en").lower().split("-")[0].split("_")[0]
    if code not in cache:
        try:
            from spellchecker import SpellChecker
            cache[code] = SpellChecker(language=code) if code in SPELL_LANGS else None
        except Exception:   # optional at runtime; the report says spelling was not checked
            cache[code] = None
    return cache[code], code


PT_BR_SWAPS = (("ô", "ó"), ("ê", "é"), ("ôn", "ón"), ("êm", "ém"), ("iagem", "ilhagem"), ("tô", "to"), ("ú", "hú"))
DIMINUTIVE = re.compile(r"(z?inh[oa]s?|z?it[oa]s?)$")


def _pt_br_ok(w: str, sc) -> bool:
    """pyspellchecker's 'pt' list is European Portuguese: accept a pt-BR spelling when its European form, its root
    (diminutives: igualzinho, lampadinha) or a common spoken form is known (Bernadette pilot, 1 Dec 2026)."""
    if w in ("pra", "pro", "pras", "pros", "tá", "tô", "né", "embaixo"):
        return True
    for a, b in PT_BR_SWAPS:
        if a in w and w.replace(a, b) in sc:
            return True
    if w.startswith("ú") and ("h" + w) in sc:
        return True
    root = DIMINUTIVE.sub("", w)
    if root != w and len(root) >= 3 and any(root + e in sc for e in ("", "o", "a", "e", "os", "as")):
        return True
    return False


def text(ctx: Context) -> None:
    rules = ctx.spec.text
    strings = collect(ctx)
    glossary = {g.lower(): g for g in rules.glossary}
    allowed = {w.lower() for w in rules.dictionary} | set(glossary)
    for g in rules.glossary:
        allowed |= {w.lower() for w in WORD.findall(g)}
    checkers: dict = {}
    default_lang = (rules.locales or ["en"])[0]

    for s in strings:
        txt, base = s["text"], dict(t=s["t"], evidence=[f"{s['where']}: \"{s['text']}\""] + ([f"key {s['key']}"] if s.get("key") else []))
        key = s.get("key") or txt
        # a shipped string table holds templates ("Press {0}"): a token there is normal, so only text that was shown
        # or sits in the UI is checked; "v0.9.0" is a version, not a key (Bernadette pilot, 1 Dec 2026)
        template = s.get("shown") is False
        if not template and (PLACEHOLDER.search(txt) or (RAW_KEY.match(txt.strip()) and not VERSION.match(txt.strip()))):
            ctx.add("text", area="text", title=f"Unfilled placeholder or raw key: \"{txt[:50]}\"", severity="major",
                    status="verified", key=f"ph-{key}", expected="players see finished text",
                    actual="a format token or string key reaches the screen", note="pattern match",
                    fix="Format the string before display (pass the value) or add the missing translation.", **base)
        for bad in rules.forbidden:
            # "TODO" is a marker but "todo" is Portuguese for "all": a word written with capitals matches only as written
            if re.search(rf"\b{re.escape(bad)}\b", txt, 0 if bad != bad.lower() else re.I):
                ctx.add("text", area="text", title=f"Forbidden word '{bad}' in \"{txt[:50]}\"", severity="major",
                        status="verified", key=f"forbidden-{bad}-{key}", fix="Replace or remove it.", note="spec text.forbidden", **base)
        if "  " in txt.strip() or txt != txt.strip():
            ctx.add("text", area="text", title=f"Stray spaces in \"{txt[:50]}\"", severity="polish", status="verified",
                    key=f"spaces-{key}", fix="Trim the string / collapse double spaces.", note="pattern match", **base)
        rep = re.search(r"\b(\w+) \1\b", txt, re.I)
        if rep:
            ctx.add("text", area="text", title=f"Repeated word '{rep.group(1)}' in \"{txt[:50]}\"", severity="minor",
                    status="verified", key=f"rep-{key}", fix="Remove the repeated word.", note="pattern match", **base)
        # a line wholly in another of the game's languages is ONE finding (untranslated), not a word-by-word misspelling
        sc_here, code_here = _checker(checkers, s.get("locale"), default_lang)
        words = [w.lower() for w in WORD.findall(unicodedata.normalize("NFC", txt)) if len(w) >= 3]
        if sc_here is not None and len(words) >= 3:
            unknown = [w for w in words if w not in sc_here and w not in allowed]
            if len(unknown) / len(words) > 0.5:
                for other in rules.locales or []:
                    sco, oc = _checker(checkers, other, default_lang)
                    if sco is None or oc == code_here:
                        continue
                    if sum(1 for w in words if w in sco) / len(words) >= 0.8:
                        ctx.add("text", area="localization", title=f"Untranslated ({oc} in a {code_here} run): \"{txt[:50]}\"",
                                severity="minor", status="verified" if s.get("shown") else "lead",   # shipped, maybe never shown
                                key=f"untranslated-{key}",
                                expected=f"the line in {s.get('locale') or code_here}", actual=f"the line is in {oc}",
                                fix=f"Add the {s.get('locale') or code_here} text for this line.", note="dictionary match", **base)
                        words = []
                        break
                if not words:
                    continue
        for m in WORD.finditer(unicodedata.normalize("NFC", txt)):
            w = re.sub(r"['’]s$", "", m.group(0))       # "Ludini's" is Ludini
            lw = w.lower().strip("'")
            # a capital mid-sentence is probably a name; at the start of a sentence it is just a capital
            sentence_start = not txt[:m.start()].strip() or txt[:m.start()].rstrip()[-1] in ".!?:\"'"
            if len(lw) < 3 or lw in allowed:
                continue
            sc, code = _checker(checkers, s.get("locale"), default_lang)
            near = [g for gl, g in glossary.items() if len(lw) >= 3 and _lev(lw, gl) <= (1 if len(gl) <= 5 else 2)]
            if near and w[0].isupper() and not (sc is not None and lw in sc):     # 'TELA' is a word, not 'Stella'

                ctx.add("text", area="consistency", title=f"'{w}' looks like a misspelling of '{near[0]}'", severity="minor",
                        status="lead", key=f"gloss-{lw}", expected=f"glossary spelling '{near[0]}'",
                        actual=f"'{w}' in \"{txt[:60]}\"", fix=f"Replace '{w}' with '{near[0]}'.", confidence=0.8, **base)
                continue
            br = code == "pt" and str(s.get("locale") or default_lang).lower().replace("_", "-") in ("pt-br", "pt")
            if sc is not None and lw not in sc and not (br and _pt_br_ok(lw, sc)) and (not w[0].isupper() or sentence_start):
                guesses = sorted(sc.candidates(lw) or [], key=lambda c: -sc.word_usage_frequency(c))[:3]
                ctx.add("text", area="text", title=f"Spelling ({code}): '{w}'" + (f" (did you mean {', '.join(guesses)}?)" if guesses else ""),
                        severity="minor", status="lead", key=f"spell-{lw}", actual=f"'{w}' in \"{txt[:60]}\"",
                        fix="Correct the word, or add it to text.dictionary in the spec if it is intended.",
                        confidence=0.7, **base)
    missing = sorted(c for c, v in checkers.items() if v is None)
    if missing:
        ctx.not_covered.append(f"spelling: no dictionary for {', '.join(missing)}; those strings were not spell-checked")


def narrative(ctx: Context) -> None:
    lines = [e for e in ctx.events if e.get("event") in ("dialogue", "text_shown")]
    if not lines:
        ctx.not_covered.append("narrative: no dialogue or on-screen text events were recorded")
        return
    out = ["# Script as played", "", "Facts that must stay true (spec):"]
    out += [f"- {f}" for f in ctx.spec.narrative.facts] or ["- (none in the spec)"]
    out += ["", "Characters (spec):"]
    out += [f"- {c.get('name')}: {c.get('role', '')} {c.get('notes', '')}".rstrip() for c in ctx.spec.narrative.characters] or ["- (none)"]
    out += ["", "| t | beat | who / where | line |", "|---|---|---|---|"]
    for e in lines:
        d = e["data"]
        who = d.get("speaker") or d.get("where", "")
        out.append(f"| {e['t']:.1f} | {ctx.beat_at(e['t']) or ''} | {who} | {d.get('text', '').replace('|', '/')} |")
    (ctx.run / "transcript.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    ctx.reviews.append(ReviewItem(id="script", kind="transcript", file="transcript.md", lens="narrative",
                                  title=f"Script as played ({len(lines)} lines)", questions=QUESTIONS["transcript"]))
