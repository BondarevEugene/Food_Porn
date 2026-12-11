"""Compose chapter briefs from the parent's original story sketch.

The text stays local until a separately authorized AI worker invokes a provider.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.little_legend.blueprint import BookBlueprint
from app.little_legend.character_arc import plan_character_arc
from app.little_legend.child_plot_choice import selected_branch
from app.little_legend.client_sketch import ParentSketch
from app.little_legend.hero_contract import HeroContract
from app.little_legend.hero_secret import HeroSecretRole
from app.little_legend.literary_direction import build_literary_direction
from app.little_legend.manuscript_studio import chapter_writing_jobs
from app.little_legend.narrative_design import StoryDesign
from app.little_legend.story_graph import StoryGraph
from app.little_legend.story_memory import build_story_memory
from app.little_legend.story_writer import StoryManuscript


class SketchWritingSettings(BaseModel):
    mode: str = Field(default="quick", pattern="^(quick|director)$")
    chapter_min_words: int = Field(default=200, ge=80, le=2000)
    chapter_max_words: int = Field(default=550, ge=100, le=3000)
    require_parent_outline_approval: bool = True
    avoid_unverified_child_facts: bool = True


def compose_sketch_chapter_briefs(
    *, sketch: ParentSketch, graph: StoryGraph,
    contract: HeroContract, blueprint: BookBlueprint,
    design: StoryDesign, settings: SketchWritingSettings,
    outline_approved: bool, existing: StoryManuscript | None = None,
) -> list[dict]:
    """Prepare complete per-chapter context and immutable source constraints."""
    if not contract.family_approved or not blueprint.family_approved:
        raise PermissionError("Approved child profile is required")
    if settings.require_parent_outline_approval and not outline_approved:
        raise PermissionError("Parent must approve the story outline")
    if settings.chapter_min_words > settings.chapter_max_words:
        raise ValueError("Minimum chapter length exceeds maximum")
    if existing is not None and existing.hero_name != contract.hero_name:
        raise ValueError("Manuscript hero differs from approved profile")

    prior = {
        chapter.scene_id: chapter for chapter in existing.chapters
    } if existing else {}
    jobs = chapter_writing_jobs(graph, contract, blueprint, design)
    all_summaries = [
        {"scene_id": node.id, "order": node.order, "summary": node.summary}
        for node in sorted(graph.nodes, key=lambda item: item.order)
    ]
    ordered = sorted(graph.nodes, key=lambda node: node.order)
    payoff = next(
        (node.order for node in ordered if node.beat == "climax"),
        ordered[max(0, len(ordered) - 2)].order,
    )
    if sketch.child_plot_choice:
        final_chapter = max(node.order for node in graph.nodes)
        decision_chapter = next(
            (node.order for node in reversed(sorted(graph.nodes, key=lambda item: item.order))
             if node.beat == "climax"),
            max(1, final_chapter - 1),
        )
    briefs = []
    for job in jobs:
        chapter = prior.get(job["scene_id"])
        if chapter is not None and chapter.approved:
            continue
        earlier = [
            {"scene_id": node["scene_id"], "summary": node["summary"],
             "written_text": prior[node["scene_id"]].text[:2500]
             if node["scene_id"] in prior else ""}
            for node in all_summaries if node["order"] < job["chapter"]
        ]
        brief = {
            **job,
            "parent_original": {
                "premise": sketch.premise,
                "ordered_moments": sketch.moments,
                "wish": sketch.wish,
                "challenge": sketch.challenge,
                "decisive_choice": sketch.special_choice,
                "ending": sketch.ending,
                "lesson": sketch.lesson,
                "relationships": sketch.relationships,
                "excluded_topics": sketch.avoid,
                "emotional_safety": sketch.emotional_safety,
            },
            "continuity": {
                "complete_outline": all_summaries,
                "previous_chapters": earlier,
            },
            "character_arc": plan_character_arc(
                graph, contract, design,
            ).model_dump(mode="json"),
            "story_memory": build_story_memory(
                graph, scene_id=job["scene_id"], manuscript=existing,
            ).model_dump(mode="json"),
            "literary_direction": build_literary_direction(
                blueprint.controls, design, mode=settings.mode,
                scene_goal=str(job.get("goal", "")),
                scene_conflict=str(job.get("conflict", "")),
            ).model_dump(mode="json"),
            "length": {
                "minimum_words": settings.chapter_min_words,
                "maximum_words": settings.chapter_max_words,
            },
            "editorial_rules": [
                "Write literary prose, not an outline or list.",
                "The child's choices drive the central plot.",
                "Honor the parent's source moments and their chronology.",
                "Do not introduce excluded topics, even as a twist.",
                "Do not present invented biography as fact about the child.",
                "Maintain character, world and event continuity.",
                "Respect the requested language and reading age.",
                "Leave unspecified personal facts unspecified.",
            ],
        }
        if sketch.hero_secret is not None:
            chapter = job["chapter"]
            role: HeroSecretRole
            if chapter == payoff:
                role = "payoff"
            elif chapter == 1:
                role = "seed"
            elif chapter > payoff:
                role = "consequence"
            else:
                role = "continuity"
            brief["hero_secret"] = sketch.hero_secret.chapter_direction(role)
        if sketch.child_plot_choice:
            brief["parent_original"]["child_plot_branch"] = selected_branch(
                sketch.child_plot_choice, chapter=job["chapter"],
                decision_chapter=decision_chapter, final_chapter=final_chapter,
            )
            brief["editorial_rules"].append(
                "Use the selected child's choice as the cause of the resolution. "
                "Do not write alternative versions, menus, unchosen paths or meta commentary. "
                "Honor the parent's approved ending facts and safety exclusions; the choice changes how "
                "the hero reaches that ending and one consequence that follows."
            )
        if sketch.hero_secret and sketch.child_plot_choice:
            brief["editorial_rules"].append(
                "Use the hero secret to give the hero a concrete way to carry out the selected decision; "
                "it must help cause the result, never replace the child's decision."
            )
        briefs.append(brief)
    return briefs
