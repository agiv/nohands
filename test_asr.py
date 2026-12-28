#!/usr/bin/env python3
"""TinyASR в ДИКТОВКЕ: процесс, его сбои и подстраховка whisper.

Запуск: ~/.local/share/nohands/venv/bin/python test_asr.py

Процесс поддельный, whisper — заглушка. Если движок установлен, в конце идёт
настоящий, на синтезе в память (в колонки ничего не играет).
"""
import os, sys, tempfile, time, types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
import asr

fails = []


def check(name, ok, info=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name} {info}")
    if not ok:
        fails.append(name)


# Первый аргумент — что делать с фразой, второй — файл-счётчик запусков
FAKE = '''
import json, os, sys, time
mode, count = sys.argv[1:3]
open(count, "a").write("x")
if mode == "nostart":
    sys.exit(3)
print(json.dumps({"ready": True}), flush=True)
first = os.path.getsize(count) == 1
while True:
    if mode == "hang":
        time.sleep(60)
    line = sys.stdin.buffer.readline()
    if not line:
        break
    ask = json.loads(line)
    sys.stdin.buffer.read(ask["n"] * 4)
    if mode == "die" and first:
        sys.exit(1)
    print(json.dumps({"text": "" if mode == "empty" else f"{ask['lang']} {ask['n']}"}), flush=True)
'''
TMP = tempfile.TemporaryDirectory()
AUDIO = np.ones(8 * 16000, np.float32)      # 512 КБ — больше, чем вмещает pipe


def engine(mode):
    script = os.path.join(TMP.name, "fake.py")
    count = tempfile.mktemp(dir=TMP.name)
    with open(script, "w") as f:
        f.write(FAKE)
    e = asr.Engine(lambda *a: e.logged.append(" ".join(map(str, a))),
                   [sys.executable, script, mode, count])
    e.logged = []
    e.starts = lambda: os.path.getsize(count)
    return e


def process():
    print("── процесс ──")
    e = engine("ok")
    e.warm()
    check("ответ с языком и длиной", e.text(AUDIO, "en") == "en 128000")
    check("вторая фраза — тот же процесс", e.text(AUDIO, "ru") == "ru 128000" and e.starts() == 1)
    e.proc.kill()
    e.proc.wait()
    check("умер между фразами — поднят заново", e.text(AUDIO, "ru") == "ru 128000" and e.starts() == 2)
    e._stop()

    e = engine("empty")
    check("не расслышал — пустая строка, а не None", e.text(AUDIO, "ru") == "")
    e._stop()

    e = engine("die")
    check("умер на фразе — None", e.text(AUDIO, "ru") is None)
    check("следующая фраза — новый процесс", e.text(AUDIO, "ru") == "ru 128000" and e.starts() == 2)
    check("после удачи счёт сбоев с нуля", e.fails == 0)
    e._stop()

    e = engine("hang")
    e.REPLY_S = 0.5
    t = time.time()
    check("завис, не читая stdin, — None по таймауту",
          e.text(AUDIO, "ru") is None and time.time() - t < 4, f"({time.time() - t:.1f} с)")
    check("зависший процесс убит", e.proc is None)

    e = engine("nostart")
    got = [e.text(AUDIO, "ru") for _ in range(5)]
    check("не стартует — три попытки, дальше без него", got == [None] * 5 and e.starts() == 3,
          f"({e.starts()})")
    check("в журнале — сбои и отказ", len(e.logged) == 3 and "больше не пробую" in e.logged[-1])


def daemon(V, state, tiny, heard=()):
    """Демон с фразой в буфере; whisper отвечает «виспер»."""
    d = V.Daemon.__new__(V.Daemon)
    d.state, d.lang, d.noise_gate = state, "ru", 100
    d.ears = types.SimpleNamespace(heard=set(heard), now=lambda: 0.0)
    d.silence, d.speech = 0.0, 1.0
    d.buf = [np.ones(2 * V.RATE, dtype=np.int16)]
    d.asked, d.whispered, d.pasted = [], [], []

    def transcribe(audio, **kw):
        d.whispered.append(kw["language"])
        return [types.SimpleNamespace(text="виспер", no_speech_prob=0.0)], None
    d.whisper = types.SimpleNamespace(transcribe=transcribe)
    d._ensure_whisper = lambda: None
    d.paster = types.SimpleNamespace(paste=d.pasted.append)
    d._shell_jobs = types.SimpleNamespace(submit=lambda *a: None)
    d._shell_pending = []
    d.llm = None
    d.tiny = types.SimpleNamespace(text=lambda audio, lang: d.asked.append(lang) or tiny)
    return d


def dictation():
    print("── ДИКТОВКА ──")
    import voiced as V
    logged = []
    with mock.patch.object(V, "log", lambda *a: logged.append(" ".join(map(str, a)))):
        d = daemon(V, V.DICTATION, "Привет, мир.")
        d.flush_dictation()
        check("текст TinyASR вставлен, whisper не нужен",
              d.pasted == ["Привет, мир."] and not d.whispered and d.asked == ["ru"])
        check("сказанное в журнал не попало", not any("Привет" in s for s in logged), f"({logged})")
        for name, tiny in (("пустота", ""), ("сбой", None)):
            d = daemon(V, V.DICTATION, tiny)
            d.flush_dictation()
            check(f"{name} — распознал whisper", d.pasted == ["виспер"] and d.whispered == ["ru"])
        d = daemon(V, V.DICTATION, "Конец текста.", heard=["конец текста"])
        d.flush_dictation()
        check("только команда выхода — ни вставки, ни whisper", not d.pasted and not d.whispered,
              f"({d.pasted}, {d.whispered})")
        d = daemon(V, V.SHELL, "Гитпул.")
        with mock.patch.object(V.shell, "terminal_cwd", lambda: TMP.name):
            d.flush_dictation()
        check("КОНСОЛЬ — только whisper", not d.asked and d.whispered == ["ru"])

        # без whisper в памяти ДИКТОВКА с TinyASR всё равно включается
        d = daemon(V, V.COMMAND, "")
        d._ensure_whisper = lambda: d.whispered.append("загрузка")
        d.set_state = lambda *a: None
        d.run_command(("dictate", "en"))
        check("вход в ДИКТОВКУ не ждёт whisper", not d.whispered and d.lang == "en")

        print("── настройка ──")
        for cfg, want in (({}, "whisper"), ({"dictation": {"engine": "tinyasr"}}, "tinyasr"),
                          ({"dictation": {"engine": "tiniasr"}}, "whisper"),
                          ({"dictation": {"engine": 5}}, "whisper")):
            with mock.patch.object(V.shell, "load_config", lambda *a, **k: cfg):
                check(f"{cfg} -> {want}", V.dictation_engine() == want)
        with mock.patch.object(V.shell, "load_config",
                               lambda *a, **k: {"dictation": {"engine": "tinyasr"}}):
            logged.clear()
            with mock.patch.object(asr, "missing", lambda: ["/нет/libtinyasr.so"]):
                check("не собран — whisper и строка в журнале",
                      V.load_tiny() is None and any("bootstrap" in s for s in logged))
            with mock.patch.object(asr, "missing", lambda: []):
                check("собран — движок есть", isinstance(V.load_tiny(), asr.Engine))


def real():
    print("── настоящий движок ──")
    if asr.missing():
        print("  пропуск: не установлен —", ", ".join(asr.missing()))
        return
    import speech
    import voiced as V

    def audio(text):
        pcm, rate = speech.synth(text, exact=True)
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        n = int(len(x) * 16000 / rate)
        y = np.fft.irfft(np.fft.rfft(x)[: n // 2 + 1], n) * n / len(x)
        return np.concatenate([y, np.zeros(14400)]).astype(np.float32)     # 0,9 с SILENCE_S

    def words(t):
        return " ".join(V.shell.norm(t))
    logged = []
    e = asr.Engine(lambda *a: logged.append(" ".join(map(str, a))))
    for said in ("спасибо", "завтра посмотрю", "перенеси встречу на пятницу",
                 "напиши мне когда освободишься"):
        got = e.text(audio(said), "ru")
        check(f"«{said}»", got is not None and words(got) == words(said), f"-> {got!r}")
    got = e.text(audio("завтра посмотрю конец текста"), "ru") or ""
    cut = V.strip_tail(got, {"конец текста"}, False)
    check("«конец текста» срезается", words(cut) == "завтра посмотрю", f"{got!r} -> {cut!r}")
    check("тишина — пусто", e.text(np.zeros(32000, np.float32), "ru") == "")
    check("нет такого языка — None и строка в журнале",
          e.text(audio("спасибо"), "xx") is None and any("сбой" in s for s in logged), f"({logged[-1]})")
    e._stop()


def main():
    process()
    dictation()
    real()
    print("\nИТОГ:", "ПРОЙДЕН" if not fails else f"НЕ ПРОЙДЕН ({', '.join(fails)})")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
