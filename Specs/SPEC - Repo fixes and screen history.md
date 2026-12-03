# Spec: Repo fixes and screen history (track record of every screen)

Status: agreed with Nachiket on 20 Nov 2026; one-snapshot-per-month rule added 22 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.

Three pieces of work, in this order. Parts 1 and 2 are small and should each be their own commit before Part 3 starts.

---

## Part 1. Commit `layout.py`

### Problem
Every page imports `from layout import section`, but `layout.py` has never been committed. A fresh clone of `github.com/nachiketsane1912/stock-screens` fails on the first page with `ModuleNotFoundError: No module named 'layout'`.

### Do
1. `git status --porcelain` and list every untracked `.py` file. Expected: only `layout.py`. If there are others that any tracked file imports, add them too and say which in the commit message.
2. `git add layout.py`, commit: "Track layout.py (imported by every page but never committed)".
3. Verify: clone the repo into a temporary folder outside OneDrive, `pip install -r requirements.txt`, then run `python -c "import app"`-style import checks for every page module (`pages/*.py`, `charts`, `tables`, `reports`, `layout`, `data_loader`) and `pytest tests/ -q`. Tests use synthetic sheets, so they must pass without `Raw data.xlsx`. Delete the temporary clone afterwards.
4. Push only after Nachiket confirms.

---

## Part 2. Keep every workbook out of git

### Problem
`.gitignore` names `Raw data.xlsx` only. The folder also holds `Portfolios raw data.xlsx` (personal transactions), `Industry classification (NSE 4-level).xlsx` and `Duplicates review.xlsx`. None are tracked today, but a single `git add .` would push them.

### Do
1. Replace the `Raw data.xlsx` line with a broader block:
   ```
   # Personal financial data and working files — never for the repo
   *.xlsx
   *.xlsm
   *.xls
   ~$*
   screen_history/
   ```
   (`~$*` covers Excel's lock files; `screen_history/` is the folder Part 3 creates.)
2. Check nothing is already tracked: `git ls-files "*.xls*"` must print nothing. Then check history: `git log --all --oneline -- "*.xls*"` must print nothing. **If either prints anything, stop and tell Nachiket.** Do not rewrite history on your own.
3. `SPEC - *.md` files: leave them untracked and unignored, as now. Ask Nachiket whether he wants them in the repo; don't decide.
4. Update the README's Notes section: all Excel files and `screen_history/` are gitignored.
5. Commit: "Ignore every Excel workbook and the screen history folder".

---

## Part 3. Screen history: save each screen's results monthly, then measure how they did

### 3.1 Purpose
Every screen today answers "what passes now?" None can answer "did the companies that passed six months ago actually do well?" This part saves a dated snapshot of every screen's verdicts, then adds a page that measures how each screen's picks performed afterwards, against the rest of the universe.

This is a record-keeping feature. It does not change any screen's logic or thresholds.

### 3.2 Why market cap, not price
Returns are measured as **change in market cap**, not change in CMP. The workbook has no split or bonus adjustment (see the Underestimated spec: about 650 companies' share counts more than doubled in 7 years). A 1:10 split makes CMP fall 90% overnight, but market cap doesn't change. Market cap return ≈ price return, apart from fresh issues and buybacks, which are small for most companies over a year.

Known gaps, to show as a caption on the page: dividends are excluded (understates high-payout picks); fresh equity issues overstate return slightly; buybacks understate it.

### 3.3 Snapshot contents
One CSV per snapshot: `screen_history/snapshot_YYYY-MM-DD.csv`, **one row per company in the universe** (all ~2,829, not just passers, so the file also serves as the benchmark and later snapshots can price earlier picks).

Columns:
- `Snapshot Date`, `Symbol`, `Sector`, `Industry`, `Basic Industry`
- `Market Cap (Cr)`, `CMP`, `PE` (as `merge_market_data()` gives them)
- One column per label in `SCREEN_LABELS`, values `True` / `False` / empty (for `pd.NA`). Reuse `portfolio_screen_overlay(universe, universe[["Symbol"]], overrides)`; it already produces exactly this matrix with one `compute_universe_screens()` call.
- Composite and rank columns, because several screens are used as rankings rather than pass/fail:
  - `Moats Score` (0–7), `Vijay Malik Pro Score` (0–9), via `moat_score()` as the Screens page does
  - `Magic Rank – Plain WC`, `Magic Rank – Ex Cash` (full rank, not only top 10, so "top 3" or "top 10" can be chosen later)
  - `Underestimated Track` (`Non-financial` / `Financial`) and `Underestimated Rank` (the `Cheapness` rank, survivors only)

Alongside it, `screen_history/snapshot_YYYY-MM-DD.json` holds:
- the full `overrides` dict used (every threshold), so a later reader knows which rules produced the list
- `Raw data.xlsx` modified time, the app's git commit hash (`git rev-parse --short HEAD`, or `"unknown"`), and the universe size

Size check: about 300–400 KB per CSV, so roughly 5 MB a year. Fine as CSV; no database.

### 3.4 Thresholds come from the user's current settings
The snapshot must use the same thresholds the Screens page is showing, read from the `_saved` session keys (cross-page sync pattern in `CLAUDE.md`).

`pages/portfolio.py` and `pages/data_explorer.py` each build this `overrides` dict inline today. Before adding a third copy, **extract one shared helper**, e.g. `resolve_overrides(session_state) -> dict` in a new small module (`overrides.py`, Streamlit-aware but with no widgets), and switch both pages to it. Behaviour of both pages must be unchanged; their existing tests must still pass.

### 3.5 Saving a snapshot (UI)
On the Screens page, above the tabs:
- A **"Save monthly snapshot"** button. On click: compute, write both files, show a success message with the file name and how many companies passed each screen.
- If a snapshot for today already exists, ask for confirmation before overwriting.
- If a snapshot already exists for an earlier day in the **same calendar month**, ask before saving: "You already saved a snapshot on {date}. The latest one in a month is the one the Track Record uses. Save anyway?" On yes, save a new file; never delete or overwrite the earlier one. (See 3.6, "One snapshot per month".)
- A caption showing the date of the latest snapshot. If it is more than 30 days old (or none exists), show an `st.info` nudge: "No screen snapshot this month. Save one so the Track Record page has data."
- Refuse to save (with a clear message) if the universe cache is missing or more than 30% of companies have no Market Cap. A snapshot with bad prices poisons every later comparison.

No automatic or scheduled saving. Nachiket clicks the button, ideally once a month after refreshing the Market sheet.

Data functions go in `data_loader.py` (or a new `history.py` if `data_loader.py` is being split by then): `build_screen_snapshot(universe, overrides) -> (DataFrame, dict)`, `save_screen_snapshot(df, meta, folder)`, `list_snapshots(folder) -> list[date]`, `load_snapshot(date, folder)`. No Streamlit calls inside them.

### 3.6 Track Record page
New sidebar page `pages/track_record.py`, titled "Track Record", placed after Screens.

**Lists to measure.** A "list" is a set of symbols from one snapshot. Offer:
- every `SCREEN_LABELS` entry, as "passes = True"
- Moats Score ≥ N, Vijay Malik Pro Score ≥ N (N chosen by a control; defaults 6 and 8)
- Magic Formula Plain WC / Ex Cash, top N by rank (default 10; Nachiket buys the top 3, so 3 must be selectable)
- Underestimated, both tracks, all survivors and top N by rank

**Returns.** For a list from snapshot A, measured to a later point B:
`return = Market Cap at B / Market Cap at A − 1`, per company. B is either:
- a **later snapshot** (preferred: both values come from saved files, so results never change), or
- **today**, using the current Market sheet via `merge_market_data()` (labelled "to today, live").

**One snapshot per month.** Every saved file is kept, but by default only the **latest snapshot in each calendar month** counts as a starting point (snapshot A) in the summary table, chart and "snapshots measured" count. Otherwise a month with three snapshots would count three times as much as a month with one, mostly repeating the same picks. The latest is used because it's the one saved after any data fix or price refresh. A toggle, "Include every snapshot (not just one per month)", off by default, switches to using all of them.

Snapshots that aren't counted as a start are still used as **end points** (snapshot B). A mid-month snapshot is a perfectly good later price for an earlier snapshot. The horizon matching below searches all files, not only the monthly ones.

The picks table (section 4 of the layout) lets you choose any saved snapshot, monthly or not.

**Fixed horizons.** For each snapshot, 1, 3, 6 and 12-month forward returns use the first later snapshot whose date falls within ±10 days of A + horizon. If none exists, that cell is blank, not estimated.

**Benchmark.** For each list, compare with the equal-weighted return of every company in snapshot A that also meets that list's market cap floor, if it has one (Magic Formula 5,000 Cr, Underestimated 500 Cr, etc.; read the floor from the snapshot's JSON). Otherwise use all companies with Market Cap ≥ 500 Cr. This stops a large-cap screen from being compared with small caps.

**Missing companies.** A pick with no market cap at B (delisted, merged, renamed, or dropped from the workbook) must not silently disappear; that would make every screen look better than it was. Count these and show them as "Missing at end" next to each result. Compute returns without them, and say so in a caption.

**Layout:**
1. Controls: snapshot range, horizon (1/3/6/12 months, or "to today, live"), the N inputs above.
2. **Summary table**, one row per list: number of snapshots measured, average picks per snapshot, average return, median return, hit rate (% of picks with positive return), benchmark average return, **excess return** (list minus benchmark), % missing at end. Sorted by excess return. Status-colour excess return using the existing `tables.py` helpers.
3. **Chart**: excess return per snapshot for one selected list, so a single lucky month is visible as such. Use the shared Altair helpers in `charts.py`.
4. **Picks table** for one selected list and snapshot: Symbol, Basic Industry, Market Cap at A, at B, return, and whether still passing the same screen today. Row click drills through to Data Explorer, as elsewhere.

**Caption at the top of the page**, always shown: "Fewer than 12 monthly snapshots is too little data to judge a screen. Don't change thresholds based on a few months of results." Show the actual snapshot count next to it.

### 3.7 Seeding the first snapshot
After building, save one snapshot from the current data so the page isn't empty. Tell Nachiket that it will show nothing useful until at least the next month's snapshot exists.

No back-filled history: the workbook has no past market caps, so past snapshots can't be recreated honestly.

### 3.8 Tests (`tests/test_data_loader.py`, or `tests/test_history.py`)
Synthetic universes with hand-computable values, as elsewhere. Cover at least:
- the snapshot has one row per universe company and one column per `SCREEN_LABELS` entry; `pd.NA` round-trips through CSV as empty and loads back as `pd.NA`
- the JSON round-trips the `overrides` dict unchanged
- `resolve_overrides` gives the same dict the two pages built inline before (one test per page's old defaults)
- market-cap return: a company whose CMP falls 90% (split) with unchanged market cap shows 0% return
- horizon matching: picks the snapshot within ±10 days; leaves the cell blank when none exists
- a pick missing at B is counted in "missing" and excluded from the average, not treated as −100% or 0%
- benchmark respects the list's market cap floor
- top-N for Magic Formula uses the stored rank, including N = 3
- one-per-month: with snapshots on 3 Nov, 18 Nov and 2 Dec, the summary uses 18 Nov and 2 Dec as starts by default and all three with the toggle on; 3 Nov's 1-month horizon can still end at 2 Dec, and 18 Nov can still be an end point for an October snapshot
- saving a second snapshot in the same month keeps the first file untouched

### 3.9 Docs
- `CLAUDE.md`: a short "Screen history" section covering the files, the market-cap return choice and why, and the missing-companies rule.
- `README.md`: add the Track Record page to Features and explain the monthly button in Getting started.

### 3.10 Out of scope (later)
- Dividends (total return). Would need a dividend-per-share history.
- Comparison with Nifty or other indices. The universe benchmark is enough for now; an index series could be added to the Macro sheet later.
- Measuring Nachiket's actual portfolio sleeves (MW4M, PPFAS, Magic Formula buys). That is the Sharpe app's job, not this one.
