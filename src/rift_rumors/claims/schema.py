"""What the extractor returns for one (headline, player) pair.

Lesson 02 showed that a *mention* isn't a *rumor*: most Korean headlines naming
LCK players before Nov 10 were Worlds coverage. So the extractor answers, in
order, the same questions you answer when labeling:

1. `about_player`: does the matched name refer to this player? (linker check)
2. `roster_news`: is the headline about this player's team for next season?
3. `direction`: relative to the team they ended the season on, are they leaving
   or staying?
4. `certainty`: is it official, reported as happening, or speculation?

Field order matters a little: models generate left to right, so the easy
gatekeeping questions come first.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Direction = Literal["leaving", "staying", "unclear", "not_applicable"]
Certainty = Literal["official", "reported", "speculative", "not_applicable"]


class Claim(BaseModel):
    # extra="forbid" puts additionalProperties: false in the JSON schema, which
    # structured outputs require.
    model_config = ConfigDict(extra="forbid")

    about_player: bool = Field(description="Does the matched name refer to this player?")
    roster_news: bool = Field(
        description="Is the headline about this player's team for next season?"
    )
    direction: Direction = Field(
        description="Relative to the player's season-end team. not_applicable if not roster news."
    )
    certainty: Certainty = Field(
        description="official, reported or speculative. not_applicable if not roster news."
    )
    destination: str = Field(
        description="The team the headline says they're joining, as written. Empty if none."
    )

    def normalized(self) -> Claim:
        """Not about the player ⇒ not roster news ⇒ no direction or certainty."""
        roster = self.about_player and self.roster_news
        return Claim(
            about_player=self.about_player,
            roster_news=roster,
            direction=self.direction if roster else "not_applicable",
            certainty=self.certainty if roster else "not_applicable",
            destination=self.destination if roster else "",
        )
