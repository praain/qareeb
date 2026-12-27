#!/usr/bin/env python3
"""Bilingual interface test: both languages exist for every key, and the layout mirrors.

The page is one string inside qareeb_gui.py, so this reads it, pulls the string
table out and checks it against every data-i18n the markup asks for. A key with no
English, a data-i18n with no key, and a direction that is not driven by the
language are all failures here rather than surprises in the window.

Run:  python3 linux/tests/i18n_test.py
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LINUX = os.path.dirname(HERE)

checks = []


def check(name, ok, detail=""):
    checks.append((name, ok))
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else "  -- " + str(detail)[-500:]))


def main():
    source = open(os.path.join(LINUX, "qareeb_gui.py"), encoding="utf-8").read()
    start = source.index("const I18N = {")
    end = source.index("let lang = ", start)
    table = json.loads(source[start + len("const I18N = "):source.rindex(";", start, end)])

    check("the string table loads and has both languages",
          bool(table) and all(set(entry) >= {"ar", "en"} for entry in table.values()), len(table))
    check("no key is missing an Arabic or an English string",
          all(entry.get("ar") and entry.get("en") for entry in table.values()),
          [key for key, entry in table.items() if not entry.get("ar") or not entry.get("en")])

    used = set(re.findall(r'data-i18n(?:-title|-placeholder)?="([^"]+)"', source))
    used |= set(re.findall(r'\bt\("([\w.]+)"', source))
    missing = sorted(key for key in used if key not in table)
    check("every string the page asks for exists", not missing, missing)
    check("the page actually asks for strings", len(used) > 40, len(used))

    check("the direction follows the language",
          'const dir = lang === "ar" ? "rtl" : "ltr"' in source
          and "document.documentElement.dir = dir" in source)
    style = source.split("<style>")[1].split("</style>")[0]
    check("the device panel keeps the right side in both languages",
          "order: 2" in style and "main { flex: 1; display: flex; min-height: 0; direction: ltr; }" in style
          and 'document.querySelectorAll("aside, section, .call-box").forEach(el => { el.dir = dir; })' in source)
    check("no stylesheet rule hard-codes a text direction on the columns",
          "direction: rtl" not in style)
    check("the language is remembered in the settings",
          '"lang": self.lang' in source and 'settings["lang"] = self.lang' in source)

    # The files panel used to be half translated: the count line said "14 ملف B" in
    # English and the headings stayed Arabic. Every word now comes from the table.
    panel = source[source.index('<div class="panel" id="panel-files">'):source.index('<div class="panel" id="panel-transfer">')]
    leftover = "".join(re.findall(r"[\u0600-\u06FF]+", panel))
    check("the files panel takes every word from the string table", not leftover, leftover[:60])
    check("the count and the size are drawn as separate pieces",
          'id="filesPickedText"' in source and 'id="filesPickedSize" dir="ltr"' in source
          and 't("files.picked", {n: picked.length})' in source)

    # The user settled the question on 2026-12-20: the Arabic UI is Egyptian
    # dialect, not standard Arabic. These are the strings he named himself.
    named = {"wifi.nodistance": "مفيش", "pick.device": "اختار", "call.ringing": "بجرس"}
    wrong = [(key, table[key]["ar"]) for key, word in named.items()
             if key not in table or word not in table[key]["ar"]]
    check("the Arabic UI is Egyptian dialect, in the user's own words", not wrong, wrong)
    formal = [(key, entry["ar"]) for key, entry in table.items()
              if any(word in entry["ar"] for word in ("لا توجد", "لا يوجد", "اختر ", "جارٍ", "يجب "))]
    check("no standard-Arabic wording left in the table", not formal, formal[:5])

    log_keys = {key: entry for key, entry in table.items() if key.startswith("log.")}
    untranslated = [key for key, entry in log_keys.items()
                    if not entry.get("en") or entry["en"] == entry.get("ar")]
    check("every connection-log line has an English wording",
          len(log_keys) >= 30 and not untranslated, untranslated[:5])
    check("the connection log renders through the table, not the Arabic text",
          'item.key ? t(item.key, item.args || {}) : item.text' in source)

    literal_toasts = [m.group(0)[:60] for m in re.finditer(r"toast\((?:[^()]|\([^()]*\))*\)", source)
                      if re.search(r"[\u0600-\u06FF]", m.group(0))]
    check("every toast goes through the table, none is a bare Arabic string",
          not literal_toasts, literal_toasts[:4])
    # The settings page is the one screen with no data in it: every word on it is
    # ours, so not one of them may be a hard-coded Arabic literal. Otherwise the
    # English window shows Arabic descriptions, which is exactly what he saw.
    panel = source[source.index('<div class="panel" id="panel-settings">'):]
    panel = panel[:panel.index("</section>")]
    arabic = re.findall(r"[\u0600-\u06FF][^<>{}\"]*", panel)
    check("nothing in the settings page is a hard-coded Arabic string", not arabic, arabic[:6])
    keyed = re.findall(r'data-i18n(?:-title|-placeholder|-ph)?="([^"]+)"', panel)
    check("every settings heading and hint asks the table for its words",
          len(keyed) >= 25, len(keyed))
    check("the settings switches and fields are labelled from the table",
          all(token in panel for token in ('id="setRequireSig"', 'data-i18n="notify.switch"',
                                           'data-i18n="set.save"', 'data-i18n-ph="set.optional"')))

    check("every time and date on the page uses the language's locale",
          'toLocaleTimeString("ar-EG"' not in source
          and 'toLocaleString("ar-EG"' not in source
          and source.count('lang === "ar" ? "ar-EG" : "en-GB"') >= 3,
          source.count('lang === "ar" ? "ar-EG" : "en-GB"'))

    check("the call box translates the server's reasons",
          "call.error ? serverText(call.error)" in source and "function serverText(" in source)

    check("the window starts in pure black, before any setting is read",
          '<html lang="ar" dir="rtl" data-mode="dark"' in source)
    check("the theme default is dark and never follows the language",
          'settings.get("mode") or "dark"' in source and 'settingsOf().mode || "dark"' in source
          and '"lang"' not in source[source.index('settings.get("mode")'):source.index('settings.get("mode")') + 60])

    notify_block = source[source.index("NOTIFY_TEXT = {"):source.index("def tr(self, key")]
    check("desktop notifications have both wordings and pick by language",
          notify_block.count("(\"") >= 7 and 'self.notify_desktop(self.tr("notify.call.video"' in source
          and 'self.notify_desktop(self.tr("notify.file.in")' in source)

    failed = [name for name, ok in checks if not ok]
    print("\n%d checks, %d failed" % (len(checks), len(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
