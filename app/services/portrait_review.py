"""Domain rules for customer approval of independently generated portraits."""

from dataclasses import dataclass, field

ROLES = ("cover", "spread")
MAKEUP = ("natural", "evening", "expressive", "none")
HAIR = ("preserve", "restyle")
WARDROBE = ("preserve", "restyle")
EXPRESSION = ("smile", "romantic", "elegant")


@dataclass
class PortraitReview:
    included_revisions: int = 2
    revisions_used: int = 0
    variants: dict[str, list[str]] = field(
        default_factory=lambda: {role: [] for role in ROLES}
    )
    selected: dict[str, str] = field(default_factory=dict)
    pending_role: str | None = None
    approved: bool = False

    @property
    def remaining(self) -> int:
        return max(0, self.included_revisions - self.revisions_used)

    @property
    def can_revise(self) -> bool:
        return not self.approved and not self.pending_role and (
            self.included_revisions == -1 or self.remaining > 0
        )

    def begin_revision(self, role: str) -> None:
        if role not in ROLES or self.approved or self.pending_role is not None:
            raise ValueError("Revision unavailable")
        if not all(self.variants[part] for part in ROLES):
            raise ValueError("Initial portraits are incomplete")
        if self.included_revisions != -1 and self.revisions_used >= self.included_revisions:
            raise ValueError("Revision allowance exhausted")
        self.revisions_used += 1
        self.pending_role = role

    def record(self, role: str, variant: str) -> None:
        if role not in ROLES or not variant or self.approved:
            raise ValueError("Invalid portrait variant")
        if self.pending_role != role and self.variants[role]:
            raise ValueError("No reserved revision")
        if variant in self.variants[role]:
            raise ValueError("Variant already exists")
        self.variants[role].append(variant)
        self.selected[role] = variant
        if self.pending_role == role:
            self.pending_role = None

    def select(self, role: str, variant: str) -> None:
        if self.approved or self.pending_role or variant not in self.variants.get(role, []):
            raise ValueError("Selection unavailable")
        self.selected[role] = variant

    def approve(self) -> dict[str, str]:
        if self.pending_role or not all(
            self.selected.get(role) in self.variants[role] for role in ROLES
        ):
            raise ValueError("Both portraits must be ready")
        self.approved = True
        return dict(self.selected)


def appearance_prompt(*, makeup: str = "natural", hair: str = "preserve",
                      wardrobe: str = "preserve", expression: str = "elegant",
                      note: str = "") -> str:
    for value, allowed in ((makeup, MAKEUP), (hair, HAIR),
                           (wardrobe, WARDROBE), (expression, EXPRESSION)):
        if value not in allowed:
            raise ValueError("Unknown appearance option")
    if len(note) > 300:
        raise ValueError("Appearance note exceeds 300 characters")
    return (
        f"Makeup: {makeup}. Hair: {hair}. Wardrobe: {wardrobe}. "
        f"Expression: {expression}. Customer preference: {note}. "
        "Preserve identity, facial proportions and age. Keep the face visible."
    )
