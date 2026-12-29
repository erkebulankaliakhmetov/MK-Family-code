"""Speech regressions work without network access, a microphone or model files."""

import hashlib
import io
import wave
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from conftest import AT

from app import ai, speech
from app.dialog import CONFIRM_ORDER, handle
from app.rules import State
from tools import voice_setup


def segment(text, logp=-0.22, silence=0.02):
    return SimpleNamespace(text=text, avg_logprob=logp, no_speech_prob=silence)


def recognizer(kk, ru):
    def decode(audio, language, **options):
        assert options["task"] == "transcribe"
        assert options["vad_filter"] and not options["condition_on_previous_text"]
        return iter([{"kk": kk, "ru": ru}[language]]), None

    return SimpleNamespace(transcribe=Mock(side_effect=decode))


@pytest.mark.parametrize(
    "kk,ru,expected",
    [
        ("Маған шай керек.", "Махан Шейкирик", "Маған шай керек."),
        ("Қазақша шай керек.", "Шейрик, Азакшин Шейрик", "Қазақша шай керек."),
        ("Күріш", "Куришь", "Күріш"),
        ("Палау", "Пала у", "Палау"),
        ("Кофе мен екі самса.", "Кофе мен экі самса.", "Кофе мен екі самса."),
        ("Хашу сур", "Хочу суп.", "Хочу суп."),
        ("Белый шум", "Рис с курицей", "Рис с курицей"),
        ("Шейрик, Азакшин Шейрик", "Махан Шейкирик", None),
    ],
)
def test_choose_language(kk, ru, expected):
    model = recognizer(segment(kk), segment(ru))
    assert speech.recognize(model, b"audio", "auto") == expected
    assert {c.kwargs["language"] for c in model.transcribe.call_args_list} == {
        "ru",
        "kk",
    }


@pytest.mark.parametrize(
    "bad",
    [
        segment(""),
        segment("Шай", -1.2),
        segment("Кофе", silence=0.96),
        segment("плов плов плов плов"),
        segment("Спасибо за просмотр."),
        segment("Вода в воду."),
        segment("Чай. Редактор субтитров А. С."),
        segment("Пицца", float("nan")),
        segment("Шай " * 300),
    ],
)
def test_unintelligible(bad):
    assert speech.recognize(recognizer(bad, bad), b"a", "auto") is None


def test_sensitive_alternative_is_not_exposed():
    model = recognizer(segment("Құпия карта 1234567890123456"), segment("Добавь кофе"))
    assert speech.recognize(model, b"a", "auto") is None


def test_manual_language(client, monkeypatch):
    model = recognizer(segment("Маған күріш керек."), segment("Мне нужен чай."))
    monkeypatch.setattr(ai, "voice_ready", lambda: True)
    monkeypatch.setattr(ai, "read_audio", lambda data: data)
    monkeypatch.setattr(ai, "load_whisper", lambda: model)

    def upload(language):
        return client.post(
            "/api/voice?language=" + language,
            content=b"audio",
            headers={"Content-Type": "audio/webm;codecs=opus"},
        )

    assert upload("en").status_code == 422
    res = upload("kk").json()
    assert model.transcribe.call_count == 1 and res["lang"] == "kk"
    assert "Маған күріш керек." in res["history"][-1]["text"]
    assert not res["cart"]
    res = upload("ru").json()
    assert model.transcribe.call_count == 2 and res["lang"] == "ru"
    assert "Мне нужен чай." in res["history"][-1]["text"]
    assert not res["cart"]


def test_bad_retry_does_not_confirm_an_older_order(client, monkeypatch):
    monkeypatch.setattr(ai, "voice_ready", lambda: True)
    monkeypatch.setattr(ai, "transcribe", Mock(side_effect=["Добавь MK007", None]))

    def upload():
        return client.post(
            "/api/voice", content=b"audio", headers={"Content-Type": "audio/ogg"}
        ).json()

    assert upload()["history"][-1]["buttons"][0][1] == "/voice"
    res = upload()
    assert res["retry_voice"] and not res["cart"]
    assert "разобрать" in res["history"][-1]["text"]
    assert not res["history"][-1].get("buttons")
    res = client.post("/api/chat", json={"id": "abcd" * 8, "text": "/voice"}).json()
    assert not res["cart"]


@pytest.mark.parametrize("cmd", CONFIRM_ORDER)
def test_spoken_confirmation_cannot_submit(cmd):
    s = State()
    reply = handle(s, cmd + ".", AT, voice=True)
    assert not s.voice and not reply.buttons and not reply.action


@pytest.mark.parametrize(
    "text,budget",
    [
        ("Острое до трёх тысяч.", 3000),
        ("Рис до пяти тысяч тенге.", 5000),
        ("Үш мың теңгеге дейін ащы тамақ.", 3000),
        ("Үш мың бес жүз теңгеге дейін ащы тамақ.", 3500),
        ("Бюджет три тысячи пятьсот тенге.", 3500),
    ],
)
def test_spoken_budget(text, budget):
    s = State()
    handle(s, text, AT, voice=True)
    assert s.budget is None
    handle(s, "/voice", AT)
    assert s.budget == budget


@pytest.mark.parametrize(
    "text,query",
    [
        ("Маған күріш керек.", "рис"),
        ("Маған шай керек.", "чай"),
        ("Хочу плов.", "плов"),
        ("Маған сорпа керек.", "суп"),
        ("Маған бір кесе шай беріңізші.", "чай"),
        ("Бір стақан су беріңіз.", "вода"),
        ("Маған бір стақан шырын керек.", "сок"),
        ("Можно чашку чая?", "чай"),
        ("Мне, пожалуйста, стакан воды.", "вода"),
    ],
)
def test_accepted_speech_reaches_dish_search(text, query):
    s = State()
    handle(s, text, AT, voice=True)
    assert not s.cart and not s.query
    res = handle(s, "/voice", AT)
    assert s.query == query and res.cards
    if query == "вода":
        assert all("вода" in c["name"].lower() for c in res.cards)


def pcm(data, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(data)
    return buf.getvalue()


def test_audio_limits_and_quiet_input():
    pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    for samples in (16000, 62 * 16000):
        with pytest.raises(ValueError):
            ai.read_audio(pcm(b"\0\0" * samples))
    signal = (np.sin(np.arange(48000) * 0.08) * 128).astype("<i2")
    decoded = ai.read_audio(pcm(signal.tobytes(), 48000))
    assert len(decoded) == 16000
    assert 0.01 < np.abs(decoded).max() < 1


@pytest.mark.parametrize("status", [200, 206])
def test_resumable_verified_download(tmp_path, monkeypatch, status):
    dest = tmp_path / "model.bin"
    temp = tmp_path / "model.bin.part"
    temp.write_bytes(b"ABC")
    monkeypatch.setitem(
        voice_setup.FILES, dest.name, hashlib.sha256(b"ABCDEF").hexdigest()
    )

    def serve(req):
        assert req.headers["Range"] == "bytes=3-"
        if status == 206:
            return httpx.Response(
                206, headers={"Content-Range": "bytes 3-5/6"}, content=b"DEF"
            )
        return httpx.Response(200, content=b"ABCDEF")

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        voice_setup.download(client, dest)
    assert dest.read_bytes() == b"ABCDEF" and not temp.exists()


def test_bad_checksum_keeps_installed_files(tmp_path):
    dest = tmp_path / "model.bin"
    dest.write_bytes(b"old")
    fake = httpx.MockTransport(lambda req: httpx.Response(200, content=b"bad"))
    with httpx.Client(transport=fake) as client, pytest.raises(SystemExit):
        voice_setup.download(client, dest)
    assert dest.read_bytes() == b"old"


@pytest.mark.parametrize(
    "second,expected",
    [
        ("Балық,", "Балық"),
        ("Балық, ет, сорпа.", None),
        ("Палау", None),
        ("Балып", None),
        ("Балық 2 порция", None),
    ],
)
def test_no_dictionary_autocorrect(second, expected):
    model = Mock()
    model.transcribe.side_effect = [
        ([segment("Балып", -0.65)], None),
        ([segment(second, -0.21)], None),
    ]
    assert speech.recognize(model, b"audio", "kk") == expected
    assert model.transcribe.call_count == 2
    assert "hotwords" in model.transcribe.call_args.kwargs
