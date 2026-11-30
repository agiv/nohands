#!/usr/bin/env python3
"""Трей: запросы из меню на фейковом демоне.

Запуск: ~/.local/share/nohands/venv/bin/python test_tray.py

Без звука и без GTK: пункт меню проверяется тем, что он отправляет демону,
а демон — Daemon.__new__ с заглушками на месте whisper и вставки в терминал.
"""
import collections, os, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

fails = []


def check(name, ok, info=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name} {info}")
    if not ok:
        fails.append(name)


def daemon(V, state):
    """Демон без микрофона: flush_dictation и вставка — заглушки-самописцы."""
    d = V.Daemon.__new__(V.Daemon)
    d.state, d.lang, d.llm, d._llm_timer = state, "ru", None, None
    d.flushed = []
    d.flush_dictation = lambda trim_s=0.0: d.flushed.append(trim_s)
    d._shell_pending = collections.deque()
    d._shell_jobs = V.Worker("shell")
    d.pasted = []
    d._paste_shell = lambda cmd, lead=False, glue=False: d.pasted.append(cmd)
    return d


def exits(d):
    """apply_request(«ВЫХОД») → True, если демон завершился (SystemExit)."""
    try:
        d.apply_request("ВЫХОД", None)
    except SystemExit as ex:
        d.code = ex.code
        return True
    return False


def quits():
    import voiced as V
    logged = []
    V.log = lambda *a: logged.append(" ".join(map(str, a)))

    print("── «Выход» из меню ──")
    for state in (V.SLEEP, V.COMMAND, V.GRID):
        d = daemon(V, state)
        check(f"{state}: выходит", exits(d))
        check(f"{state}: код 0 — служба не вернётся",
              getattr(d, "code", 1) in (None, 0), f"({getattr(d, 'code', None)})")
        check(f"{state}: ничего не допечатывает", not d.flushed)

    d = daemon(V, V.DICTATION)
    check("ДИКТОВКА: перед выходом допечатывает", exits(d) and d.flushed == [0.0],
          f"({d.flushed})")

    # КОНСОЛЬ: фраза ещё разбирается, а сказанное до щелчка настоящий flush
    # отдаёт туда же — выход допечатывает, ждёт оба и вставляет по порядку
    d = daemon(V, V.SHELL)
    job = d._shell_jobs.submit(lambda: (time.sleep(0.3), "ls -l")[1])
    d._shell_pending.append((job, "эл эс минус эл", False, 0.0))

    def flush_like_real(trim_s=0.0):
        d.flushed.append(trim_s)
        d._shell_pending.append((d._shell_jobs.submit(lambda: "pwd"), "пэ вэ дэ", False, 0.0))
    d.flush_dictation = flush_like_real
    check("КОНСОЛЬ: допечатывает, ждёт разбор и вставляет по порядку",
          exits(d) and d.pasted == ["ls -l", "pwd"], f"({d.pasted})")
    check("КОНСОЛЬ: перед выходом допечатывает", d.flushed == [0.0], f"({d.flushed})")

    # Сбой при допечатывании — выход отменяется, демон живёт
    d = daemon(V, V.DICTATION)

    def boom(trim_s=0.0):
        raise RuntimeError("whisper: out of memory")
    d.flush_dictation = boom
    try:
        d.apply_request("ВЫХОД", None)
        check("сбой допечатывания отменяет выход", False)
    except RuntimeError:
        check("сбой допечатывания отменяет выход", True)
    check("в журнале «>>> выход из меню» при каждом выходе, и только тогда",
          logged.count(">>> выход из меню") == 5)


def item():
    """Пункт «Выход» без GTK: что он отправляет демону."""
    import tray
    t = tray.Tray.__new__(tray.Tray)
    sent = []
    t.on_select = lambda *a: sent.append(a)
    t._quit(None)
    check("пункт «Выход» → («ВЫХОД», None)", sent == [("ВЫХОД", None)])


def main():
    quits()
    item()
    print("\nИТОГ:", "ПРОЙДЕН" if not fails else f"НЕ ПРОЙДЕН ({', '.join(fails)})")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
