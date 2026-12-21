# Sources, citations and media

## Intent

cronicl has no way to tie real evidence (a scanned certificate, a census page, a photo, a web record) to a person,
a couple or a single fact. Today `cite:` is plain text and `portrait:` is one image per person. The owner wants to
keep PDFs, images, documents and links with the facts they support, use them both as a private research record
and, when they choose, on the published site, and attach them easily from the CLI and the TUI.

Whatever is built must stay close to GEDCOM's own model, because GEDCOM import and export are how the family moves
between tools.

## Goals

- A source (a document) is written once and cited from any number of facts, with a page or entry for each use.
- Files and links hang off sources, and also off person records, couple records and events for media that is not
  evidence (a wedding photo).
- GEDCOM `SOUR` records, `PAGE` and `OBJE`/`FILE` round-trip without loss through import and export.
- Today's plain-text `cite` keeps working unchanged, in the file, on the site and in GEDCOM.
- Attaching one document to one fact while researching takes one command or one TUI flow.
- Nothing new reaches the published site unless the owner opts in.

## Non-goals

- No inbox or batch import of a folder of scans. Documents arrive one at a time.
- No `QUAY` (quality) field, no separate repository records, no source templates (Evidence Explained style).
  Import sets `QUAY` aside like any other unmapped tag.
- No thumbnails, resizing, OCR or text extraction. Files are copied unchanged.
- No change to `portrait:`.
- No `source rename` command in this work (see "Later").

## Anti-goals

- A document reaching the published site because the owner forgot a flag.
- A source silently dropped, merged or invented on import, export or rewrite.
- Two places that say the same thing about a source (title or file written on every fact that uses it).

## Constraints

- SPEC principles hold: one fact in one place, nothing guessed, readers report conflicts. Every top-level key of
  `family.yml` is a record, so sources cannot live there.
- Writers follow the existing rules: preview by default, `--apply`/`-a` to write, change only the lines needed, keep
  comments and order, check and prepare every file before replacing any (`core/safewrite.py`, `core/inplace.py`).
- Paths stay inside `media/` under the rules in `core/media.py` (`safe_relative`, `resolve`).
- No new dependencies.
- GEDCOM export stays 5.5.1.

## Approaches

1. **Everything inline.** `cite` grows a mapping form with title and files, and records and events get `media:`.
   Easy to read by hand, but a census that backs five people is written five times, which breaks "one fact, one
   place", and export has to guess which copies are one source.
2. **Sources defined once in `sources.yml`, cited by id (chosen).** Mirrors GEDCOM `SOUR` records, citations with
   `PAGE`, and `OBJE`, so it round-trips without loss. Plain-text `cite` stays valid. Costs a second file and ids to
   keep in step, which `check` already knows how to police.
3. **A sidecar file per document** (`media/ada-death.pdf.yml`) that names the people it is about. Fits files but not
   links, scatters metadata across many files, and points the opposite way to GEDCOM (fact to source), so export
   would have to invert it.

The owner chose 2.

## Design

### 1. The data folder

```
site.yml
family.yml (or family/)
sources.yml      new, optional: every source
media/           portraits, record media, and media/sources/ for source files
archive/
```

`sources.yml` is optional. Its absence means no sources. It is one file only; there is no `sources/` folder form.

**Format version (owner's decision).** Everything in this design is format version 4: `schema_version: 4` in
`site.yml`. cronicl reads 3 and 4. Version 3 means exactly today's SPEC, so in a version-3 folder a `sources.yml`, a
citation mapping or a `media:` key is reported as `E-NEEDS-SCHEMA-4` (one issue per file and line, with a message
that says to set `schema_version: 4`), not as shape errors. `init` writes 4. The first CLI or TUI write that adds a
source, a citation mapping or media to a version-3 folder also sets `schema_version: 4` in `site.yml`, in the same
diff and the same prepare-then-replace write. SPEC §2 and §8 say which version each rule belongs to, and the
conformance suite gets cases for both versions. An older cronicl, which accepts only 3, then stops with its existing
`E-SCHEMA-VERSION` instead of a list of shape errors.

### 2. `sources.yml`

A mapping. Each key is a source id, under the same rules as a person id (`^[a-z0-9]+(-[a-z0-9]+)*$`, at most 64
characters). Each value is a mapping:

| Key | Shape | Meaning | GEDCOM |
|---|---|---|---|
| `title` | text, expected (a missing title is a warning) | what the source is | `SOUR.TITL` |
| `author` | text | who made it | `SOUR.AUTH` |
| `publication` | text | publisher, date, archive reference | `SOUR.PUBL` |
| `repository` | text | where it is kept | `REPO.NAME`, one `REPO` record per distinct text |
| `note` | text | a remark | `SOUR.NOTE` |
| `files` | list of media entries | the document's files | `SOUR.OBJE` |
| `links` | list of media entries | where it is online | `SOUR.OBJE` with a URL `FILE` |
| `publish` | `true` or `false` | overrides `site.yml` `media.publish` for this source's files and links | none |
| `refs` | mapping | ids elsewhere: `gedcom` (the record's xref in an imported file) | the `SOUR` xref |
| `x-...` | anything | the owner's own keys | none |

```yaml
census-1851-ockham:
  title: 1851 Census, Ockham, Surrey
  repository: The National Archives
  publication: HO 107/1604
  files: [sources/census-1851-ockham.pdf]
  links: ["https://www.familysearch.org/ark:/61903/1:1:XXXX"]
```

### 3. Citations

`cite` on a dated fact or an event accepts, as now, text or a list, and the list may now mix text and mappings:

```yaml
birth:
  date: 1815-12-10
  cite:
    - {source: census-1851-ockham, page: folio 12}
    - Parish register, St George Hanover Square
death: {date: 1852-11-27, cite: {source: death-cert-ada, page: entry 214}}
```

A citation mapping has `source` (required, a source id), and optionally `page` (`PAGE`), `note` (`NOTE` under the
citation) and `media` (media entries for this one use, `OBJE` under the citation). A plain-text cite is unchanged in
meaning.

### 4. Media entries

Used by `media:` on records and events, and by a source's `files` and `links`. One entry is either a string or a
mapping:

- A string is a URL when it starts with `http://` or `https://`, otherwise a path under `media/`.
- A mapping has exactly one of `file` or `url`, plus optional `title` (`OBJE.TITL`) and `publish` (`true`/`false`).

`media:` is allowed on a person record, a couple record and any event (including `birth` and `death`), as a list of
media entries. A file may be any type. The portrait rules (images only, at most 1 MB) do not apply.

### 5. Publishing

`site.yml` gets `media: {publish: false}`; `false` is the default when the key is absent. It covers source files and
links, citation media and record media. A source's `publish:` overrides it for that source; an entry's `publish:`
overrides both.

**Text fields.** Without any opt-in the site publishes a source's `title`, `author`, `publication` and `repository`
(a bibliography entry, the same kind of thing a plain-text cite shows today) and a citation's `page`. A source's
`note`, a citation's `note` and `x-` keys are never published, following the precedent of a couple's `note` (SPEC
§4.5).

**Redaction is per citation.** A citation is visible when the fact it sits on is visible under today's privacy
rules. A source is visible when at least one of its citations is. A source with no visible citation gets no page,
no entry on the Sources page and no files in `out/`. A source page lists only its visible citations; it never names
or counts the hidden ones. A visible source's files and links follow the `publish` rules above: once the owner has
opted a source in, its files are published even if a living person also cites it, because the opt-in is the
owner's statement that the document is fit to show.

**Record and event media** are published only when the person (or, for a couple, both partners) and the fact are
visible, and the `publish` rules allow it.

### 6. Checking

New codes. File and line as always; a problem in `sources.yml` names `sources.yml:LINE`.

| Code | Level | When |
|---|---|---|
| `E-NEEDS-SCHEMA-4` | error | a version-3 folder uses `sources.yml`, a citation mapping or `media:` (section 1) |
| `E-BAD-SOURCES` | error | `sources.yml` cannot be parsed or is not a mapping |
| `E-SOURCE-KEY` | error | a key in `sources.yml` is not a valid id |
| `E-SOURCE-SHAPE` | error | a source is not a mapping, or a field has the wrong shape |
| `E-DANGLING-SOURCE` | error | a citation names a source that does not exist |
| `W-SOURCE-NO-TITLE` | warning | a source with no `title` |
| `W-SOURCE-UNUSED` | warning | a source nothing cites |
| `W-MEDIA-MISSING` | warning | a media path that does not resolve to a file inside `media/` |
| `W-MEDIA-UNSAFE` | warning | a media path that would leave `media/` (absolute, `..`, symlink out) |
| `W-MEDIA-LARGE` | warning | a media file over 20 MB |
| `W-MEDIA-BAD-URL` | warning | a `url` that is not an http(s) address with a host |

Existing codes cover the rest: `W-UNKNOWN-KEY` for unknown keys in a source or citation, `W-DUPLICATE-KEY` for a
source id written twice. The JSON Schema (`cronicl schema`) grows the citation and media shapes; a second schema, or
a second top-level definition, covers `sources.yml`. SPEC.md gets a new section for `sources.yml` and media, and the
conformance suite gets valid and invalid cases for each new code.

### 7. GEDCOM

**Import.**

- A level-0 `SOUR` record becomes a source, unless it is **title-only**: it has nothing but `TITL`, and no pointer to
  it carries `PAGE`, `NOTE` or `OBJE`. A title-only record stays a plain-text cite of its title, exactly as import
  does today. This is what cronicl's own export writes for a plain-text cite, so a plain-text cite survives export
  and re-import unchanged, and files from other tools lose nothing (a title-only record has nothing but the text).
- A source's id is the slug of its title, made unique with `-2`, `-3`; a record with no title uses the slug of its
  xref. `TITL`, `AUTH`, `PUBL`, `NOTE`, `REPO` (the name of the pointed-to
  repository) and `OBJE` map to the fields in section 2. `refs: {gedcom: "@S12@"}` on the source keeps the xref.
- A `SOUR` pointer on a fact becomes a citation mapping, with `PAGE` to `page`, `NOTE` to `note` and `OBJE` to
  `media`. An inline `SOUR` text (no pointer) stays a plain-text cite, as today.
- `OBJE` under `INDI`, `FAM` or an event becomes `media:` there. Level-0 `OBJE` records are resolved by pointer.
  `FILE` becomes `file` or `url` by the string rule in section 4. A local `FILE` path is kept as written and not
  copied; `check` then reports it as `W-MEDIA-MISSING` until the owner puts the file in `media/`.
- `QUAY`, `DATA`, `EVEN` under a citation and anything else not listed is set aside. Lines under a person's own
  records go to `archive/gedcom-extra.yml`, keyed by person id, as today. A citation's leftovers stay with that
  person's entry, with the `SOUR @S12@` pointer rewritten to name the new source id, so export can point it at the
  right record again. Leftovers of a level-0 `SOUR`, `REPO` or `OBJE` record go to a new file,
  `archive/gedcom-extra-sources.yml`, keyed by source id (a separate file, because a source id may equal a person
  id). Export writes these back under the matching `SOUR` record, the way it writes a person's leftovers back today.
- Import still refuses a folder whose `family.yml` has people, and now also one whose `sources.yml` has sources.

**Export.** Each source becomes one `SOUR` record, with `REPO` records for distinct `repository` texts. Each
citation mapping becomes a `SOUR` pointer with `PAGE`, `NOTE` and `OBJE`. Plain-text cites export as today (one
`SOUR` record per distinct text). `media:` becomes `OBJE` with `FILE`, `FORM` (from the extension) and `TITL`.
Export ignores `publish`, because export is the owner's own copy. Privacy works as today: without
`--include-living`, citations and media on living people are left out, and a source with no remaining citation is
not written (matching how `collect_cites` treats plain-text cites now).

### 8. CLI

All writers preview by default and need `-a`.

```
cronicl source add TITLE [--id ID] [--file PATH]... [--link URL]... [--author A] [--publication P]
                   [--repository R] [-a]
cronicl source list [--unused] [--format json]
cronicl source show ID
cronicl cite SOURCE TARGET... [--page P] [-a]
cronicl cite TARGET --new TITLE [--file PATH]... [--link URL]... [--page P] [-a]
cronicl attach TARGET FILE_OR_URL [--title T] [-a]
```

- **Ids.** `source add` makes the id from the title slug unless `--id` is given. A clash is refused with the
  existing source named.
- **Files.** `--file` and `attach` copy the file into `media/`: source files to `media/sources/<id>.<ext>` (with
  `-2` for a second file), record media to `media/<person-or-couple-id>/<original-name>`. A path already inside
  `media/` is referenced, not copied. The preview names the copy and its size. The copy happens in the same
  prepare-then-replace step as the YAML write.
- **Targets** (fact addresses). `PERSON` or `COUPLE` alone means the record itself (for `attach` only).
  `PERSON.birth`, `PERSON.death`, `PERSON.<type>` for an event, `PERSON.<type>:N` (1-based, in written order) when
  the person has more than one of that type. Couples: `"a + b.marriage"`. Ids never contain dots, so the split is
  unambiguous. An unknown or ambiguous target fails before anything is written and lists the valid targets for that
  record.
- `cite SOURCE TARGET...` takes several targets because one census backs a household. Every target is named, so this
  is not a bulk form.
- `cite TARGET --new TITLE` makes the source and cites it in one step, for the common case of one document for one
  fact.
- `show ID` lists each citation with its source title, page and files.
- `source show ID` prints the source, its files and links, and every fact citing it with `file:line`.

### 9. TUI

- On a fact or event line, `a` offers "Citation…": a fuzzy source picker with "New source…" first. "New source…"
  asks for a title, then a file path (with completion, optional) and the page. The picker is the existing picker
  style; reuse, not a new widget, where it fits.
- On a person or couple, `a` offers "Media…": a file path or URL, then an optional title.
- A sources screen lists every source with how many facts cite it. Enter edits the source as its record (the same
  record view as a person). `o` on a source or media line opens the file with the system opener (`xdg-open`, `open`
  on macOS).
- Writes go through the existing diff review. A copied file appears in the review as an added file with its size.

### 10. Site

- A footnote for a citation mapping shows the source title and page, and links to `sources/<id>/`.
- The Sources page (`sources/index.html`, built today from plain-text cites) lists structured sources and
  plain-text cites together, sorted as today.
- A source page `sources/<id>/` shows its fields, the people and facts citing it, and its published files and links:
  images as inline images, everything else as links with type and size.
- A person page gets a "Media" block for that person's published `media:` and the published media of their events.
  It sits next to the gallery block. Media on a couple record or a couple event (the wedding photo) shows on both
  partners' pages, next to that partnership, the way couple-event citations are shown today; it is held back
  whenever the partnership's details are.
- Only published files are copied to `out/media/`. A source cited only by redacted people gets no page.
- `cronicl serve` watching (roadmap 1.1, if built) should include `sources.yml`.

## Phases

Each phase ships on its own and keeps everything working.

1. **Format.** `schema_version: 4`, SPEC section, `sources.yml` loader, citation and media shapes in the model, checks, JSON Schema,
   conformance cases, GEDCOM import and export. Site and CLI show structured cites as their title text, so nothing
   breaks.
2. **CLI.** `source add/list/show`, `cite`, `attach`, `show` changes.
3. **TUI.** Citation and media flows, sources screen, opener.
4. **Site.** `media.publish`, footnote links, source pages, media block, copying.

## Later

- `cronicl source rename OLD NEW`, updating every citation.
- `cronicl rename` does not move `media/<old-id>/` folders. The paths in `family.yml` stay valid as written, so
  nothing breaks, but the folder name goes stale. Moving it is later work.

## Left to the builder

- Module layout (a `core/sources.py` next to `core/media.py` is the obvious home), function names, and how the
  loader joins `sources.yml` to the tree.
- Exact message texts for the new codes.
- Source page and media block markup, in the style of the existing templates.
- TUI key hints, screen titles and the key that opens the sources screen (one not already bound).
- How `FORM` is derived from an extension for export.
- Tests first for each phase, in the existing style (`tests/conformance/`, `tests/tui/`, CLI tests).
