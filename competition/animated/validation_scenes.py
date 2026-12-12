# ruff: noqa: E501, RUF001
"""Evidence scenes for the Russian Impress defense."""

from __future__ import annotations

from typing import TYPE_CHECKING

from deck import CORAL, GREEN, INK, LINE, MUTED, PAPER, SOFT, WHITE

if TYPE_CHECKING:
    from deck import Deck


def _n(value: float, decimals: int = 0) -> str:
    return f"{value:,.{decimals}f}".replace(",", "\u202f").replace(".", ",")


def false_completions(deck: Deck, evidence: dict[str, int | float]) -> None:
    slide = deck.slide("Ложные подтверждения удаления", dark=False)
    total = int(evidence["incomplete_trials"])
    uncertain = int(evidence["coverage_unverified"])
    slide.text(88, 73, 1270, 82, "Кто ошибочно подтвердил удаление?", 42, bold=True)
    verified = evidence["complete_trials"]
    slide.text(90, 164, 1260, 53, f"В {evidence['total_trials']} авторских сценариях проверяли три сервиса.", 22, MUTED)
    slide.text(90, 217, 1260, 48, f"{total} неполных удалений   ·   {uncertain} с нехваткой данных   ·   {verified} успешных", 21, INK, True)

    slide.circle(90, 295, 18, CORAL)
    slide.text(121, 286, 615, 47, "Ложный ответ «удалено»", 19)
    slide.circle(670, 295, 18, PAPER, MUTED)
    slide.text(700, 286, 625, 47, "Неполное удаление обнаружено", 19)

    # All three rows use one case ordering, with the five typed-audit failures first.
    # Cases are drawn in blocks of five so the sweep follows countable units.
    rows = (
        ("Статус сервиса", "false_native"),
        ("Аудит по типам копий", "false_typed"),
        ("EraSeMap", "false_erasemap"),
    )
    x0, step, diameter, width = 485, 18, 14, 614
    gap = (width - (total - 1) * step - diameter) / ((total - 1) // 5)
    for idx, (label, key) in enumerate(rows):
        y = 370 + 87 * idx
        failures = int(evidence[key])
        color = CORAL if failures else GREEN
        slide.line(88, y - 19, 1348, y - 19, LINE, 1)
        slide.text(90, y - 2, 404, 57, label, 23, GREEN if idx == 2 else INK, idx == 2)
        circles = []
        for j in range(total):
            x = x0 + j * step + (j // 5) * gap
            circles.append(slide.circle(x, y + 12, diameter, CORAL if j < failures else PAPER,
                                        None if j < failures else MUTED))
        for group_idx, start in enumerate(range(0, total, 5)):
            block = slide.group(*circles[start:start + 5], name=f"{label} · случаи {start + 1}–{min(start + 5, total)}")
            slide.show(block, at=.12 + .56 * idx + .067 * group_idx, duration=.24, effect="wipe")
        score = slide.text(1142, y - 13, 200, 74, f"{failures} / {total}", 32, color, True, "right")
        slide.show(score, at=.69 + .56 * idx, duration=.31)

    slide.line(88, 610, 1348, 610, LINE, 1)
    note = slide.text(90, 648, 1268, 87, f"EraSeMap обнаружил все {total} неполных удалений. Во всех {uncertain} случаях с неполным охватом программа сообщила, что данных недостаточно.", 21)
    slide.show(note, at=2.18, duration=.39)
    slide.note(
        f"На слайде три метода разбирают одни и те же {total} заранее подготовленных случаев. "
        "Сохранялась доступная копия или возможность восстановить данные. Каждый кружок — один случай. "
        "Слева собраны случаи, в которых ошибся аудит по типам копий. Штатный статус сервиса в каждом "
        "случае сообщал, что удаление выполнено. Аудит по типам проверял известные типы объектов. "
        "EraSeMap проверял также пути возврата и обнаружил все неполные удаления в этой группе. "
        f"В отдельной группе из {uncertain} случаев EraSeMap сообщил о нехватке свидетельств. "
        "Ещё в 15 случаях проверка подтвердила успешное удаление, и все три метода ответили верно. "
        "Всего было 60 авторских сценариев на трёх локально запущенных сервисах."
    )


def sqlite_recovery(deck: Deck, evidence: dict[str, int | float]) -> None:
    slide = deck.slide("SQLite после восстановления", dark=False)
    slide.text(88, 73, 1270, 81, "Если рабочая база потеряна", 43, bold=True)
    slide.text(90, 174, 1260, 85, "До сбоя сохранили подписанный журнал. Его актуальный отпечаток хранили отдельно.\nС ними восстановили старый архив SQLite. В каждом опыте было 10 000 записей.", 20, MUTED)
    slide.circle(91, 286, 18, CORAL)
    slide.text(121, 277, 453, 46, "Обычное восстановление", 18)
    slide.circle(570, 286, 18, GREEN)
    slide.text(600, 277, 680, 46, "С журналом после повтора операций", 18)
    x0, x1, scale = 405, 917, 200
    slide.text(x0 - 16, 339, 565, 49, "Сколько удалённых записей вернулось", 18, bold=True)
    slide.text(979, 339, 368, 82, "Остальные записи\nсовпали с оригиналом", 18, bold=True)
    for tick in (0, 100, 200):
        x = x0 + (x1 - x0) * tick / scale
        slide.line(x, 414, x, 586, LINE, 1)
        slide.text(x - 27, 390, 55, 36, str(tick), 14, MUTED, align="center")
    for idx, seed in enumerate(("42", "20261126")):
        at = .17 + .9 * idx
        y = 451 + 91 * idx
        plans = int(evidence[f"sqlite_plans_{seed}"])
        retained = int(evidence[f"sqlite_retained_{seed}"])
        residual = int(evidence["sqlite_residual"])
        assert residual == 0  # The archived aggregate is zero in every run and store.
        ordinary_x = x0 + (x1 - x0) * plans / scale
        slide.text(90, y - 24, 286, 75, f"Опыт {idx + 1}\nУдаляли {plans}", 19, bold=True)
        span = slide.line(x0, y + 8, ordinary_x, y + 8, SOFT, 4)
        slide.show(span, at=at, duration=.48, effect="wipe")
        ordinary = slide.group(
            slide.circle(ordinary_x - 10, y - 2, 20, CORAL),
            slide.text(ordinary_x - 34, y + 21, 69, 45, str(plans), 18, CORAL, True, "center"),
            name=f"Обычный архив · опыт {idx + 1}",
        )
        slide.show(ordinary, at=at + .36, duration=.26)
        guarded = slide.group(
            slide.circle(x0 - 10, y - 2, 20, GREEN),
            slide.text(x0 - 26, y + 21, 52, 45, str(residual), 18, GREEN, True, "center"),
            name=f"С учётом удалений · опыт {idx + 1}",
        )
        slide.show(guarded, at=at + .55, duration=.25)
        exact = slide.text(979, y - 11, 365, 65, f"{_n(retained)} / {_n(retained)}", 29, GREEN, True)
        slide.show(exact, at=at + .70, duration=.32)

    slide.line(88, 621, 1348, 621, LINE, 1)
    tested = slide.text(90, 647, 1260, 96, "Подменённый архив и старый журнал были отклонены в обоих опытах. Без актуального отпечатка можно пропустить более поздние удаления.", 20)
    slide.show(tested, at=2.14, duration=.40)
    slide.note(
        "Взяли опубликованный профиль удаления клиента по ключу из GDPRbench и построили локальный "
        "опыт восстановления SQLite. В каждом из двух наборов было 10 000 синтетических записей. "
        "Проверили основную таблицу, копию для чтения и снимок. Обычная копия старого архива вернула "
        "все записи, предназначенные к удалению. Во втором варианте восстановили архив без рабочей "
        "базы, используя заранее сохранённый актуальный подписанный журнал с отпечатком архива. "
        "После повтора операций сравнили ключи и полное содержимое остальных записей с ожидаемыми. "
        "Числа справа относятся к каждому из трёх хранилищ по отдельности. В двух дополнительных "
        "проверках система отвергла архив с изменённым содержимым и журнал, подписанный до последних "
        "удалений. Отпечаток актуального журнала заранее сохранили по независимому каналу вместе с доверенным открытым ключом. По одному устаревшему архиву и старому журналу пропущенные удаления обнаружить нельзя."
    )


def file_rebuild(deck: Deck, evidence: dict[str, int | float]) -> None:
    slide = deck.slide("Исторические байты SQLite", dark=False)
    before = int(evidence["raw_marker_before"])
    after = int(evidence["raw_marker_after"])
    assert before == 1 and after == 0
    slide.text(88, 73, 1270, 83, "Что осталось в байтах файла?", 43, bold=True)
    slide.text(90, 172, 1260, 87, "SQL-запрос уже не находил удалённую строку. Сравнили два способа создать файл и посчитали совпадения одной заранее внесённой метки в его байтах.", 21, MUTED)
    slide.text(90, 290, 400, 56, "Как получен файл", 20, bold=True)
    cols = ((532, "Без пересборки", before, CORAL), (968, "С пересборкой", after, GREEN))
    for x, title, _, _color in cols:
        slide.text(x - 4, 280, 392, 68, title + "\nСовпадений метки", 19, bold=True)
    slide.line(88, 350, 1348, 350, LINE, 1)
    labels = ("Резервная копия", "Восстановление\nс рабочей базой", "Восстановление\nбез рабочей базы")
    for idx, label in enumerate(labels):
        y = 381 + 83 * idx
        slide.text(90, y - 13, 404, 73, label, 20)
        for col, (x, _, count, color) in enumerate(cols):
            slide.rect(x, y, 188, 31, WHITE, LINE, radius=4)
            for band in range(8):
                bx = x + 11 + band * 22
                if count and band == 4:
                    mark = slide.rect(bx, y + 6, 14, 19, CORAL, radius=2)
                    slide.show(mark, at=.33 + idx * .07, duration=.22)
                else:
                    slide.line(bx, y + 16, bx + 12, y + 16, SOFT, 3)
            counter = slide.text(x + 218, y - 11, 105, 59, str(count), 29, color, True)
            slide.show(counter, at=.63 + col * .79 + idx * .12, duration=.28)
        slide.line(88, y + 57, 1348, y + 57, LINE, 1)
    for col, (x, _, _count, color) in enumerate(cols):
        # The moving scanhead is drawn at its final position for the PDF frame.
        scan = slide.line(x + 197, 370, x + 197, 586, color, 3)
        at = .11 + col * .88
        slide.show(scan, at=at, duration=.02, effect="appear")
        slide.move(scan, 200, 0, at=at, duration=.65)
    observation = slide.text(90, 638, 1260, 93, "После сборки из актуальных строк метка исчезла во всех трёх новых файлах.\nВ исходном архиве осталась одна копия метки.", 21)
    slide.show(observation, at=2.02, duration=.39)
    slide.note(
        "Заранее поместили в искусственную строку известную последовательность байтов, затем "
        "удалили строку при отключённой перезаписи удалённых данных. Поиск записи через таблицу "
        "давал ноль, а прямой поиск по исходному файлу находил метку один раз. На слайде полоски "
        "условно обозначают содержимое файлов, числа показывают фактическое количество совпадений. "
        "Прежний способ переносил старую метку во все три выхода. После компактной пересборки из "
        "актуальных строк с проверкой целостности во всех трёх новых файлах было ноль совпадений. "
        "В обоих вариантах сохранялись нужные данные. Входной архив остался побайтно прежним. "
        "Вывод относится к этой метке и новым самостоятельным файлам. Старые архивы, "
        "вспомогательные файлы базы и физический накопитель требуют отдельной проверки."
    )
