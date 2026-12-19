import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from voice_faces import WORDS, match  # noqa: E402


def result(*words):
    return json.dumps({"result": [{"word": w, "conf": c} for w, c in words]}, ensure_ascii=False)


def test_known_word_matches():
    assert match(result(("难过", 0.9))) == "难过"


def test_weak_or_unknown_ignored():
    assert match(result(("难过", 0.3))) is None
    assert match(result(("[unk]", 1.0))) is None
    assert match(json.dumps({"text": ""})) is None


def test_every_word_has_a_face():
    assert len(WORDS) == 11
    assert all(face for _, face in WORDS.values())
