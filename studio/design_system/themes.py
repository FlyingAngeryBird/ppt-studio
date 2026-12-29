"""Flat-export-safe visual tokens for Studio's free-design route and all 18 visual styles."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    label: str
    background: str
    atmosphere: str
    surface: str
    secondary: str
    tertiary: str
    ink: str
    muted: str
    primary: str
    accent: str
    positive: str
    negative: str
    rule: str
    header: int = 42
    subhead: int = 23
    body: float = 15.5
    caption: int = 13
    hero: int = 68
    data_third: str | None = None
    on_primary: str = "#FFFFFF"
    card_radius: int = 12
    dark: bool = False


THEMES = {
    "platinum": Theme(
        "白金战略咨询",
        "#F4F7FB", "#E4EDF8", "#FFFFFF", "#ECF2FA", "#DCE6F5",
        "#0F1E36", "#4A5E7A", "#1D4ED8", "#B45309", "#0F766E", "#B91C1C", "#CFDCEB",
        card_radius=10,
    ),
    "obsidian": Theme(
        "深空流光发布会",
        "#0C1322", "#1C2E4F", "#162238", "#1F304D", "#283E61",
        "#F4F8FF", "#A8BBD6", "#60A5FA", "#2DD4BF", "#4ADE80", "#FB7185", "#334A6E",
        on_primary="#0C1322", card_radius=14, dark=True,
    ),
    "editorial": Theme(
        "现代商业杂志",
        "#FAF4EB", "#EFE2D0", "#FFFDF8", "#F3E7D7", "#E8D6BF",
        "#261915", "#685046", "#8B2E22", "#B45309", "#2E664C", "#A12A2A", "#DECBB7",
        header=46, card_radius=8,
    ),
    "analytics": Theme(
        "精密数据看板",
        "#F1F6F8", "#DCE9EE", "#FFFFFF", "#E4EFF3", "#D1E3EA",
        "#102832", "#45626D", "#0F5C73", "#C2571A", "#157A66", "#B4343B", "#C8DCE3",
        header=40, card_radius=8,
    ),
    "clarity": Theme(
        "现代清晰实操",
        "#F5F7FC", "#E5E9F8", "#FFFFFF", "#ECEFFA", "#DFE4F5",
        "#181B32", "#525875", "#4338CA", "#0D9488", "#0F766E", "#BE123C", "#D6DCF0",
        data_third="#B45309", card_radius=14,
    ),
}


# Curated authentic palettes for the 18 visual styles in Studio's style gallery.
STYLE_THEMES = {
    "swiss-minimal": Theme(
        "瑞士极简网格",
        "#F7F8FA", "#EBEEF2", "#FFFFFF", "#F0F2F6", "#E3E7EE",
        "#111827", "#4B5563", "#1D4ED8", "#DC2626", "#0F766E", "#B91C1C", "#D1D5DB",
        card_radius=4,
    ),
    "soft-rounded": Theme(
        "柔和圆角卡片",
        "#F5F7FC", "#E5ECFA", "#FFFFFF", "#EDF2FC", "#DFEAFA",
        "#162033", "#50607A", "#3B5BDB", "#0CA678", "#12B886", "#E03131", "#D4DFF2",
        card_radius=18,
    ),
    "glassmorphism": Theme(
        "毛玻璃流光",
        "#0F172A", "#1E294B", "#17223B", "#1F2D4D", "#293A61",
        "#F8FAFC", "#94A3B8", "#818CF8", "#22D3EE", "#34D399", "#FB7185", "#334469",
        on_primary="#0F172A", card_radius=16, dark=True,
    ),
    "dark-tech": THEMES["obsidian"],
    "blueprint": Theme(
        "工程蓝图架构",
        "#0D1F3C", "#16325C", "#132B50", "#1B3A68", "#23477C",
        "#F0F7FF", "#9BC0E8", "#38BDF8", "#F59E0B", "#34D399", "#FB7185", "#2D538A",
        on_primary="#0D1F3C", card_radius=4, dark=True,
    ),
    "editorial": THEMES["editorial"],
    "photo-editorial": Theme(
        "画报大图叙事",
        "#F8F8F7", "#ECECE9", "#FFFFFF", "#F1F1EE", "#E5E5E0",
        "#141413", "#575752", "#1F2937", "#B45309", "#15803D", "#B91C1C", "#D8D8D2",
        header=46, card_radius=6,
    ),
    "data-journalism": Theme(
        "数据新闻分析",
        "#F7F6F2", "#E9E7DF", "#FFFFFF", "#F0EEE7", "#E3E0D5",
        "#19232D", "#4F5D6B", "#0D5C75", "#C83E2B", "#1B7A5E", "#B83227", "#CFCBC0",
        header=40, card_radius=4,
    ),
    "brutalist": Theme(
        "粗野主义报纸",
        "#F4F2EC", "#E7E3D9", "#FFFFFF", "#ECE9E0", "#E0DCD0",
        "#111111", "#4A4A46", "#111111", "#DC2626", "#15803D", "#DC2626", "#27272A",
        card_radius=2,
    ),
    "memphis": Theme(
        "孟菲斯几何",
        "#FBF9F5", "#F2ECFF", "#FFFFFF", "#F3EEFF", "#E6F4F1",
        "#1A1726", "#544E6B", "#5B21B6", "#E11D48", "#059669", "#DC2626", "#D5CEEA",
        card_radius=14,
    ),
    "zine": Theme(
        "独立印刷志",
        "#F7F5EE", "#ECE7D8", "#FFFFFF", "#F0ECE0", "#E4DEC8",
        "#16161A", "#52505A", "#1D4ED8", "#E11D48", "#0F766E", "#DC2626", "#D0C9B6",
        card_radius=4,
    ),
    "vintage-poster": Theme(
        "复古海报版画",
        "#F7EFE0", "#EBDCC3", "#FFFBF2", "#F0E3CC", "#E4D2B3",
        "#231B16", "#5E4D42", "#B93822", "#1F5E63", "#2D6A4F", "#9B2226", "#D4C0A1",
        card_radius=6,
    ),
    "paper-cut": Theme(
        "立体剪纸层叠",
        "#FAF5F0", "#F0E4D8", "#FFFFFF", "#F4EAE0", "#EADBC9",
        "#261C18", "#695850", "#C2410C", "#0F766E", "#15803D", "#B91C1C", "#E0D0C0",
        card_radius=16,
    ),
    "sketch-notes": Theme(
        "手绘视觉笔记",
        "#FDFBF5", "#F4EDD8", "#FFFFFF", "#F7F1E1", "#EFE6CE",
        "#23211D", "#5E584D", "#2B579A", "#D97706", "#15803D", "#B91C1C", "#DDD4BE",
        card_radius=14,
    ),
    "ink-notes": Theme(
        "水墨手记",
        "#FAF8F2", "#F0EBE0", "#FFFDF9", "#F3EFE5", "#E7E1D3",
        "#18181B", "#52525B", "#1F2937", "#C2410C", "#166534", "#991B1B", "#D6CFC0",
        card_radius=10,
    ),
    "chalkboard": Theme(
        "黑板粉笔课堂",
        "#1A2421", "#263530", "#22302B", "#2B3C36", "#344740",
        "#F5F3EB", "#B5C2BC", "#F2C94C", "#6FCF97", "#6FCF97", "#EB5757", "#42564E",
        on_primary="#1A2421", card_radius=10, dark=True,
    ),
    "ink-wash": Theme(
        "东方水墨留白",
        "#F7F6F1", "#EAE7DC", "#FFFDF9", "#EFECE2", "#E4E0D3",
        "#1C1F22", "#5A6065", "#2C4A52", "#B93A2B", "#2F6652", "#9E2F2F", "#D4CFC1",
        card_radius=8,
    ),
    "pixel-art": Theme(
        "像素网格极客",
        "#121629", "#1E2542", "#1B223D", "#232B4D", "#2C365E",
        "#FFFFFE", "#B8C1EC", "#EEBBC3", "#38BDF8", "#4ADE80", "#F87171", "#394673",
        on_primary="#121629", card_radius=2, dark=True,
    ),
}


def resolve_theme(theme_key: str | None, visual_style: str | None = None) -> Theme:
    """Resolve the exact visual Theme, honoring explicit user visualStyle overrides."""
    if visual_style and visual_style in STYLE_THEMES:
        return STYLE_THEMES[visual_style]
    return THEMES.get(theme_key or "") or THEMES["platinum"]
