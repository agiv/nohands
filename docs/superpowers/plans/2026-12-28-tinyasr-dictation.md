# TinyASR для ДИКТОВКИ — план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `[dictation] engine = "tinyasr"` переводит ДИКТОВКУ на TinyASR в отдельном процессе; whisper подстраховывает и остаётся движком КОНСОЛИ.

**Architecture:** `asr.py` — обе стороны: процесс с ctypes и `Engine` для демона. `Daemon.flush_dictation` спрашивает `Engine`, а на `None` или пустоту — whisper. Сборка — шаг `bootstrap.sh`.

**Tech Stack:** Python из venv, ctypes, TinyASR (Rust ≥ 1.87) на коммите `39021c5372df3d311c9968583c60331e03ab097b`.

**Spec:** `docs/superpowers/specs/2026-12-28-tinyasr-dictation-design.md`

## Global Constraints

- По умолчанию `whisper`; КОНСОЛЬ в TinyASR не ходит.
- Звук — только через pipe, не на диск; текст в журнал — через `shell.shown`.
- Поля тишины 2 с с обеих сторон; ответ ждём 10 с.
- Службу не перезапускать, настройки пользователя не менять.

## Review Focus

- Процесс завис, не читая stdin: запись больше ёмкости pipe не должна остановить демон — Task 1.
- Процесс умер между фразами: следующая фраза поднимает новый — Task 1.
- Движок не стартует раз за разом: после трёх сбоев подряд не ждать его на каждой фразе — Task 1.
- Опечатка в `engine` или движок не собран: диктует whisper, в журнале причина — Task 2.
- Во фразе только команда выхода: пусто после `strip_tail` — не повод звать whisper — Task 2.

### Task 1: `asr.py` и `test_asr.py`

**Produces:** `asr.Engine(log, cmd=None)` с `warm()` и `text(audio, lang) -> str | None` (`None` — сбой, `""` — не расслышал); `asr.missing() -> list[str]`.

- [ ] Тест на поддельном процессе: ответ, пустота, смерть и подъём заново, зависание, три сбоя подряд
- [ ] `asr.py`; `test_asr.py` — ПРОЙДЕН

### Task 2: `voiced.py`

**Produces:** `voiced.dictation_engine() -> str`, `Daemon.tiny` (`asr.Engine | None`).

- [ ] Тест `flush_dictation`: TinyASR ответил, вернул пустоту, сбой, только команда выхода, КОНСОЛЬ, опечатка в настройке
- [ ] Реализация; `test_asr.py`, `test_shell.py`, `test_tray.py`, `test_mouse.py`, `test_commands.py` — ПРОЙДЕН

### Task 3: установка и документы

- [ ] Шаг `bootstrap.sh`: сборка на закреплённом коммите, модели со сверкой sha256; сбой шага не прерывает установку
- [ ] Прогнать шаг в чистом каталоге, на его результате — `test_asr.py` с настоящим движком
- [ ] `deploy/config.toml`, README, AGENTS.md
