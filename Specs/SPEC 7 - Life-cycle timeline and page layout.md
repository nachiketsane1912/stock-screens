# Spec 7 of 7: Life-cycle timeline and Industries page layout

Status: agreed with Nachiket on 23 Nov 2026. Not yet built.
Audience: Claude Code, working in this repo. Read `CLAUDE.md` first; this spec follows its conventions.
Order: last. Needs Specs 2 (Show controls), 3 (heatmap), 4 (spread), 5 (life-cycle method) and 6 (industry map).

## 1. Purpose

Nachiket uses the Industries page for two things:
1. At a glance, how do industries (at any level) differ on key measures?
2. Where is each industry in its life cycle, and which way is it heading?

Today the page is one long scroll of about a dozen sections, each a separate lens, and the life cycle is only visible one industry at a time. This spec adds a **life-cycle timeline for all groups** and reorganises the page around the two questions.

## 2. Life-cycle timeline

A grid: one row per group at the chosen level, one column per fiscal year for which Spec 5 gives a phase (about 7 years with a 3-year window).

- **Cell colour**: phase, from `LIFECYCLE_PHASE_COLORS`. Blank (light grey) where there's no phase.
- **Cyclical groups**: row label ends with " · cyclical", and their cells show a small "c" in the corner (text layer), so cyclicality doesn't rely on colour.
- **COVID windows**: cells whose window includes FY21 get a small dot marker; the legend explains it.
- **Latest column**: shows the qualifier as an arrow: ↗ speeding up, ↘ slowing.
- **Tooltip**: group, year, phase, window growth (e.g. "FY22–FY25: 12.4% per year"), qualifier, and the dominance warning if flagged.
- **Sort**: current phase in the order Emergent, Growth, Mature, Decline (cyclical groups sorted within their phase), then by how many consecutive years the group has been in its current phase, longest first. That puts "long-time Mature" at the top of the Mature block and "just entered Decline" visible in the Decline block. Alternative sort options in a selectbox: Name, Market cap.
- Uses Spec 2's Sector filter, Minimum companies and Rows limit (first N/2 and last N/2 in the chosen sort, with the "··· more ···" row), and Spec 2's row height and label rules.
- Built in `charts.py` as `render_phase_timeline(...)` (Altair `mark_rect` + text layers). Data from Spec 5's `lifecycle_panel`; no new calculations.

Caption: "Each row is a {level}; each column is a fiscal year, classified from like-for-like revenue growth over the {w}-year window ending that year (5 years for cyclical industries). Green = Growth, blue = Mature, red = Decline, amber = Emergent. A dot means the window includes FY21 (COVID)." Adjust the colour words to whatever `LIFECYCLE_PHASE_COLORS` actually holds.

Below the grid, the existing **Life-cycle summary** (counts per phase at all four levels, recomputed in Spec 5) stays, with its Cyclical column.

## 3. Page layout

Shared controls stay **above** the views and apply to all of them: Classification level, Spec 2's Show controls (Sector, Minimum companies, Rows), and Spec 5's Life-cycle settings expander.

Below them, a view switcher. Use `st.segmented_control` (or `st.radio(horizontal=True)` if the installed Streamlit lacks it) rather than `st.tabs`: tabs compute every view on every rerun, while a switcher only builds the chosen one, which keeps the page fast at Basic Industry. Key `industries_view`, default "Compare".

| View | Contents, top to bottom |
|---|---|
| **Compare** | Industry map (Spec 6) with its "Map data" expander · Industry heatmap (Spec 3) · Scorecard table in an expander "All figures" (today's scorecard, plus Phase, Qualifier, Cyclical and Window Growth columns from Spec 5) |
| **Life cycle** | Life-cycle timeline (section 2) · Life-cycle summary |
| **Deep dive** | Today's deep dive for one group, with Spec 5's changes (current phase line, LFL revenue index, evidence table, phase row, transition points, concentration trend, margin trend, growth trend) |
| **Companies** | Industry spread (Spec 4) · Market share movements · Market share leaderboard |

## 4. Sections removed

These each show one or two numbers that the map, heatmap and scorecard now cover:

| Removed section | Where its content goes now |
|---|---|
| Relative size (market cap share bar chart) | Map bubble size; "Market Cap Share (%)" in the scorecard |
| Growth trajectory (Growth Δ bar chart) | Map x-axis and trails; "Growth Δ (pp)" in the scorecard |
| Competitive intensity (HHI vs median OPM scatter) | HHI in the scorecard; concentration trend in the deep dive |

Delete their code and any data functions that nothing else uses (grep first). List what you removed in your summary. If any removed function is used by another page, keep it.

## 5. Deep dive selection

- The deep-dive group is one session key, shared by: the Deep dive selectbox, a map bubble click (Spec 6), and a click on a timeline row label or cell (if supported, same `on_select` approach as Spec 6; skip if not).
- A click elsewhere **sets** the selection but doesn't switch views. Show a small note at the top of the Compare and Life cycle views: "Deep dive: {group} (open the Deep dive view to see it)". Don't jump views automatically.
- When the level changes and the selected group doesn't exist at the new level, fall back to the largest group by market cap (as today).

## 6. Companies view: market share defaults

Market share movements currently has its own Basic Industry selectbox. Keep it, but default it to:
- the deep-dive group, if the level is Basic Industry
- otherwise, the largest Basic Industry (by market cap) inside the deep-dive group.

## 7. Performance

At Basic Industry, the life-cycle panel covers about 125 groups × 10 years. Confirm it's computed once per (level, settings, minimum companies) combination via `st.cache_data`, shared by the map, timeline, scorecard and summary. Time the page at Basic Industry before and after and report both. Target: switching views under 2 seconds after the first load.

## 8. Tests

- Timeline sort: current phase order, then consecutive years in the current phase (a group in Mature for 5 years sorts above one in Mature for 2); ties by name.
- Consecutive-years count resets when the phase changes and skips blank years correctly (decide and document: a blank year ends the run).
- Scorecard gains the Spec 5 columns, with values matching `lifecycle_group_facts`.
- Deep-dive fallback when the level changes.

Then check all four views by hand at Sector, Industry and Basic Industry, with and without a sector filter, and confirm nothing from the removed sections is lost (it's in the scorecard or deep dive).

## 9. Docs

- `CLAUDE.md`: rewrite the Industries page section for the new layout (views, shared controls, what moved where).
- `README.md`: update the Industries bullet in Features to describe the four views.
