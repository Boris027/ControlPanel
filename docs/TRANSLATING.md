# Translating

Translations are plain gettext `.po` files in `po/`; there is nothing to compile. The app reads them directly.

Currently: `es`, `fr`, `de`, `it`, `pt_BR`, `ru` (English is the source language).

## Improve an existing translation

Edit `po/<lang>.po`: change the `msgstr "…"` line. Keep placeholders such as `{name}`, `{n}`, `{count}`,
`{size}`, `{label}`, `{names}` exactly as they are.

## Add a new language

1. Create `po/<code>.po` (use the language code, e.g. `nl`, `pl`, `pt_BR`) containing only:

   ```
   msgid ""
   msgstr ""
   "Language: nl\n"
   "Content-Type: text/plain; charset=UTF-8\n"
   ```

2. Run `python3 tools/extract_pot.py`. It fills the file with every string and empty translations.
3. Fill in the `msgstr` lines. Untranslated (empty) ones fall back to English.
4. Add the language to `LANGUAGES` in `src/i18n.py`: `("nl", "Nederlands")` (its own name, in that language).
5. Optionally add `Name[nl]=` / `Comment[nl]=` lines to `dev.controlpanel.Programs.desktop`.
6. Run `./run-dev.sh`, open Preferences and select your language.

## When the code adds new strings

Run `python3 tools/extract_pot.py`: it updates `po/controlpanel.pot` and appends the new (empty)
entries to every `.po`, and reports how many strings each language has translated.

## Notes for translators

- Strings with `(s)` or `(ies)` such as *"{n} package(s) depend on it…"* are deliberately plural-neutral.
- The two *"{count} folder(s)"* and *"Uninstalled {n} program(s)"* strings are separate singular/plural
  entries: translate both (languages with more plural forms can reuse the same wording).
- Names of tools and products (Flatpak, Homebrew, Portage, `nix profile`…) and "Tap" (a Homebrew term) stay as they are.
