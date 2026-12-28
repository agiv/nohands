#!/usr/bin/env python3
"""TinyASR — второй движок ДИКТОВКИ, по выбору ([dictation] engine).

Файл — обе стороны, как grid.py: `python asr.py` — процесс, который держит
модель, Engine — его глаза в демоне. Процесс отдельный по двум причинам: сбой
чужой библиотеки не роняет демон, и код под GPL-3.0 не загружается в nohands.

Обмен: в stdin — строка JSON {"lang", "n"} и n отсчётов float32 (16 кГц, моно),
из stdout — строка JSON {"text"} или {"error"}. На диск звук не пишется.
"""
import json, os, queue, subprocess, sys, threading

# NOHANDS_DATA — как в bootstrap.sh: проверка установки в чистом каталоге
DATA = os.environ.get("NOHANDS_DATA") or os.path.expanduser("~/.local/share/nohands")
LIB = os.path.join(DATA, "tinyasr", "libtinyasr.so")
MODEL = os.path.join(DATA, "models", "tinyasr", "en-ru-uk.tzf")
VAD = os.path.join(DATA, "models", "tinyasr", "silero_vad.onnx")

# Без тишины вокруг короткой фразы движок часто не отвечает ничего: 12 пустых
# из 40, с полями по 2 с — 3 из 40. На длинных WER тот же (замер 28.12).
PAD_S = 2.0


def missing():
    """Каких файлов движка не хватает; [] — установлен."""
    return [p for p in (LIB, MODEL, VAD) if not os.path.exists(p)]


class Engine:
    """Процесс TinyASR глазами демона: запуск, вопрос, перезапуск после сбоя."""

    START_S = 5.0       # модель грузится 0,2 с, остальное — запуск Python
    REPLY_S = 10.0      # фраза до 8 с считается за доли секунды
    GIVE_UP = 3         # столько сбоев подряд — и до перезапуска демона без него

    def __init__(self, log, cmd=None):
        self.log = log
        self.cmd = cmd or [sys.executable, os.path.abspath(__file__), LIB, MODEL, VAD]
        self.proc = None
        self.fails = 0
        self._lock = threading.Lock()

    def warm(self):
        """Поднять процесс заранее, чтобы первая фраза его не ждала."""
        with self._lock:
            self._guard(self._start)

    def text(self, audio, lang):
        """Текст фрагмента; "" — речи не расслышал, None — движок не работает."""
        data = json.dumps({"lang": lang, "n": len(audio)}).encode() + b"\n" + audio.tobytes()

        def ask():
            self._start()
            return self._talk(data, self.REPLY_S)["text"]
        with self._lock:
            return self._guard(ask)

    def _guard(self, job):
        if self.fails >= self.GIVE_UP:
            return None
        try:
            result = job()
            self.fails = 0
            return result
        except Exception as ex:
            self.fails += 1
            self.log(f"tinyasr: сбой ({type(ex).__name__}: {ex})"
                     + (" — больше не пробую до перезапуска" if self.fails >= self.GIVE_UP else ""))
            self._stop()
            return None

    def _start(self):
        if self.proc is not None and self.proc.poll() is None:
            return
        self._stop()
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._talk(b"", self.START_S)
        self.log("tinyasr готов")

    def _stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.wait()

    def _talk(self, data, timeout):
        """Отправить data и дождаться строки ответа.

        Пишет тоже поток, а не только читает: фраза — до 512 КБ, pipe вмещает
        64, и зависший процесс остановил бы демон ещё на записи, до таймаута."""
        proc, out = self.proc, queue.Queue()

        def run():
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    raise EOFError("процесс закрылся")
                out.put(json.loads(line))
            except Exception as ex:
                out.put(ex)
        threading.Thread(target=run, daemon=True, name="tinyasr").start()
        try:
            reply = out.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError(f"нет ответа {timeout:.0f} с") from None
        if isinstance(reply, Exception):
            raise reply
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply


# ─────────────────────────────── сам процесс ────────────────────────────────
def load(lib, model, vad):
    """Библиотека и модель -> функция (отсчёты, язык) -> текст."""
    import ctypes as C
    import numpy as np
    L = C.CDLL(lib)
    ptr, s, floats = C.c_void_p, C.c_char_p, C.POINTER(C.c_float)
    for name, res, args in [
            ("load_file", ptr, [s, s, s, C.c_size_t]), ("set_threads", None, [ptr, C.c_uint32]),
            ("file_new", ptr, [ptr, s, C.c_uint32, s, C.c_size_t]),
            ("file_push", None, [ptr, floats, C.c_size_t]), ("file_finish", None, [ptr]),
            ("file_next", s, [ptr]), ("file_free", None, [ptr])]:
        fn = getattr(L, "tinyasr_" + name)
        fn.restype, fn.argtypes = res, args
    err = C.create_string_buffer(512)

    def must(obj):
        if not obj:
            raise RuntimeError(err.value.decode(errors="replace"))
        return obj
    m = must(L.tinyasr_load_file(model.encode(), vad.encode(), err, len(err)))
    # физических ядер, а не потоков; больше 6 не мерили
    L.tinyasr_set_threads(m, max(1, min(6, (os.cpu_count() or 2) // 2)))

    def recognize(audio, lang):
        audio = np.pad(audio, int(PAD_S * 16000))
        f = must(L.tinyasr_file_new(m, lang.encode(), 0, err, len(err)))
        try:
            L.tinyasr_file_push(f, audio.ctypes.data_as(floats), len(audio))
            L.tinyasr_file_finish(f)
            text = ""
            while (piece := L.tinyasr_file_next(f)) is not None:
                for w in json.loads(piece):
                    text += w["text"] if w.get("join") else " " + w["text"]
        finally:
            L.tinyasr_file_free(f)
        text = text.strip()
        # Многоточием движок помечает оборванную фразу, а демон режет речь по
        # паузам: в тексте оно оказалось бы там, где человек просто вздохнул.
        return text.removesuffix("...").removesuffix("…").rstrip()
    return recognize


def main():
    import numpy as np

    def reply(**kw):
        print(json.dumps(kw), flush=True)
    try:
        recognize = load(*sys.argv[1:4])
    except Exception as ex:
        reply(error=f"{type(ex).__name__}: {ex}")
        return
    reply(ready=True)
    while line := sys.stdin.buffer.readline():      # демон умер — stdin закрылся
        try:
            ask = json.loads(line)
            audio = np.frombuffer(sys.stdin.buffer.read(ask["n"] * 4), np.float32)
            reply(text=recognize(audio, ask["lang"]))
        except Exception as ex:
            reply(error=f"{type(ex).__name__}: {ex}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
