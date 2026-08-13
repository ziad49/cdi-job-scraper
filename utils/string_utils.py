import re
import unicodedata


def normalize_text(text: str) -> str:
    """Basic normalization: lowercase, strip, remove accents."""
    if not text:
        return ""
    # Normalize unicode (accents)
    text = unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("utf-8")
    # Lowercase and strip
    return text.lower().strip()


def normalize_company(name: str) -> str:
    """Normalize company name for matching."""
    name = normalize_text(name)
    # Remove common suffixes
    name = re.sub(r"\b(sas|sarl|sa|eurl|groupe|group|france|recherche)\b", "", name)
    # Remove non-alphanumeric (except spaces)
    name = re.sub(r"[^a-z0-9\s]", " ", name)
    # Collapse whitespace
    return " ".join(name.split())


def normalize_title(title: str) -> str:
    """Normalize job title for matching."""
    title = normalize_text(title)
    # Remove parentheticals like (h/f), (m/f), (f/h)
    title = re.sub(r"\([mfh/]+\)", "", title)
    title = re.sub(r"\b(h/f|m/f|f/h)\b", "", title)
    # Remove contract mentions
    title = re.sub(
        r"\b(alternance|stage|apprentissage|professionnalisation|vte|contrat)\b",
        "",
        title,
    )
    # Remove non-alphanumeric
    title = re.sub(r"[^a-z0-9\s]", " ", title)
    # Collapse whitespace
    return " ".join(title.split())
