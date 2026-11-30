# OCME-015-hack: Curator filing needs the judge; folders re-file on material change only

Repo `iamvolshi/bots`, branch `feat/curator-real-subjects`, cut from main d2583ac. Merged into main (HEAD `848e1d4` is the OCME-015 work itself).

## Filing rule
- A named subject ("about X", "I like X") files EXPLICIT. It never waits on the judge.
- An inferred word (4+ letters, 2+ distinct turns) files only when the judge says it is a subject. It then files GREY, "judged by <model>".
- No judge, judge says no, or judge failed: the word waits. It is counted. It has no folder and no GREY standing.
- Counting stays: opening 1, +1 per independent support, fact at 8-9. A count is not a folder: a word reaching fact by counting alone still needs the judge.

## Re-file rule (`curator.is_material`)
A folder re-files only on one of: a new question instance, a shade-band change (bands 1-3, 4-7, 8-9), a status change. A mention or an opinion inside its band does not. A re-file still appends a new entry that supersedes the old one.

## Judge fallback change
Before: a failed judge (or no judge) kept every inferred word as a GREY folder, "not judged". Now: it files nothing. The reason ("not judged (no judge configured)", "not judged (<model> failed: TierFailed: tier N: cause)", or "judged by <model>: not a subject") is returned by `weigh()` and held in `CuratorWorker.waiting` (word -> reason). There is no case file for a waiting word, so that is where the reason lives.

## Tests
- `tests/test_curator.py`: 41 passed. The six named tests were rewritten, not deleted. Four related tests had to follow (failed-tier tests, long cause, connector broken-judge).
- 9 new tests: no judge, judge no, judge yes, named without judge, failed judge records reason, mention-only no re-file, question re-files, band change re-files, status change re-files.
- Without the fix (old source, shims for the new names): 19 of 41 fail.
- Full suite: 415 passed, 2 skipped (was 406 + 2). Dog test and ELLE tests pass.

## Local before / after
11 chat turns, repeated creature, fire, Victor, plus a dog thread, through `boot_connector` with no judge:

| | Main d2583ac | This branch |
|---|---|---|
| Folder entries | 14 | 3 |
| Word folders (creature, fire, victor) | 10 | 0 |
| dog entries | 3 | 2 (two questions) |
| waiting | n/a | creature, fire, victor: "not judged (no judge configured)" |

## Unproven
- Live Render behaviour. It waits for Darren's deploy.
- A real NIM judge yes/no run. Tests use doubles.
- `waiting` is in memory only. It is not shown in /entries or any endpoint.

## Follow-up
The case-crawler skill's inferred-word rule still says counting makes a GREY case. Not edited here. Its rule should match this change.
