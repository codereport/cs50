# CityStrides street loss investigated on December 15, 2026

The main loss is associated with the Melbourne runs of November 30–December 5,
2025: **673 street credits in the saved chart versus 436 on the current activity
pages, a reduction of 237**.

The leaderboard itself is correct: the saved November 28, 2026 total is 25,190,
and the December 15 total is 24,949, a net change of −241. Today's activity added
8 streets in Markham.

## Melbourne activity comparison

The earlier daily counts come from a CityStrides calendar-chart response saved
in Firefox's HTTP cache on **November 17, 2026**. The current counts sum the
Completed values of every activity on each corresponding local activity date,
including both trackers and the shorter walks. Activity IDs were deduplicated
across list pages before summing.

| Activity date in 2025 | Earlier credits | Current credits | Change |
| --- | ---: | ---: | ---: |
| November 30 | 91 | 46 | −45 |
| December 1 | 228 | 113 | −115 |
| December 2 | 152 | 92 | −60 |
| December 3 | 69 | 66 | −3 |
| December 4 | 82 | 76 | −6 |
| December 5 | 51 | 43 | −8 |
| **Total** | **673** | **436** | **−237** |

The recorded routes and their street lists place these activities in Melbourne
and the neighboring municipalities of Stonnington and Port Phillip. Examples:

- [November 30 run](https://citystrides.com/activities/86279458)
- [December 1 run](https://citystrides.com/activities/86323806)
- [December 2 run](https://citystrides.com/activities/86388082)
- [December 4 run](https://citystrides.com/activities/86461742)

These authenticated activity pages may require the account owner's login.

The comparison's earlier capture is November 17, rather than the leaderboard's
November 28 baseline. The municipal sync histories have no sync between those
two dates: their next syncs were December 14–15. This strongly connects the
Melbourne reduction to the period in question, but the available records do not
provide a daily account-wide change log.

## Follow-up: nesting or duplicate-count correction

The user's suggestion that previously double-counted cities were marked nested
is a plausible explanation. The activity-count comparison above establishes
where counts fell; it does **not** establish that 237 physical streets became
incomplete.

CityStrides' creator explicitly confirms that
[changing a city to nested or non-nested affects global statistics](https://community.citystrides.com/t/rocketship/30282).
He also documented
[correcting double counting by fixing nesting in Victoria in April 2024](https://community.citystrides.com/t/sydney-city-suburbs/23607/24).
That is a historical precedent, not evidence of the date of this account's change.

Several observations fit a correction of duplicate credit:

- The November 30 and December 1 counts roughly halved: 91 → 46 and 228 → 113.
- The Australian municipal syncs report no deleted streets.
- The cached November 17 profile shows 246 cities in its global statistic;
  the current profile shows 245. A nesting change or city removal could explain
  that reduction, although other city-record changes could also affect it.
- Current city search returns City of Melbourne (the municipality), but no
  separate Melbourne CBD city. Older forum documentation describes both
  geographic entities. Search results alone cannot establish whether or when a
  CityStrides entry was removed.

Current Melbourne-area nested suburb credits total 228: Windsor 81, South Yarra
48, Prahran 53, St Kilda 34, Balaclava 3, Albert Park 3 and St Kilda West 6.
This is not an exact match for 237, and the saved November profile does not
include historical nesting flags for those suburbs. These current counts
therefore do not prove that those particular suburbs were newly marked nested.

**Conclusion:** removal of duplicate credit through nesting or another city
cleanup fits the observations. The available historical data cannot distinguish
that explanation from other changes to completion-count processing. A nesting
history or confirmation from CityStrides would settle the cause.

## Recent Australian syncs

| Municipality | Sync date in 2026 | Created | Updated | Deleted |
| --- | --- | ---: | ---: | ---: |
| [City of Melbourne](https://citystrides.com/cities/25801/sync_reports/321192) | December 15 | 0 | 40 | 0 |
| [City of Port Phillip](https://citystrides.com/cities/25802/sync_reports/313623) | December 14 | 0 | 36 | 0 |
| [City of Stonnington](https://citystrides.com/cities/25803/sync_reports/313515) | December 14 | 0 | 13 | 0 |

All three report zero street deletions. The timing points to completion credit
being recalculated during city syncing. The exact reason for the reduction is
not exposed in the available account data.

The [December 11 release announcement](https://community.citystrides.com/t/updates-on-december-11-2026-release-1582/30321)
describes substantial changes to processing after city syncs and further work
on activities with GPS gaps. This is relevant context, not proof that either
change caused this account's loss.

The Sydney activities of December 10–15, 2025 also have 2 fewer credits than
the November 17 cache. Sydney synced on November 25, so those 2 cannot confidently
be assigned to the November 28–December 15 leaderboard interval.

## Ontario counts with an exact November 28 baseline

These are directly comparable saved city counts from this repository.

| City | November 28 | December 15 | Change |
| --- | ---: | ---: | ---: |
| Toronto, parent city | 10,224 | 10,214 | −10 |
| Richmond Hill | 439 | 437 | −2 |
| Vaughan | 556 | 555 | −1 |
| Penetanguishene | 113 | 111 | −2 |
| Barrie | 53 | 52 | −1 |
| Markham | 434 | 442 | +8 |
| **Net change** | | | **−8** |

Hamilton, Midland, Tiny, Newmarket, Aurora and Whitchurch-Stouffville have
unchanged completed counts. Toronto's component cities are nested and must not
be added again when reconciling the global total.

Melbourne's −237 and the tracked Ontario cities' −8 together are −245.
Gains elsewhere offset some losses; the total leaderboard change is −241.
Because the Australian baseline is older, this is an attribution of the main
loss, rather than a fully independent city-by-city reconciliation of −241.

## Ten Toronto streets that became incomplete

The route-planning repository's November 24 snapshot contains 102 incomplete
Toronto street IDs. The current list contains 117. Of the 16 IDs newly present,
6 were created by the latest sync; the following 10 are existing streets that
had previously been complete:

- [Albert Avenue](https://citystrides.com/streets/11284313): 78.26%
- [Edithvale Drive](https://citystrides.com/streets/11282119): 85.71%
- [Elmview Avenue](https://citystrides.com/streets/11282366): 60%
- [Island Park Trail](https://citystrides.com/streets/23812474): 83.33%
- [Lippincott Street West](https://citystrides.com/streets/11288440): 80%
- [Martin Grove Road](https://citystrides.com/streets/11281251): 89.84%
- [McNairn Avenue](https://citystrides.com/streets/11282935): 85.71%
- [Rosethorn Avenue](https://citystrides.com/streets/11286160): 87.88%
- [Steeles Avenue East](https://citystrides.com/streets/11281496): 88.15%
- [Wilgar Road](https://citystrides.com/streets/11284765): 83.33%

[Toronto's November 30 sync](https://citystrides.com/cities/131268/sync_reports/259313)
also deleted Commerce Boulevard, David C. Onley Trail, Tapestry Lane, Thurman
Road, Waggoners Wells Lane and Zachary Crescent. None was in the saved incomplete
list. Five newly created streets are currently complete, and Town Centre Court
became complete, giving −10 −6 +5 +1 = **−10 net**.

## Saved evidence and limits

- `street_loss_evidence_20261215.json` records the Melbourne daily comparison,
  supporting activity links, GTA deltas and Toronto street-ID changes.
- `city_counts_20261215.json` saves all 371 current city records, including nesting
  flags. The completed counts of non-nested cities sum to **24,949**, matching the
  live profile and leaderboard. This provides a complete city baseline for a
  future comparison.
- Raw authenticated HTML, session cookies and route coordinates were not copied
  into the repository.
- The old Australian record contains daily totals, not old completed street IDs.
  It cannot name every lost Australian street or establish the precise internal
  reason CityStrides changed its credit.

No activities were edited, deleted, manually completed or resynced during this
investigation.
