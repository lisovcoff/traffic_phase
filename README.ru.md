# Traffic Phase

[English](README.md)

Восстановление сигналов светофора по траекториям машин. Плеер открывает JSON или ZIP одного перекрёстка. Потоковый API оценивает вероятность зелёного по направлениям с помощью байесовского фильтра или HSMM. Видимые сигналы нужны только для проверки.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

В Windows запустите `INSTALL.cmd`, затем `START_WEB.cmd`. Откройте [плеер](http://127.0.0.1:8017/visualization) или [описание API](http://127.0.0.1:8017/docs).

[Руководство](GUIDE.ru.md) · [Результаты и ограничения](results/README.ru.md)
