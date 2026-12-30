"""
==========================================================
FOOD_PORN

Module: Food Image Prompt Builder
Layer: Service

Responsibilities:
    - Build deterministic prompts for every menu category
    - Maintain one visual identity across generated dishes
    - Prevent text, people, logos, and packaging in food images
==========================================================
"""

from app.database.models import ItemCategory, MenuItem
from app.services.menu_living_scene import LivingSceneBrief

CATEGORY_HINTS = {
    ItemCategory.MAIN: "a complete plated main course",
    ItemCategory.APPETIZER: "an elegant small appetizer course",
    ItemCategory.DESSERT: "an elegant plated restaurant dessert",
    ItemCategory.SALAD: "an elegant freshly prepared salad",
    ItemCategory.SOUP: "a refined restaurant soup served in a deep bowl with rich steam",
    ItemCategory.DRINK: "a refined drink in appropriate premium glassware",
}


class PromptBuilder:
    def build_kids(self, item: MenuItem, *, theme: str = "") -> str:
        # The same setting and light for every photo belonging to this world.
        settings = {
            "kids_race": "warm pit-garage light, charcoal blue matte workshop tabletop, subtle crimson reflections",
            "kids_space": "space-station galley, deep navy matte table, soft amber and cool blue light",
            "kids_lab": "wonder lab, subdued plum matte laboratory cafe tabletop, warm soft light",
            "kids_dino": "prehistoric forest cafe, dark moss-green matte stone table, dappled warm light",
            "kids_ocean": "underwater-city cafe, deep teal matte sea-glass tabletop, gentle aqua highlights",
            "kids_dragon": "dragon school banquet, subdued violet stone tabletop, warm golden light",
            "kids_mage": "magic academy feast, deep forest-green matte tabletop, golden candlelike light",
            "kids_heroes": "original superhero rescue headquarters cafe, matte teal tabletop, warm copper light",
            "kids_comic": "city guardian clubhouse, directional violet and cool cyan light",
            "kids_night": "night detective headquarters, amber highlights and midnight blue ambient light",
            "kids_quantum": "futuristic engineering workshop, copper, teal and amber light",
            "kids_sky": "cloud city flight deck, cobalt and warm sunrise light",
            "kids_deep": "underwater research citadel, emerald and coral ambient light",
            "kids_time": "clockwork museum, burgundy shadows and warm antique gold light",
        }
        setting = settings.get(theme, "soft warm editorial light on a muted matte tabletop")
        return (
            f"Photorealistic appetizing food photography of {item.title!r}. Setting: {setting}. "
            "Make this real dish look like part of that themed world, not a sticker or isolated photo tile. "
            "Single ordinary ceramic plate, bowl, cup or glass, entire serving visible; natural three-quarter "
            "view, full rim, gentle contact shadow, narrow safety margins on all four sides. "
            "Food fills about 90 percent of the frame. Prefer a truly transparent background; isolate the entire real serving with natural edges, including full rim and handle. If no alpha is supported use a uniform matte "
            "background in the specified world colors, no objects at edges. Do not include a picture of a tabletop, square backdrop or surrounding rectangle. "
            "Juicy textures, fresh ingredients, rich natural colors, crisp detail, warm highlights, "
            "no artificial saturation, square composition. "
            "Child-friendly presentation: no alcohol, coffee or energy drink props. "
            "Only show the requested food or drink, without people, hands, characters, labels, "
            "logos, typography, borders, or packaging."
        )

    def build(self, item: MenuItem, *, scene: LivingSceneBrief | None = None) -> str:
        if item.title.casefold() in {
            "сюрприз от повара",
            "сюрприз від шефа",
            "chef's surprise",
        }:
            return (
                "Create a mysterious premium restaurant dessert: an elegant cake hidden "
                "behind intentional cinematic soft focus and gentle bokeh, so its exact "
                "flavour and decoration remain a surprise. Dark matte charcoal background, "
                "warm candlelight, subtle gold accents, luxury romantic menu photography. "
                "No people, hands, text, letters, logo, watermark or border. Square image."
            )
        subject = CATEGORY_HINTS[item.category]
        if scene is not None:
            return (
                f"Create a photorealistic premium editorial food photograph of {item.title!r}, "
                f"presented as {subject}. One single serving, three-quarter camera angle. "
                f"Setting: {scene.setting}. Lighting: {scene.lighting}. "
                f"Art direction: {scene.art_direction}; mood: {scene.emotion}. "
                f"Props: {scene.props}. Match the same restaurant editorial world "
                "across all dishes in this order, with consistent light, tabletop and "
                "color grading. Use a close editorial crop: show the entire dish and the full "
                "rim of the plate, bowl or glass, with a narrow safety margin on all four sides. "
                "Let the dish fill about 80 percent of the frame; keep props at the edges. "
                "Use warm directional light, clear tonal contrast, rich natural colors, "
                "and realistic crisp and juicy textures; avoid muddy shadows or neon saturation. "
                "No people, faces, hands, text, lettering, logos, watermark or border. "
                "Square composition."
            )
        return (
            f"Create a realistic premium restaurant food photograph of {item.title!r}, "
            f"presented as {subject}. One single serving, centered composition, three-quarter "
            "camera angle, dark matte charcoal background, warm candlelit amber rim light, "
            "subtle copper and gold accents, appetizing natural texture, consistent luxury "
            "romantic dinner-menu visual identity, enough negative space around the plate, "
            "sharp subject, editorial food photography. No people, no hands, no packaging, "
            "no typography, no letters, no logo, no watermark, no border, square composition."
        )
