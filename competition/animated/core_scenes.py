# ruff: noqa: E501, RUF001
"""Editable diagrams and scoped evidence for the Russian Impress presentation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from deck import CORAL, GREEN, INK, LINE, MUTED, PAPER, WHITE

if TYPE_CHECKING:
    from deck import Deck

SAGE = "#E4EEE7"
CLAY = "#F3E2D7"


def method(deck: Deck) -> None:
    slide = deck.slide("Метод EraSeMap", dark=False)
    slide.text(92, 68, 1255, 84, "Как EraSeMap проверяет счёт № 100", 41, bold=True)
    slide.text(95, 166, 1250, 65, "В учебном магазине этот счёт принадлежит покупателю № 5.", 22, MUTED)
    for x in (502, 925):
        slide.line(x, 254, x, 610, LINE)
    panels = (
        (96, "Найти копию", "Счёт № 100", "Старый снимок", "В рабочей базе счёта уже нет. В снимке он сохранился.", CORAL),
        (532, "Выбрать меру", "Покупатель № 5", "Журнал удалений", "При восстановлении исключаем счета этого покупателя.", GREEN),
        (956, "Проверить", "Загрузка снимка", "Счёт отсутствует", "Повторяем загрузку и ищем счёт по номеру и владельцу.", GREEN))
    for i,(x,title,src,dst,caption,color) in enumerate(panels):
        s = slide
        s.text(x,253,365,65,title,24,color,True)
        card = s.group(s.rect(x,350,341,59,WHITE,LINE,radius=7),s.text(x+13,358,315,42,src,18,INK,True),
                       s.line(x+170,410,x+170,454,color,2),
                       s.rect(x,455,341,61,SAGE if i else CLAY,color,radius=7),
                       s.text(x+13,464,315,43,dst,18,color,True),name=title)
        s.show(card,at=.15+.53*i,duration=.39)
        desc=s.text(x,542,365,94,caption,17,MUTED)
        s.show(desc,at=.42+.53*i,duration=.34)
    conclusion=slide.group(slide.line(95,663,1338,663,LINE),
        slide.text(94,677,1240,72,"Пример пути возврата: старый снимок → рабочая база → счёт № 100 снова доступен.",21,INK,True),
        name="Путь возврата без журнала")
    slide.show(conclusion,at=1.94,duration=.44,effect="wipe")
    slide.note(
        "На экране показан конкретный свидетель из учебной базы Chinook: invoice_id 100 у покупателя 5. Удалённая строка остаётся в сохранённой копии и может вернуться в таблицу records после восстановления. Это проверяемый путь: копия → загрузка → строка с номером 100. Для испытания выбран один корректирующий механизм: постоянный журнал запрета возврата целевых счетов, который применяется при загрузке копии и при повторе операций. Разовая очистка не выбрана, поскольку сама по себе она не закрывает повтор. После восстановления проверяем идентификатор счёта и владельца; в опыте проверены результаты по всем целевым счетам и трём хранилищам."
    )


def workspace(deck: Deck) -> None:
    slide = deck.slide("Рабочий сценарий SQLite", dark=False)
    slide.text(92, 70, 1255, 89, "Как выполняют заявку на удаление", 43, bold=True)
    slide.text(95, 163, 1260, 60, "Пример SQLite. У одного человека две записи, и каждая хранится в трёх местах.", 22, MUTED)

    slide.text(96, 245, 455, 58, "Место хранения", 24, bold=True)
    slide.text(534, 249, 100, 53, "До", 20, MUTED, True)
    slide.rect(667, 238, 153, 330, SAGE, radius=11)
    after_header = slide.text(699, 249, 117, 53, "После", 20, GREEN, True)
    for y in (305, 393, 481, 569):
        slide.line(96, y, 820, y, LINE)
    original, remaining = [], [after_header]
    for index, label in enumerate(("Основная таблица", "Копия для чтения", "Управляемый снимок")):
        y = 314 + index * 88
        slide.text(99, y + 14, 407, 53, label, 22)
        original.append(slide.text(538, y - 1, 88, 69, "2", 35, CORAL, True))
        remaining.append(slide.text(727, y - 1, 86, 69, "0", 35, GREEN, True))
    before = slide.group(*original, name="До выполнения — по две целевые записи в каждом месте")
    after = slide.group(*remaining, name="После выполнения — целевых записей нет")
    slide.show(before, at=0.04, duration=0.30)

    slide.line(888, 246, 888, 571, LINE)
    slide.line(934, 276, 934, 556, LINE, 3)
    steps = ("Подготовили план", "Одобрили удаление", "Выполнили план", "Загрузили снимок", "Проверили записи")
    for i,title in enumerate(steps):
        y=279+i*68
        item=slide.group(slide.circle(923,y,22,SAGE if i==2 else PAPER,GREEN),
                         slide.text(961,y-9,375,55,title,20,INK,i==2),name=title)
        slide.show(item,at=(.12,.45,.78,1.33,1.68)[i],duration=.30)
    slide.show(after,at=1.12,duration=.28,effect="wipe")
    finding=slide.text(96,638,1248,89,"После одобрения программа удаляет записи. Затем загружает снимок и проверяет, появились ли они снова.",21,GREEN,True)
    slide.show(finding,at=2.05,duration=.36)
    slide.note(
        "Это отдельная локальная демонстрация SQLite, не опыт Chinook с 77 счетами. До выполнения в каждом из трёх хранилищ находились две целевые записи. Оператор подготавливает план, владелец одобряет его в терминале, после этого система выполняет удаление. Далее восстанавливаем снимок, повторяем операции и сверяем записи. Число ноль появляется на схеме только после выполнения одобренного плана. Счета Chinook разбираются отдельно, и единицей подсчёта там всегда остаётся счёт."
    )


def verdicts(deck: Deck) -> None:
    slide = deck.slide("Границы проверки", dark=False)
    slide.text(92, 70, 1255, 89, "Что означает итог проверки?", 42, bold=True)
    slide.text(95, 164, 1260, 60, "Результат относится к зарегистрированным местам и операциям.", 22, MUTED)
    rows = (
        ("Удаление подтверждено", "Все заявленные пути проверены.\nУдалённые счета не вернулись.", GREEN),
        ("Удаление не завершено", "Доступная копия осталась или счёт\nпоявился снова.", CORAL),
        ("Недостаточно данных", "Хотя бы один известный путь\nне удалось проверить.", MUTED),
    )
    for index, (title, example, color) in enumerate(rows):
        y = 251 + index * 124
        slide.line(96, y, 1344, y, LINE)
        cx, cy = 129, y + 62
        icon = [slide.circle(cx - 24, cy - 24, 48, (SAGE, CLAY, PAPER)[index], color)]
        if index == 0:
            icon.extend((slide.line(cx - 12, cy, cx - 3, cy + 9, color, 4), slide.line(cx - 3, cy + 9, cx + 13, cy - 11, color, 4)))
        elif index == 1:
            icon.extend((slide.line(cx - 9, cy - 9, cx + 9, cy + 9, color, 4), slide.line(cx - 9, cy + 9, cx + 9, cy - 9, color, 4)))
        else:
            for dx in (-10, 0, 10):
                icon.append(slide.circle(cx + dx - 2, cy - 2, 4, color))
        symbol = slide.group(*icon, name=f"Знак. {title}")
        explanation = slide.group(
            slide.text(184, y + 32, 509, 65, title, 23, color, True),
            slide.text(678, y + 17, 662, 98, example, 19),
            name=title,
        )
        at = 0.10 + index * 0.53
        slide.show(symbol, at=at, duration=0.23)
        slide.show(explanation, at=at + 0.13, duration=0.35, effect="wipe")
    slide.line(96, 623, 1344, 623, LINE)
    scope = slide.text(96, 656, 1254, 68, "В Chinook проверили три хранилища после восстановления и повторной загрузки снимка.", 21, GREEN, True)
    slide.show(scope, at=1.81, duration=0.43)
    slide.note(
        "Вердикт подтверждения возможен только если проверены все зарегистрированные для выбранной границы места и маршруты возврата, а целевые данные не появились после восстановления и повтора. В этом локальном опыте зарегистрированы три управляемых хранилища; загрузку и повтор операций проверяли. Ни один из 77 выбранных счетов не вернулся, а 335 остальных совпали с источником в каждом месте. Если есть известное хранилище или операция без результата, вывод — недостаточно данных. Если проверенный маршрут возвращает пригодный счёт, удаление не завершено. Нельзя переносить этот результат на неучтённые сервисы и операции."
    )
