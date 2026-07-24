# TERSE Specification Changelog

## 0.3.0

### Breaking

- **Handleization: hyphen → underscore.** `syntax/01-token-catalog.md`
  §8.2 has always specified step 4 as "Replace `-` (hyphen-minus) with
  `_`", but the prose in `TERSE.md`, `TERSE_Specification.md`, and
  `syntax/05-semantic-rules.md` contradicted the catalog by describing
  hyphens as "dropped". The token catalog is normative and prose is
  now aligned to it. `Stop-sign` handles to `Stop_sign` (previously
  `Stopsign`); `high-quality item` → `high_quality_item` (previously
  `highquality_item`); `Jean-Paul's notes` → `Jean_Pauls_notes`
  (previously `JeanPauls_notes`). All other rules are unchanged:
  spaces → `_`, apostrophes and other non-identifier punctuation
  dropped, leading digit → `_` prefix, display always wins on render,
  sibling handle collisions rejected.

  Corollary: handle collisions shift. Under the previous prose,
  `Stop-sign` and `Stopsign` collided; they no longer do. Under the
  new rule, `Stop sign` and `Stop-sign` collide (both →
  `Stop_sign`).

## 0.2.8

Initial public spec version.
