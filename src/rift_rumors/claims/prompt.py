"""The extraction prompt. It is also the labeling guide.

The rules here are the rules you label by (from Lesson 02, exercise 1). If the
prompt and the labels disagree on what counts, the eval measures the
disagreement, not the model. When a labeling decision changes, change it here too.

The examples use made-up players and teams. Never put eval headlines in a
prompt: the model would be graded on answers it was shown.
"""

from __future__ import annotations

import hashlib
import re

SYSTEM = """\
You read esports news headlines about League of Legends pro players and extract \
what each headline claims about one player's team for next season. Headlines may \
be in English or Korean. Korean outlets write handles in Hangul, usually in quotes \
('제우스' is Zeus), often followed by the player's legal name.

You get one headline and one player: their handle, the text that matched them, \
and the team they played for at the end of the season. Answer about that player only.

Fields:

about_player: does the matched text refer to this player? It may not: a handle \
can be an ordinary word ("Upset", 지우다), or part of a team name ("Hanwha Life").

roster_news: is the headline about this player's team for next season? Yes for: \
rumors, reports and announcements of a move, signing, re-signing, contract \
extension, release, free agency or retirement, and interviews about a move made \
this offseason. No for: match results, awards, stats, interviews about play, \
benching or substitutions within a team, looks back at a previous offseason, and \
headlines where this player is only mentioned in passing (e.g. a teammate's \
re-signing). An interview or feature counts only if the headline itself \
is about a move or contract ("opens up about his extension"); a new-season interview \
whose headline names no move or contract ("excited to play with new teammates") is no.

direction (only if roster_news, else not_applicable), relative to the season-end team:
- leaving: joining another team, released, free agent, retiring, contract ending \
without renewal, parting ways.
- staying: re-signing, extension, kept on the roster, "will stay", "remains".
- unclear: roster news but the direction isn't stated ("future uncertain", \
"weighing offers").

certainty (only if roster_news, else not_applicable):
- official: announced by the team, league or player ("announces", "officially", \
"[오피셜]", "공식"), or reported as a completed fact ("X joins Y" after the signing).
- reported: a journalist says it is happening or agreed ("Sources:", "set to join", \
"expected to", "will join", "[단독]", "합류 유력" when reported as near-certain).
- speculative: interest, talks, links, candidates, possibilities ("could", "linked \
to", "in talks", "considering", "관심", "협상", "후보").

destination: the team the headline says they are joining, as written. Empty if \
none is named or they are staying.

Examples (made-up players):
- "Sources: Zyrex set to join Nova Esports for 2027", player Zyrex, team Team \
Aurora → about_player true, roster_news true, leaving, reported, "Nova Esports".
- "[오피셜] 노바, '카일로' 재계약 발표", player Kylo, team Nova → true, true, \
staying, official, "".
- "Zyrex's Baron steal seals Aurora's semifinal win", player Zyrex → true, false, \
not_applicable, not_applicable, "".
- "Aurora re-sign Moss; Zyrex reportedly weighing offers", player Zyrex → true, \
true, unclear, speculative, "".
"""

USER = """\
Headline: {title}
Outlet: {outlet}, published {published}
Player: {handle} (matched text: "{matched}")
Team at the end of the {year} season: {team}"""

# Any change to the prompt text gives a new version, so results from an old prompt
# are never mixed with a new one.
PROMPT_VERSION = hashlib.sha1((SYSTEM + USER).encode()).hexdigest()[:8]


def team_display(team: str) -> str:
    """'LYON (2024 American Team)' → 'LYON'. Disambiguators confuse more than they help."""
    return re.sub(r"\s*\(.*?\)\s*$", "", team).strip()


def user_message(row: dict) -> str:
    return USER.format(
        title=row["title"],
        outlet=row["outlet"],
        published=row["published"],
        handle=row["handle"],
        matched=row["matched"],
        year=row["year"],
        team=team_display(row["team"]),
    )
