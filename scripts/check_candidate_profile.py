"""Local, API-free validation of the candidate profile and configured CV."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402


REQUIRED_MARKERS = (
    "Orange Innovation",
    "Card Management System",
    "Portfolio Web Full-Stack en React",
    "BUTEL SARL",
    "ISEN Nantes",
    "Node.js",
    "Express.js",
    "Jest",
    "Jenkins",
    "Kotlin",
    "STM32",
    "Bureau des Sports",
)
FORBIDDEN_OLD_MARKERS = ("IBM Maroc", "ESAIP", "INFRAPRO", "Ingénieur QHSE")


def validate() -> tuple[bool, list[str]]:
    messages = []
    profile_path = Path(config.CANDIDATE_PROFILE_PATH or ROOT / "profil.md")
    cv_path = Path(config.CANDIDATE_CV_PATH) if config.CANDIDATE_CV_PATH else None

    try:
        profile = profile_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return False, [f"Profil UTF-8 illisible: {type(exc).__name__}"]

    missing = [marker for marker in REQUIRED_MARKERS if marker not in profile]
    obsolete = [marker for marker in FORBIDDEN_OLD_MARKERS if marker in profile]
    messages.append(f"Profil chargé: {profile_path}")
    messages.append(f"UTF-8: OK ({len(profile)} caractères)")
    messages.append(f"Marqueurs CV requis: {'OK' if not missing else 'MANQUANTS'}")
    if missing:
        messages.append("Manquants: " + ", ".join(missing))
    messages.append(f"Anciennes données de profil: {'ABSENTES' if not obsolete else 'PRÉSENTES'}")
    if obsolete:
        messages.append("À supprimer: " + ", ".join(obsolete))
    messages.append(f"CV configuré: {cv_path if cv_path else '<non configuré>'}")
    messages.append(f"CV présent: {'OUI' if cv_path and cv_path.is_file() else 'NON'}")
    return not missing and not obsolete and bool(cv_path and cv_path.is_file()), messages


if __name__ == "__main__":
    success, output = validate()
    print("\n".join(output))
    raise SystemExit(0 if success else 1)
