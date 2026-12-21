# Sources and media, phase 1: format, checks, schema, GEDCOM

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `schema_version: 4` data folders can hold `sources.yml`, structured citations and `media:` lists, all read, checked, specified, schema-validated and carried through GEDCOM import and export.

**Architecture:** A new `core/sources.py` owns the types (`MediaRef`, `Source`, `Citation`) and the `sources.yml` loader. `core/family.py` reads citation mappings and `media:` into the model while keeping today's `cite: list[str]` as display text, so the site, the CLI and the TUI keep working untouched. A new `core/sourcecheck.py` holds the new checks. GEDCOM import and export gain source, citation and media mapping.

**Tech Stack:** Python 3.11, the in-house `yamltext` loader (line-aware), pytest. Git runs through the host: `distrobox-host-exec git ...`.

**Spec:** `docs/superpowers/specs/2026-12-21-sources-and-media-design.md` (phase 1 of 4; CLI, TUI and site are separate plans).

## Global Constraints

- `schema_version: 4` for everything new. cronicl reads `3` and `4`; `init` writes `4`. A version-3 folder (or no `schema_version`) that uses `sources.yml`, a citation mapping or `media:` gets `E-NEEDS-SCHEMA-4`, one issue per file and line.
- Source ids: `^[a-z0-9]+(-[a-z0-9]+)*$`, at most 64 characters. Source fields: `title`, `author`, `publication`, `repository`, `note`, `files`, `links`, `publish`, `refs` (`gedcom`), `x-...`.
- Citation mapping keys: `source` (required), `page`, `note`, `media`. Plain-text `cite` stays valid, and a `cite` list may mix both.
- Media entry: a string (a URL when it starts with `http://` or `https://`, else a path under `media/`), or a mapping with exactly one of `file` or `url`, plus optional `title` and `publish`. `media:` is allowed on person records, couple records and every event including `birth` and `death`.
- New codes: `E-NEEDS-SCHEMA-4`, `E-BAD-SOURCES`, `E-SOURCE-KEY`, `E-SOURCE-SHAPE`, `E-DANGLING-SOURCE` (errors); `W-SOURCE-NO-TITLE`, `W-SOURCE-UNUSED`, `W-MEDIA-MISSING`, `W-MEDIA-UNSAFE`, `W-MEDIA-LARGE` (over 20 MB), `W-MEDIA-BAD-URL` (warnings). Unknown keys reuse `W-UNKNOWN-KEY`, a repeated source id reuses `W-DUPLICATE-KEY`.
- Paths stay inside `media/` under the rules of `core/media.py` (`safe_relative`, `resolve`). No new dependencies. GEDCOM export stays 5.5.1.
- GEDCOM import of a title-only `SOUR` (only `TITL`, and no pointer to it carries `PAGE`, `NOTE` or `OBJE`) stays a plain-text cite. Import refuses a folder whose `sources.yml` already has sources.
- Export ignores `publish`. Without `--include-living`, citations and media on living people are dropped, and a source left with no citation is not written.
- Out of scope here: CLI commands, TUI, site pages, `site.yml` `media:` settings (phases 2 to 4).

## Review Focus

- A `sources.yml` that is empty, only comments, or `{}`: no error and no sources.
- A source id equal to a person id: legal, since they are separate namespaces (and the GEDCOM leftovers go to a separate file for this reason).
- A media path `../x`, `/etc/passwd`, a symlink out of `media/`, or a `url` such as `javascript:alert(1)`: reported, never opened.
- A citation mapping with no `source`, a blank `source`, or `source:` set to a list: a shape error, never a crash.
- Two GEDCOM `SOUR` records with the same title: two sources with ids `x` and `x-2`, never merged.

---

### Task 1: Format version 4

**Files:**
- Modify: `src/cronicl/core/store.py`, `src/cronicl/core/model.py`, `src/cronicl/cli.py` (the `SITE_YML` template)
- Test: `tests/test_store.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `Tree.schema_version: int` (3 when `site.yml` has no `schema_version`, else the value), `Tree.data_dir: Path | None`, both set by `load_tree`.

- [ ] **Step 1: Write failing tests**
  - `test_schema_version_4_is_accepted` (`load_tree` of a folder with `schema_version: 4` has no `E-SCHEMA-VERSION`, `tree.schema_version == 4`).
  - `test_schema_version_3_still_accepted` (`tree.schema_version == 3`).
  - `test_missing_schema_version_reads_as_3`.
  - `test_schema_version_5_is_rejected` (`E-SCHEMA-VERSION`).
  - `test_init_writes_schema_version_4` (run `main(["init", ...])`, read `site.yml`, assert `schema_version: 4` in it).
- [ ] **Step 2: Run** `uv run pytest tests/test_store.py tests/test_cli.py -q`. Expected: the five new tests FAIL.
- [ ] **Step 3: Implement.** `load_site_text` accepts `"3"` and `"4"`. Add the two `Tree` fields (`schema_version: int = 3`, `data_dir: Path | None = None`); `load_tree` sets them. Change `SITE_YML` to `schema_version: 4`.
- [ ] **Step 4: Run** the full suite `uv run pytest -q -x`. Expected: PASS. Fix any fixture that asserts the literal `schema_version: 3` written by `init`.
- [ ] **Step 5: Commit** `feat: accept schema_version 4`.

### Task 2: `sources.yml` loader

**Files:**
- Create: `src/cronicl/core/sources.py`
- Modify: `src/cronicl/core/model.py` (`Tree.sources: dict[str, Source]`), `src/cronicl/core/store.py`
- Test: `tests/test_sourcesfile.py`

**Interfaces:**
- Produces (all in `core/sources.py`):
  - `@dataclass MediaRef: file: str | None; url: str | None; title: str | None; publish: bool | None; line: int | None`
  - `@dataclass Source: id: str; title: str | None; author: str | None; publication: str | None; repository: str | None; note: str | None; files: list[MediaRef]; links: list[MediaRef]; publish: bool | None; gedcom_id: str | None; extra: dict; line: int | None; raw: object`
  - `@dataclass Citation: source: str | None; text: str | None; page: str | None; note: str | None; media: list[MediaRef]; line: int | None` (a plain-text cite has only `text`; a structured one has `source`)
  - `parse_media(value, issues: list[Issue], where: str, path: str, line: int | None) -> list[MediaRef]` (value is the list under a `media:`, `files:` or `links:` key; a string entry is a URL when it starts with `http://` or `https://`, else a path; a bad shape appends `E-RECORD-SHAPE` and skips the entry)
  - `load_sources_text(raw: str | None, schema_version: int = 4) -> tuple[dict[str, Source], list[Issue]]`
  - `load_sources(data_dir: Path, schema_version: int) -> tuple[dict[str, Source], list[Issue]]` (no file: `({}, [])`)
- Consumes: `yamltext.load_text`, `core/slug.is_valid_id`, `validate.unknown_keys` (for `W-UNKNOWN-KEY`).

- [ ] **Step 1: Write failing tests** in `tests/test_sourcesfile.py`:
  - `test_valid_source_loads_every_field` (the spec's `census-1851-ockham` example: title, repository, publication, one file, one link; `files[0].file == "sources/census-1851-ockham.pdf"`, `links[0].url` set).
  - `test_empty_or_comment_only_file_is_fine` (parametrized: `""`, `"# nothing\n"`, `"{}\n"`; no sources, no issues).
  - `test_not_a_mapping_is_E_BAD_SOURCES` and `test_unparseable_is_E_BAD_SOURCES_with_line`.
  - `test_bad_key_is_E_SOURCE_KEY` (`Census 1851:` and `UPPER:` at their lines).
  - `test_source_not_a_mapping_is_E_SOURCE_SHAPE`; `test_list_where_text_expected_is_E_SOURCE_SHAPE` (`title: [a]`).
  - `test_no_title_warns` (`W-SOURCE-NO-TITLE` at the source's line); `test_unknown_key_warns_but_x_keys_do_not`.
  - `test_duplicate_source_id_warns` (`W-DUPLICATE-KEY`, the later one wins).
  - `test_media_entry_forms` (string path, string URL, `{file, title}`, `{url, publish: true}`; a mapping with both `file` and `url`, or neither, gives `E-RECORD-SHAPE`).
  - `test_version_3_folder_with_sources_yml_is_E_NEEDS_SCHEMA_4_once` (`path == "sources.yml"`, `line == 1`).
  - `test_load_tree_exposes_sources` (`tree.sources["census-1851-ockham"].title`).
- [ ] **Step 2: Run** `uv run pytest tests/test_sourcesfile.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the types and loaders above. Text fields follow `family._text` (a non-string is a shape error here, since sources are new and strict). `load_tree` calls `load_sources(data_dir, tree.schema_version)` after `load_site`, appends its issues, and fills `tree.sources`.
- [ ] **Step 4: Run** the new test file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: read sources.yml`.

### Task 3: Citations and media in the family reader

**Files:**
- Modify: `src/cronicl/core/family.py`, `src/cronicl/core/model.py`, `src/cronicl/core/store.py`
- Test: `tests/test_citations_read.py`

**Interfaces:**
- Consumes: `Source`, `Citation`, `MediaRef`, `parse_media` from Task 2.
- Produces:
  - `parse_cites(value, sources: dict[str, Source], issues: list[Issue], where: str, path: str, line: int | None) -> list[Citation]` in `core/sources.py`. A string item is a plain-text citation, a mapping with `source` is structured, anything else appends `E-RECORD-SHAPE` (a mapping with no usable `source` string is a shape error).
  - `cite_text(citation: Citation, sources: dict[str, Source]) -> str`: the plain text, or the source's title, or the source id when the title is missing or the source is unknown.
  - Model: `Event.citations`, `LifeEvent.citations`, `Partnership.citations` (`list[Citation]`); `Person.media: list[MediaRef]`; `Event.media`, `LifeEvent.media`, `Partnership.media`; `Person.couple_media: dict[str, list[MediaRef]]` (partner id to the couple record's `media:`).
  - `read_family(data_dir, sources: dict[str, Source] | None = None)` and `read_family_texts(files, data_dir=Path("."), sources=None)`.
- Existing `LifeEvent.cite`, `Partnership.cite` and the `cite` inside `Event.extra` become the display-text list (`cite_text` of each citation), so nothing downstream changes.

- [ ] **Step 1: Write failing tests** in `tests/test_citations_read.py` (use the `write_family` fixture, build a `sources.yml` next to it, call `load_tree`):
  - `test_birth_cite_mapping_keeps_display_text` (`birth: {date: 1815, cite: {source: census-1851-ockham, page: folio 12}}`: `person.birth.extra["cite"] == ["1851 Census, Ockham, Surrey"]`, `person.birth.citations[0].page == "folio 12"`).
  - `test_mixed_cite_list` (a mapping plus `Parish register`: two citations, one with `source is None`).
  - `test_event_and_partnership_cites` (a life event and a couple's marriage event).
  - `test_media_on_person_event_vital_and_couple` (all five places end up in `Person.media`, `LifeEvent.media`, `Event.media`, `Partnership.media`, `Person.couple_media["bob"]`).
  - `test_citation_without_source_is_shape_error` (parametrized `{page: 3}`, `{source: ""}`, `{source: [a]}`: `E-RECORD-SHAPE` at the item's line; reading continues).
  - `test_unknown_source_keeps_the_id_as_text` (display text is the id; the dangling error comes from Task 4, not here).
  - `test_plain_text_cites_unchanged` (existing behaviour, no `citations` with a `source`).
- [ ] **Step 2: Run** `uv run pytest tests/test_citations_read.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Replace `_texts(entry.get("cite"))` uses in `family.py` with `parse_cites` plus `cite_text`, and parse `media:` with `parse_media`, at the five places listed. `load_tree` passes `tree.sources` into `read_family`.
- [ ] **Step 4: Run** the new file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: read structured citations and media`.

### Task 4: Checks

**Files:**
- Create: `src/cronicl/core/sourcecheck.py`
- Modify: `src/cronicl/core/familycheck.py`, `src/cronicl/core/check.py`
- Test: `tests/test_sources_check.py`

**Interfaces:**
- Consumes: `Tree.sources`, `Tree.schema_version`, `Tree.data_dir`, the model fields of Task 3, `core/media.resolve` and `safe_relative`.
- Produces: `source_issues(tree: Tree) -> list[Issue]` in `sourcecheck.py` (dangling and unused sources, all media warnings, over every place media or a citation can sit), called from `check_tree` inside `guard("sources", ...)`.

- [ ] **Step 1: Write failing tests** (each builds a folder with `site.yml` at `schema_version: 4` unless named otherwise; assert `(code, path, line)`):
  - `test_dangling_source` (`E-DANGLING-SOURCE` at the citation's line in `family.yml`).
  - `test_unused_source` (`W-SOURCE-UNUSED` at the source's line in `sources.yml`); `test_cited_only_by_a_couple_event_counts_as_used`.
  - `test_media_missing`, `test_media_unsafe` (parametrized `../x.pdf`, `/etc/passwd`, `a//b.pdf`, and a symlink pointing out of `media/`: `W-MEDIA-UNSAFE`, and the target is never read), `test_media_large` (a 20 MB + 1 sparse file: `W-MEDIA-LARGE`; exactly 20 MB: none), `test_media_bad_url` (parametrized `javascript:alert(1)`, `http://`, `https:///x`, `ftp://x`: `W-MEDIA-BAD-URL`).
  - `test_media_checked_on_source_files_and_links_and_citation_media`.
  - `test_v3_folder_using_new_shapes_is_E_NEEDS_SCHEMA_4_once_per_use` (cite mapping, `media:` on a person, a couple, a vital and an event: one issue per line; the folder's other checks still run).
  - `test_unknown_key_in_citation_and_media_warns` (`W-UNKNOWN-KEY`, with the suggestion `pgae` to `page`).
  - `test_existing_shape_checks_accept_mapping_items_in_cite` (no `E-RECORD-SHAPE` for a valid mixed list).
- [ ] **Step 2: Run** `uv run pytest tests/test_sources_check.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `familycheck.py` add `"media"` to `PERSON_KNOWN`, `VITAL_KNOWN`, `EVENT_KNOWN`, `COUPLE_KNOWN`; teach `_shape` and a new `_cites(raw_value, owner, source, out)` that a `cite` list item may be text or a mapping with keys `{source, page, note, media}`; report `E-NEEDS-SCHEMA-4` there when `schema_version < 4` (pass the version through `family_person_issues(person, schema_version=4)`). `sourcecheck.py` implements the rest; media size and existence use `resolve`.
- [ ] **Step 4: Run** the new file and the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: check sources, citations and media`.

### Task 5: JSON Schema, conformance suite, SPEC

**Files:**
- Modify: `src/cronicl/core/schema.py`, `src/cronicl/cli.py` (`cmd_schema`), `tests/test_conformance.py`, `tests/conformance/README.md`, `SPEC.md`
- Create: conformance cases under `tests/conformance/valid/` and `tests/conformance/invalid/`

**Interfaces:**
- Produces: `FAMILY_SCHEMA` accepts citation mappings and `media:`; new `SOURCES_SCHEMA` (draft 2020-12) for `sources.yml`; `cronicl schema [family|sources]` (default `family`).
- Conformance cases that need more than one file are folders: `tests/conformance/{valid,invalid}/<name>/` holding `family.yml`, optional `sources.yml` and optional `site.yml` (default `title: T` plus `schema_version: 4`). `# expect:` lives on line 1 of `family.yml` and items are `CODE@LINE` (in `family.yml`) or `CODE@FILE:LINE`, for example `E-SOURCE-KEY@sources.yml:3`. Single-file cases keep working.

- [ ] **Step 1: Write failing tests.** Extend `tests/test_conformance.py` so the runner also collects the case folders; validate `sources.yml` against `SOURCES_SCHEMA` with the existing small validator. Add cases (each its own folder): valid `sources-basic`, `citations-mixed`, `media-everywhere`; invalid `E-DANGLING-SOURCE`, `E-BAD-SOURCES`, `E-SOURCE-KEY`, `E-SOURCE-SHAPE`, `E-NEEDS-SCHEMA-4` (its `site.yml` says 3), `W-SOURCE-NO-TITLE`, `W-SOURCE-UNUSED`, `W-MEDIA-BAD-URL`, `W-MEDIA-UNSAFE`, `W-MEDIA-MISSING`. Add `test_schema_subcommand_prints_sources_schema` to `tests/test_cli.py`.
- [ ] **Step 2: Run** `uv run pytest tests/test_conformance.py tests/test_cli.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the schema additions (`_CITE_ITEM` = text or citation object; `_MEDIA_ENTRY`; `media` array on person, couple, `_FACT` mapping and `_EVENT`), `SOURCES_SCHEMA`, and `cmd_schema`'s optional argument.
- [ ] **Step 4: Update `SPEC.md`** with a new section for `sources.yml`, citation mappings, media entries and the new codes in section 6, and the version-4 rule in section 2 and 8. Copy the field tables and code table from the design doc, section 2 to 6. Update `tests/conformance/README.md` for the folder form.
- [ ] **Step 5: Run** the full suite. Expected: PASS.
- [ ] **Step 6: Commit** `feat: schema, conformance cases and spec for sources and media`.

### Task 6: GEDCOM import

**Files:**
- Modify: `src/cronicl/core/gedcom.py`, `src/cronicl/core/emit.py`
- Test: `tests/test_gedcom_sources.py`

**Interfaces:**
- Consumes: `Source`, `Citation`, `MediaRef` (Task 2), the model fields (Task 3).
- Produces: `ImportResult.sources: list[Source]`; `write_import_family` also writes `sources.yml` (when there are sources), `archive/gedcom-extra-sources.yml` (source-level leftovers, keyed by source id) and sets `schema_version: 4` in `site.yml` in the same `write_files` call. `import_refusal` also refuses a `sources.yml` that already has sources. `emit` gains `sources(specs) -> str` and cite/media emission for citation mappings.

- [ ] **Step 1: Write failing tests** in `tests/test_gedcom_sources.py` (GEDCOM text in, `import-gedcom --apply`, then `load_tree`):
  - `test_source_with_page_and_media_becomes_a_source_and_citation` (`SOUR` record with `TITL`, `AUTH`, `PUBL`, `REPO` pointer to a repository record with `NAME`, `OBJE` with `FILE` and `FORM`; a `BIRT` with `SOUR @S1@` / `PAGE 12`: `tree.sources` has the title, author, publication, repository name, one file; the birth citation has `source` and `page == "12"`).
  - `test_title_only_source_stays_plain_text` (no source is created, `birth.extra["cite"] == ["Book"]`).
  - `test_title_only_but_pointer_has_page_is_a_source`.
  - `test_same_title_twice_gives_distinct_ids` (`x`, `x-2`; also a record with no `TITL` uses the slug of its xref).
  - `test_source_keeps_gedcom_xref_in_refs`.
  - `test_obje_under_indi_fam_and_event_become_media` (a URL `FILE` becomes `url`, a path becomes `file` kept as written, `TITL` becomes `title`, level-0 `OBJE` is resolved by pointer).
  - `test_citation_leftovers_stay_with_the_person_with_the_new_id` (`QUAY` under a citation: in `gedcom-extra.yml` under the person with `SOUR <new source id>`).
  - `test_source_level_leftovers_go_to_the_sources_extra_file` (`DATA` under a level-0 `SOUR`: in `archive/gedcom-extra-sources.yml`, keyed by source id, even when a person has that id).
  - `test_import_sets_schema_version_4_only_when_sources_exist`.
  - `test_import_refuses_when_sources_yml_has_sources`.
  - `test_import_without_sources_is_unchanged` (existing fixtures still import byte-identically).
- [ ] **Step 2: Run** `uv run pytest tests/test_gedcom_sources.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Extend `Sources.from_nodes` to build `Source` objects (id from the title slug via `core/slug.fold_slug`, uniqueness suffix `-2`, `-3`) and decide title-only per the constraint; `Sources.cite` returns a `Citation`; `_event` and the individual and family readers fill `citations` and `media`, with display text kept in `cite`. Rewrite `SOUR @Sn@` in `gedcom_extra` leftovers to the new id. `emit` writes citation mappings in flow style when short, and `sources.yml` via the same quoting helpers.
- [ ] **Step 4: Run** the new file, then the full suite including `tests/test_gedcom_roundtrip.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: import GEDCOM sources, citations and media`.

### Task 7: GEDCOM export

**Files:**
- Modify: `src/cronicl/core/gedcom_export.py`, `src/cronicl/cli.py` (the export command reads `sources.yml` and the new extra file)
- Test: `tests/test_gedcom_export.py` (add), `tests/test_gedcom_roundtrip.py` (add)

**Interfaces:**
- Consumes: `Tree.sources`, citations and media of the model.
- Produces: `read_gedcom_extra_sources(text: str | None) -> dict[str, str]` (same shape as `read_gedcom_extra`, keyed by source id); `collect_cites` also assigns a `SOUR` xref to every source that has a visible citation.

- [ ] **Step 1: Write failing tests:**
  - `test_structured_citation_exports_pointer_with_page_note_and_obje` (`SOUR @S1@`, `PAGE`, `NOTE`, `OBJE` with `FILE` and `FORM` from the extension, `TITL`).
  - `test_source_record_has_titl_auth_publ_repo_obje` and `test_repository_texts_share_one_REPO_record`.
  - `test_media_on_person_family_and_event_exports_obje` (a URL has `FORM` omitted).
  - `test_plain_text_cites_export_as_before` (unchanged output for an existing fixture).
  - `test_living_person_citation_dropped_without_include_living` (the source is absent; with `--include-living` it is present).
  - `test_publish_flag_is_ignored_by_export`.
  - `test_source_leftovers_written_back_under_the_matching_SOUR`.
  - In `test_gedcom_roundtrip.py`: `test_sources_round_trip_without_loss` (import, export, import again: same sources, same citations, same media, over three trips), `test_plain_text_cite_survives_a_round_trip_as_plain_text`.
- [ ] **Step 2: Run** `uv run pytest tests/test_gedcom_export.py tests/test_gedcom_roundtrip.py -q`. Expected: new tests FAIL.
- [ ] **Step 3: Implement** in `gedcom_export.py`: assign source xrefs next to the plain-text ones (plain-text cites keep their numbering order; sources follow), write level-0 `SOUR` records and `REPO` records, `fact_tail` writes `PAGE`, `NOTE` and `OBJE` under a citation, and `individual`, `family` write `OBJE` for `media`. A tiny extension to `FORM` mapping (`pdf`, `jpg`/`jpeg` to `jpeg`, `png`, `gif`, `tif`/`tiff`, `bmp`, `txt`, `html`; anything else the bare extension).
- [ ] **Step 4: Run** the two files, then the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: export sources, citations and media to GEDCOM`.

### Task 8: Docs and changelog

**Files:**
- Modify: `README.md` (file format and GEDCOM sections), `CHANGELOG.md`, `docs/roadmap.md` (record that phases 2 to 4 remain)

- [ ] **Step 1:** Add the data-folder entry for `sources.yml`, a short "Sources and media" section (the format only; the commands arrive in phase 2), and the GEDCOM notes. Add a CHANGELOG entry under a new unreleased heading. In `docs/roadmap.md` add the three remaining phases, pointing at the design doc.
- [ ] **Step 2: Run** `uv run pytest -q`. Expected: PASS.
- [ ] **Step 3: Commit** `docs: sources and media format`.
