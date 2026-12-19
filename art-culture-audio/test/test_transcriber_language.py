"""
Tests that the Whisper model size follows the transcription language
(German -> 'base'). whisper is faked, so no model is downloaded.
Run with: python3 test/test_transcriber_language.py   (or pytest)
"""

import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

loaded = []


class FakeModel:
    def __init__(self, size):
        self.size = size

    def transcribe(self, path, language=None, verbose=False):
        return {"text": f"text from {self.size}", "language": language, "segments": []}


fake_whisper = types.ModuleType("whisper")
fake_whisper.load_model = lambda size: (loaded.append(size), FakeModel(size))[1]
sys.modules["whisper"] = fake_whisper

from config import Config  # noqa: E402
from src.transcription.transcriber import WhisperTranscriber  # noqa: E402


def make(model_size=None):
    loaded.clear()
    Config.WHISPER_MODEL_SIZE = "tiny"  # what CI uses
    Config.WHISPER_MODEL_SIZE_BY_LANGUAGE = {"de": "base"}
    return WhisperTranscriber(model_size)


def audio():
    f = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
    f.close()
    return Path(f.name)


def test_german_uses_base_english_keeps_default():
    t = make()
    assert t.model_size_for("de") == "base"
    assert t.model_size_for("en") == "tiny"
    assert t.transcribe_audio(audio(), "de")["model"] == "base"
    assert t.transcribe_audio(audio(), "en")["model"] == "tiny"


def test_each_size_loads_once_across_languages():
    t = make()
    for lang in ["en", "de", "de", "en", "de"]:
        t.transcribe_audio(audio(), lang)
    assert sorted(loaded) == ["base", "tiny"]


def test_explicit_size_is_never_overridden():
    t = make("small")
    assert t.model_size_for("de") == "small"
    assert t.transcribe_audio(audio(), "de")["model"] == "small"
    assert loaded == ["small"]


def test_german_override_comes_from_config():
    t = make()
    Config.WHISPER_MODEL_SIZE_BY_LANGUAGE = {"de": "small"}
    assert t.model_size_for("de") == "small"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
