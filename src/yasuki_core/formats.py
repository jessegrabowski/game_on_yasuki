from enum import StrEnum


class Format(StrEnum):
    """A legality format, valued as the set files' ``legality:`` lists name it."""

    IMPERIAL = "Clan Wars (Imperial)"
    JADE = "Hidden Emperor (Jade)"
    GOLD = "Four Winds (Gold)"
    DIAMOND = "Rain of Blood (Diamond)"
    LOTUS = "Age of Enlightenment (Lotus)"
    SAMURAI = "Race for the Throne (Samurai)"
    CELESTIAL = "Destroyer War (Celestial)"
    EMPEROR = "Age of Conquest (Emperor)"
    IVORY = "A Brother's Destiny (Ivory Edition)"
    TWENTY_FESTIVALS = "A Brother's Destiny (Twenty Festivals)"
    ONYX = "War of the Seals (Onyx Edition)"
    SHATTERED_EMPIRE = "Shattered Empire"
    THREE_DYNASTIES = "Three Dynasties"
    MODERN = "Modern"
    LEGACY = "Legacy"
    NOT_LEGAL = "Not Legal (Proxy)"
    UNRELEASED = "Unreleased"
