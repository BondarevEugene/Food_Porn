"""One optional decision for the climax of a Little Legend story."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ChildPlotChoice = Literal["ally", "clue"]


@dataclass(frozen=True, slots=True)
class PlotBranch:
    label: str
    consequence: str


BRANCHES: dict[ChildPlotChoice, PlotBranch] = {
    "ally": PlotBranch(
        "🤝 Довериться союзнику",
        "The hero asks an established ally for help at the decisive moment. "
        "The ally contributes something the hero cannot do alone, and their "
        "collaboration resolves the central obstacle. In the ending, their "
        "relationship has changed because of this act of trust.",
    ),
    "clue": PlotBranch(
        "🔍 Расшифровать подсказку",
        "The hero connects a specific clue foreshadowed earlier with something "
        "they have learned, and personally uses that discovery to resolve the "
        "central obstacle. In the ending, the discovery changes what the "
        "hero or their community understands about the story world.",
    ),
}


def selected_branch(
    choice: ChildPlotChoice, *, chapter: int, decision_chapter: int, final_chapter: int,
) -> dict[str, str]:
    if chapter < decision_chapter:
        beat = "Foreshadow a believable setup for this outcome without revealing the choice."
    elif chapter == decision_chapter == final_chapter:
        beat = "Dramatize the choice, then show its concrete consequence in the ending."
    elif chapter == decision_chapter:
        beat = "Let the hero make this choice on the page and show its immediate consequence."
    else:
        beat = "Show how the outcome caused by the selected choice changes the final situation."
    return {"selected_outcome": BRANCHES[choice].consequence, "use_in_this_chapter": beat}
