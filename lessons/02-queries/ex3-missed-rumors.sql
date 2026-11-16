-- Exercise 3: the rumor we missed, 2025 offseason (as of 2025-11-10)
-- Players who LEFT (moved or no team), whose move wasn't already recorded by
-- Nov 10, and who had NO clean rumor naming them (player / player_ko / structured)
-- published on or before Nov 10. These are coverage's misses.
--
-- What we DID have, before Nov 10:
--   weak     common-word matches naming the player (too noisy to count as coverage)
--   team_hl  headlines about their team_before (team-only mentions, any source).
--            A whole-team event (a team leaving the league, a sold spot) shows up
--            here, not as a player mention.
--
-- Handles only (page names can contain legal names; the repo is public).
--
-- Run: sqlite3 data/ground_truth.db < lessons/02-queries/ex3-missed-rumors.sql
ATTACH 'data/rumors.db' AS r;

WITH clean AS (
    SELECT DISTINCT m.player
    FROM r.rumor_mentions m JOIN r.rumor_items i ON i.id = m.item_id
    WHERE m.year = 2025 AND m.match_kind IN ('player', 'player_ko', 'structured')
      AND substr(i.published_at, 1, 10) <= '2025-11-10'
),
weak AS (
    SELECT m.player, COUNT(*) AS n
    FROM r.rumor_mentions m JOIN r.rumor_items i ON i.id = m.item_id
    WHERE m.year = 2025 AND m.match_kind = 'player_common_word'
      AND substr(i.published_at, 1, 10) <= '2025-11-10'
    GROUP BY 1
),
team_hl AS (
    SELECT m.team, COUNT(DISTINCT m.item_id) AS n
    FROM r.rumor_mentions m JOIN r.rumor_items i ON i.id = m.item_id
    WHERE m.year = 2025 AND m.match_kind = 'team'
      AND substr(i.published_at, 1, 10) <= '2025-11-10'
    GROUP BY 1
)
SELECT o.league,
       COALESCE(p.handle, o.player) AS handle,
       o.role,
       o.team_before,
       o.outcome,
       COALESCE(o.team_after, '-') AS team_after,
       COALESCE(o.first_move_date, '-') AS first_move,
       COALESCE(w.n, 0) AS weak,
       COALESCE(t.n, 0) AS team_hl
FROM offseason_outcomes o
LEFT JOIN players p ON p.player = o.player
LEFT JOIN weak w ON w.player = o.player
LEFT JOIN team_hl t ON t.team = o.team_before
WHERE o.year = 2025
  AND o.outcome IN ('moved', 'no_team')
  AND (o.first_move_date IS NULL OR o.first_move_date > '2025-11-10')
  AND o.player NOT IN (SELECT player FROM clean)
ORDER BY o.league, o.team_before, handle;
