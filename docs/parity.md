# Port gaps: `cg parity`

`cg parity` compares two graphs of the same app on two platforms (an iOS app in Swift / SwiftUI
and its Android port in Kotlin / Compose). It lists types, functions, enum cases and constants
of the source graph that have no counterpart in the target.

```text
$ cg index immuni-app-ios --db out/ios.db && cg index immuni-app-android --db out/android.db
$ cg parity --db out/ios.db --against out/android.db
parity: out/ios.db -> out/android.db
1378 source symbols: 193 matched (exact 157, normalized 36), 1180 missing, 5 unknown
```

Run both directions. `--db A --against B` lists what B lacks.

## What is compared

- Types: class, struct, enum, protocol, interface, object, actor.
- Members of matched types: methods, properties, enum cases, constants, Kotlin nested sealed
  objects (`data object DeleteClick`).
- Top-level functions and constants.

Left out, and counted in `--json` `summary`: test and mock folders (`TestHelpers/`, `Mock*` /
`Fake*` / `Stub*`); Swift `Has*` service-locator protocols; extension and companion-object
nodes (members stay on the type); overrides (`viewDidLoad`, `onCreate`); boilerplate (`body`, `init`, `hash`, `description`).

## How a counterpart is found

First match wins. `--json` records `confidence`.

| confidence | rule |
|---|---|
| `explicit` | a comment above either declaration (`/// Port of: FooView`, `// Android: FooScreen`), or `--map renames.json` (`{"source": "target"}`) |
| `exact` | same name, same category. Members need the same name inside the matched type |
| `normalized` | case and `_` folded; `Default` / `Impl` / `Json` / `RequestModel` and `--strip-prefix` words dropped; `VM` and `Processor` read as ViewModel; UI suffixes stripped only when both names have one; word order may differ; a SwiftUI type with `body` matches a `@Composable` of the same stem; member `get` prefixes and event verbs (`deletePressed`, `DeleteClick`) dropped |
| `fuzzy` | one word shortened or pluralised (`ItemList` / `ItemListing`). One extra word is not a match. `--no-fuzzy` turns this off |
| `moved` | a member of three or more words, missing on the counterpart type, present on exactly one other target type |

A nested type is looked for inside its owner's counterpart. Anywhere else it matches by exact
name only, so a generic `Keys` does not meet an unrelated type.

## Structure (`--structure`)

Off by default. `--name-only` forces the same name-based report even if `--structure` is also
passed. With `--structure`, symbols still missing after the name rules are paired by what they
use (`cg_code_graph/parity_structure.py`). Name matches stay in `matched` with their original
confidence; inferred rows are listed separately (`== INFERRED`, JSON `inferred`) and never
overwrite a name match.

| feature | from |
|---|---|
| `l10n:<key>` | `USES_I18N` / `i18n:<key>` nodes, plus `Localizations`, `L10n`, `R.string`, `CommonStrings` (case and `_` / `.` folded) |
| `str:<text>` | string literals of 5–80 characters |
| `scheme:<s>` | deep-link URL schemes other than `http` / `https` |
| `event:<name>` | analytics calls (`track`, `logEvent`, `capture`) |
| `chan:<name>` | notification / channel name literals |
| `res:<name>` | image and raw resources: `Image("ic_lock")`, `UIImage(named:)`, `Asset.Images.x`, `Image(.x)`, `R.drawable.x`, `Res.drawable.x` (case and `_` folded) |
| `http:<method> <path>` | `HTTP_CALLS` / `http:` nodes, origin stripped, parameters folded |
| `route:<method> <path>` | `route:` nodes and `MATCHES_ROUTE` |
| `endpoint:<id>` | other `endpoint:` protocol nodes |
| `table:<name>` | `READS_TABLE` / `WRITES_TABLE` |
| `config:<key>` | `READS_CONFIG` / `WRITES_CONFIG` / `READS_SETTING` |
| `nav:<screen>` / `render:<ui>` | `NAVIGATES_TO` / `RENDERS`, UI suffixes folded |
| `sym:<target>` | calls already paired, renamed to the target's name |
| `call:<name>` | member names it calls (two words or more) |
| `w:<stem>` | stemmed words of its own name |

Two symbols pair when they share a use and either two uses, two name words, or one specific
high-signal use (a unique HTTP / route / table / config target, or a localization / resource
key unique to that pair). The cosine of their features is at least 0.3, each is the other's
best candidate, and the runner-up is below 0.8 of the best. Category and UI-ness must agree.
A `Coordinator` does not meet a `State`; `Processor` meets `ViewModel`. Compose previews are
left out. A symbol with no such overlap stays missing.

A use found in more than three files on either side is generic (`l10n:cancel`, `l10n:yes`). A
pair whose shared uses are all generic needs two shared name words as well.

Members of a matched type that are still missing are then paired inside the counterpart type
(confidence `structure`). The candidates are the counterpart's unmatched members, top-level
functions that make two of the same paired calls, and the `case .x:` arms of a Swift
`receive(_:)` / `perform(_:)` switch (a dispatching method stands for its arms). Uses are weighed
within the two types, so a call common across the project still tells two members apart. A pair
needs two shared uses, a use and a name word, or two name words, with an overlap of at least 0.35
(0.25 with a use and a name word, 0.45 with names only) and the same margin over the runner-up.
An arm match is shown as `-> SettingsProcessor.receive  [structure 0.55] case .helpCenterTapped, …`
and carries `case` in JSON. On Bitwarden this adds 19 iOS → Android and 62 Android → iOS pairs,
35 of them view-model handlers with processor arms (`handleHelpCenterClick` ↔
`case .helpCenterTapped`).

Types still missing after that are paired by the fields they declare (confidence `fields`).
Stored properties count under their wire name when one is declared: Swift `CodingKeys` raw
values, or Kotlin `@SerialName` / `@SerializedName` / `@Json(name =)`. So a Swift model with
`case trailId = "trail_id"` meets a Kotlin `@SerialName("trail_id") val id`. Enum cases are
compared with enum cases only. A pair needs:

- three shared fields;
- an IDF-weighted overlap of at least 0.5, plus a shared name word, or an overlap of 0.75 without one;
- each to be the other's best candidate, with the same margin over the runner-up.

UI state types (`CampFormState`, nested `State`, `CampScreenViewStateBindings`) compare a wider
shape. Computed properties count at half the weight of stored ones. Boolean prefixes `is` /
`show` / `should` / `has` / `can` fold, and a trailing `Visible` drops after that fold, so
`isLoading` meets `showLoading` and `isErrorVisible` meets `shouldShowError`. One level of nested
local sub-state is flattened: fields of `BadgeHeaderState` inside `TrailBadgeState` contribute to
the overlap. A UI-state pair also needs two shared fields that are not generic (`id`, `title`,
`name`, `type`, `value`, `key`, `index`).

Once one member of a screen's State / Action / Effect (or Event) trio is paired, the remaining
sibling roles in that family pair when each side has exactly one unmatched type of that role
(`RidgeProcessor.Effect` ↔ `RidgeViewModel.Event`). Nested members use the owner type as the
family; top-level members use the stem with the role suffix dropped. Evidence is `trio:state`,
`trio:action` or `trio:effect`.

On Bitwarden this pairs 52 iOS → Android types, mostly request and response models with their
`…Json` counterparts (`IdentityTokenResponseModel` ↔ `GetTokenResponseJson.Success`). On Element
X it pairs 13–14 types in each direction.

### Both sides (`--both-sides`)

`--both-sides` lists the matched pairs (`== MATCHED pairs`). It also lists what only the target
has (`== ONLY IN TARGET`, `--json` `target_only`): target types and top-level symbols that no
source symbol matched, plus the unmatched members of target types that were matched. Members of
an unmatched target type are counted under that type, not listed. Previews, boilerplate,
overrides and files with syntax errors are left out (`target_only_hidden`). It works with or
without `--structure`, and without the flag the output is unchanged.

A word rewrite seen at least twice, and in two thirds of the pairs with that tail (
`Coordinator` → `Navigation`), is learned from high-confidence name and inferred pairs and
applied to the rest (`learned`, with a score). `--no-learn` turns that off. Inferred matches
are an `== INFERRED` section (`summary.inferred`, JSON `inferred`), never name matches; each
row carries `evidence` and `score`. `--write-map FILE` (alias `--save-map`) writes a `--map`
to review; fed back, those rows become `explicit`.

The hermetic fixtures in `tests/test_parity_structure.py` and `tests/test_parity_graph.py`
cover a shared HTTP endpoint, a shared localization key, a learned rewrite, a truly missing
symbol, evidence in text and JSON, and name-only output. Bitwarden and Element X trees were
not re-indexed for this change, so the false-missing rates in the tables stay the earlier
hand-checked samples.

## Buckets

| bucket | meaning |
|---|---|
| missing | no counterpart. Grouped by folder (a Gradle `src/main/kotlin/` path by package) |
| unknown | the file parsed with syntax errors ([Completeness](completeness.md)), so it is not "missing" |
| platform_only | tagged only for platforms the target graph does not build ([Platforms](platforms.md)), other than the source app's own platform. A tag on at least half the source symbols is the app itself, so that tag is compared like untagged code. A `watchos`-only widget stays platform-only |

## How far to trust "missing"

A counterpart with a different name and a different shape is reported missing. Hand-checked
samples of 20 "missing" rows on Bitwarden (bitwarden/ios, bitwarden/android):

| direction | symbols | missing | false "missing" in the sample |
|---|---|---|---|
| iOS → Android | 3735 | 3048 | 6 / 20 |
| Android → iOS | 8177 | 7661 | 2 / 20 |

The false rows fall into three groups:

- Behaviour under another name:
  `CompleteRegistrationProcessor.checkPasswordAndCompleteRegistration` ↔
  `CompleteRegistrationViewModel.handleCallToAction`.
- Moved and renamed: `AuthService.getPendingLoginRequest` ↔
  `AuthRequestManager.getAuthRequestById`.
- A SwiftUI subview written as a Compose function: `GeneratorView.generatedValueView`.

The real gaps in those samples were platform-only code (watchOS, CryptoKit, Compose saved-state
keys) and shapes the other side models differently (a result type returned as `Bool`, a
per-screen dialog state). Read the list as "no counterpart with a related name". Use `--map` and
`--strip-prefix` for systematic renames.

With `--structure` (October 2026): Bitwarden inferred 101 and 124 matches; a sample of 20 was
mostly right where the apps share a localization key, and a separate sample of 20 still-missing
symbols had no match either way. Element X Android → iOS inferred 91 (about 16/20 right).
Element X iOS → Android inferred 83; before the platform-tag fix, 3,551 of 4,184 iOS symbols
were `platform_only` because they are tagged `ios`.

`--json` returns `matched`, `missing`, `unknown`, `platform_only`, `learned_rules` and
`summary`, plus `target_only` with `--both-sides`.
