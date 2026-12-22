# Changelog

## Unreleased

- Add: sources and media (format version 4). `sources.yml` describes each document once (title, author, publication,
  repository, note, files, links); `cite:` may hold mappings (`source`, `page`, `note`, `media`) beside plain text;
  `media:` attaches files under `media/` and web links to a person, a couple, `birth`, `death` and any event.
  `check` reports unknown and unused sources and missing, unsafe or large files and bad links (`E-NEEDS-SCHEMA-4`,
  `E-BAD-SOURCES`, `E-SOURCE-KEY`, `E-SOURCE-SHAPE`, `E-DANGLING-SOURCE`, `W-SOURCE-NO-TITLE`, `W-SOURCE-UNUSED`,
  `W-MEDIA-MISSING`, `W-MEDIA-UNSAFE`, `W-MEDIA-LARGE`, `W-MEDIA-BAD-URL`), and `cronicl schema sources` prints the
  schema of `sources.yml`. `schema_version: 3` is still read, and `cronicl init` now writes 4. GEDCOM import and
  export map `SOUR`, `REPO`, `PAGE` and `OBJE` to and from sources, citations and media. The TUI screens and
  publishing come in later changes; the site shows a source's title as it shows a plain `cite`. An
  existing folder keeps its old `family.schema.json`: run `cronicl schema > family.schema.json` to update it.
- Add: `cronicl source add|list|show`, `cite` and `attach` write and read sources, citations and attached files
  from the command line, with a preview unless `-a`. A document is copied into `media/` in the same write that adds
  its record, and the first such write turns a version 3 folder into version 4. `show ID` lists each fact's
  citations and media.
- Add: the TUI cites and attaches evidence. On a birth, death or event line `a` offers *cite a source* (an existing
  source or a new one made on the spot, with the page) and *attach a file or link*; `F3` lists the sources, and a
  source opens to edit its fields, add a file or link and see which facts cite it. `o` opens a file or link with
  the system opener. A document is copied into `media/` only when the changes are written, and the review lists it
  as a new file.
- Fix: tree connectors crossed each other more often than they had to, most visibly in a focused tree. Ancestors
  now sit in the row just above their children instead of staying in the top rows with a long line down, each
  partner of a couple is drawn on the side of their own parents, and the child lines under one row of couples are
  stacked so that a couple's lines do not cut through another couple's. On a 188-person tree this removes every
  crossing from the focused trees and about half of them from the full tree.

## 1.5.0

- Change: a site with `privacy.living: placeholder` and no `privacy.id_salt` is now an error (`E-PRIVACY-NO-SALT`) and
  `build` refuses it, because unsalted placeholder ids can be guessed from names. Add any random `id_salt` (`cronicl
  init` writes one). (#39)
- Change: the version is now written only in `src/cronicl/__init__.py`, and the PyPI publish step is pinned to a
  commit. (#45)
- Fix: `build --out` could delete the data folder when the data lived in a folder named like one the build generates
  (`data/`, `tree/`, `people/` ...) directly inside the output folder. It now refuses such an output folder, and
  refuses to clear `data/`, `tree/` and the like from an output folder a cronicl build did not write. A build marks
  its own output with a `.cronicl-build` file; output from older versions is still recognised, and unrelated files
  such as `CNAME` are kept as before. (#23)
- Fix: `init` no longer overwrites an existing `family.yml`, `family/` folder or `family.schema.json`, for example one
  written by `import-gedcom` before `init`. (#24)
- Fix: `edit mark-living`/`mark-deceased` no longer moves a bio line starting with `#` out of the bio, edits the copy
  the reader uses when a key is written twice, and refuses records that use YAML anchors or aliases. (#25)
- Fix: `cronicl edit`, `rename`, `new` and `import-gedcom` now check that what they write is readable YAML and replace
  each file atomically, so a crash can no longer truncate family.yml. A command that writes several files (a rename, an
  import) replaces them one after another; if one replace fails, the error names the files already written. (#26)
- Fix: a `family.yml` that holds only `{}` no longer gets records written after the braces, an id with a trailing
  newline is no longer valid, and `family/` ignores dot-files such as `._people.yml`. (#25)
- Fix: names and notes containing NEL, C1 control characters or U+FFFE/U+FFFF are now escaped, so a GEDCOM import can
  no longer add a stray person or leave family.yml unreadable. (#27)
- Fix: several actions in the terminal app crashed it, losing every change not yet written: saving raw text that would
  leave the file unreadable, Ctrl+E on a partner with no couple record, a new child or parent that could not be added,
  Ctrl+N in an empty `family/` folder (the first person now goes into `family/people.yml`), a proposed fix that could
  not be applied, and `e` with an `$EDITOR` that does not exist. Each now shows a message instead; a refused write
  during a GEDCOM import does too. (#28)
- Fix: pressing Enter twice quickly in the "Add a child" or "Add a parent" picker could add the same person twice.
  (#29)
- Fix: in the terminal app, the parent and child pickers never offer a loop through an adoptee's birth family and no
  longer offer an existing child again, and the partner picker skips the person's own parents and children. (#29)
- Fix: `cronicl check` now finds a person who is their own ancestor through birth parents even when adoptive parents
  are recorded, and names every person in the loop. (#30)
- Fix: saving several files in the terminal app is now all or nothing: if one file is read-only nothing is written,
  and if a write still fails partway the review says which files were saved and stops showing them as pending. (#31)
- Fix: a file that was only touched (by a sync tool or `git checkout`) no longer blocks saving in the terminal app;
  only a real change to its content does. Files it creates get the usual permissions instead of 0600. (#31)
- Fix: `cronicl check` and `build` no longer take minutes on a large family that includes a marriage between
  relatives, such as an uncle and his niece. (#32)
- Fix: `cronicl show` no longer crashes for a person who has a child with no other parent recorded and also a couple
  record. (#33)
- Fix: warning fixes no longer lose a value by renaming a misspelt key onto one that exists, say when they would
  remove a death's place, note or cite (the "they are alive" option now says what it removes), and offer to rewrite a
  GEDCOM-style death date such as `12 MAR 1950`. (#34)
- Fix: a separation followed by a divorce now ends the same partnership even after an engagement, and a divorce dated
  before the marriage is reported as `W-END-BEFORE-START`. (#35)
- Fix: GEDCOM import keeps the first of two records with the same id, and the first HUSB and WIFE of a family, instead
  of mixing up parents and marriages; a child listed in two families is linked to the first; and it refuses to add to
  a family.yml that cannot be read. Each of these is reported as a warning or error. (#36)
- Fix: civil unions, partnerships, separations, your own event types, engagements before a marriage, shared notes, and
  dual, interpreted or Gregorian-escaped dates now survive a GEDCOM export and import; ISO-8859-1 and Macintosh files
  are read too. A burial or other event whose date cannot be converted keeps it as text instead of coming back as an
  unknown tag. (#37)
- Fix: `import-gedcom`, `export-gedcom` and `serve` report bad files, folders and ports as `error:` lines instead of
  crashing; huge or deeply nested GEDCOM files no longer stall or crash, and the import preview says when `--apply`
  would refuse; a file that yields no people is refused. (#38)
- Fix: the published JSON no longer carries couple notes or other partnership details that no page shows. (#39)
- Fix: a person who shares a name with someone else in the family no longer finds photos by name in the gallery
  (`check` warns `W-GALLERY-NAMESAKE`; set `refs.gallery`). Images in bios and the intro load only from `media/`
  (they now show on the person page, the side panel and the home page, and are copied to the output); any other
  image shows as its alt text. (#39)
- Fix: `cronicl search` follows `privacy.cutoff_years`, and placeholder GEDCOM export no longer orders families and
  children by the real ids of living people. In a full export, the children of a family are now listed in birth
  order. (#39)
- Fix: person pages, focused trees and the whole site build no longer grow out of control when cousins marry: each
  ancestor or descendant is listed in full once, under whoever is the fewest steps away, and as a short "listed
  elsewhere" note after that, with counts of different people (up to twelve generations); a focused tree reaches at
  most five generations and about 150 people, showing +N at the edges. (#40)
- Fix: the People page gives Cyrillic, CJK and other non-Latin surnames their own groups; the Places page lists
  entries oldest first (undated last) and includes places named by facts such as burials, so they get their map
  marker; undated facts show their value, place and date (a span reads "1900 to 1950" or "until 1950"). (#41)
- Fix: edit links URL-encode the file name, a contact address that already has a `?` gets a correct subject, and
  children are listed in birth order. (#41)
- Fix: the tree and timeline no longer break on a malformed address, double-clicking a person while zoomed out opens
  their line, and the selected person is centred beside the side panel; map pinch, map wheel zoom and gallery swipes
  behave properly (one level a wheel notch on the map). (#42)
- Fix: tree and timeline search ignore accents and word order like the People page, and links in a person's bio in the
  side panel work. (#42)
- Fix: the tree viewer works from the keyboard and with screen readers: Tab reaches each person and brings them into
  view, Enter selects and moves focus to the panel (closing it puts focus back), arrow keys pan the tree, and the
  search is a proper combobox. Outlines and map markers have enough contrast in both themes. (#43)
- Fix: terminal app: Ctrl+Q on the review screen no longer opens a second one, a couple-record warning jumps to its
  line, Enter in a place or event type keeps what you typed, and Esc asks before throwing away edited text. (#44)
- Fix: in the terminal app, adding a key under a value that is not a mapping (a `name` written as plain text, a
  `birth` written as a list) is refused with a message instead of crashing the app, and an unexpected error in any edit
  is reported without ending the session or losing what is staged. (#58)
- Fix: in the terminal app, a name or value containing square brackets (`[/b]`, `[x=`) no longer crashes the app: the
  person header, the "Use ..." and "Added: ..." rows, confirmations, messages and notifications show it as written.
  (#59)
- Fix: in the terminal app, the raw record pane (Ctrl+E) refuses text that would move a record under the one before it,
  turn it into a single value, or add a `...` or `---` line, instead of silently removing the person from the family.
  (#60)
- Fix: in the terminal app, Ctrl+Q asks before it quits while the raw record pane or the bio editor holds text you
  typed, as Esc already does. (#61)
- Fix: in the terminal app, Enter on the "Throw away what you typed?" question keeps the text instead of discarding it
  (y discards), the person picker no longer shows only "New person..." when the first 200 people are already excluded,
  and the free-choice hint says that Enter keeps what you typed. (#62)
- Fix: `cronicl new` on a family file that is not valid UTF-8 now stops with an error naming the file instead of a
  traceback, and writes nothing. (#45)

## 1.4.1

- Fix: in the terminal app, a person with children by more than one partner, or with some children recorded without
  a partner, listed one couple's children right below the partner, so they looked like part of the partnership. All
  children now come under one "Children" heading after the partners.

## 1.4.0

- New: in the terminal app, "Add a child" keeps the picker open so you can pick several children in a row (Esc when
  done), and "Add a parent" lets you pick both parents before it closes.

## 1.3.0

- The terminal editor's person list and person picker show each person's parents (`↑ Tom & Anne`) and first children
  (`↓ Sam, Pat +1`) as the terminal allows, so people who share a name can be told apart. A parent or child with a
  different surname from the person shows it.

## 1.2.0

- New: `cronicl --version` prints the installed version.

## 1.1.0

- Fix: the GEDCOM export header named cronicl version 0.1.0 whatever the installed version; it now names the real one.
- Python 3.10 is no longer supported: it reached end of life in October 2026. cronicl needs Python 3.11 or newer.
  Tests run on the oldest (3.11) and the newest (3.15) supported versions.
- New: `adoptive-parents` on a person, a list of at most two ids beside `parents` (birth parents). Either may be
  left out, so a person whose birth parents are unknown needs only `adoptive-parents`, and an `adoption` event needs
  no date. The tree, relatives and descendants use the adoptive parents when there are any; `show` and the terminal
  editor list both kinds. `cronicl new` takes `--adoptive-parents`, and `rename` follows the ids.
- GEDCOM: `FAMC` with `PEDI adopted` now imports as `adoptive-parents` (it was set aside), `ADOP` imports as an
  `adoption` event, and export writes both family links with `PEDI`, plus `ADOP`. A person with a birth family and an
  adoptive family no longer gets a `W-CHIL-CONFLICT` warning.
- The site draws an adopted child's line to the adoptive couple dotted. A person's page shows "Birth parents" when
  they are known, marks adoptive parents and adopted children, and a birth parent's page lists "Children raised by
  others".
- GEDCOM import no longer links a `PEDI foster` or `PEDI sealing` family as the person's birth parents; it warns
  (`W-PEDI-UNMAPPED`) and keeps the lines. `ADOP HUSB` and `ADOP WIFE` limit `adoptive-parents` to that one parent.
- New check `W-TOO-MANY-ADOPTIVE-PARENTS`. Date checks (`W-CHILD-BEFORE-PARENT`, `W-CHILD-AFTER-PARENT-DEATH`) look
  at birth parents only.

## 1.0.1

- Fix: a photo gallery served from the same address as the site, behind one login such as HTTP Basic auth, now shows
  its photos block. The browser sends its login with the gallery request when the gallery is on the site's own
  origin; a gallery on another address is still fetched without credentials. The README section "A gallery behind a
  login" describes the setup.
- Updated the locked Python dependencies and the GitHub Actions used by the workflows.

## 1.0.0

The first release of cronicl as a family-tree tool. (Version 0.1.0 on PyPI was an unrelated project that used the
name before; it is yanked, and this release follows it.)

- A family tree kept as plain YAML in one `family.yml` (or a `family/` folder), with a written format
  ([`SPEC.md`](SPEC.md)), a JSON Schema and a conformance suite.
- `cronicl check` validates the tree with the file and line of every problem.
- A full-screen terminal editor (run `cronicl` with no command) that shows a diff before it writes.
- GEDCOM import and GEDCOM 5.5.1 export.
- A static site generator: a pan-and-zoom tree, a person's line, a timeline, person pages, places, kinship, sources
  and an optional map. Living people can be shown, masked or hidden.
